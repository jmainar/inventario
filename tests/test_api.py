"""Pruebas de la API del Inventario personal (solo biblioteca estándar).

Ejecutar desde la carpeta del proyecto:
    python -m unittest discover -s tests -v
"""

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
APP = BASE / "app.py"

# Cabeceras mágicas válidas (el servidor valida por firma binaria)
PNG_1X1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d4944415478da63f8cfc0f01f00050001ff89993d1d"
    "0000000049454e44ae426082"
)
JPEG_FALSO = b"\xff\xd8\xff\xe0" + b"contenido-jpeg-de-prueba"
WEBP_FALSO = b"RIFF" + (4).to_bytes(4, "little") + b"WEBP" + b"prueba"
LINEA_CSV = "nombre;categoria;cantidad;ubicacion;observaciones;foto;creado_en;actualizado_en"


class ServidorPrueba:
    def __init__(self, datos):
        self.datos = Path(datos)
        self.proc = None
        self.base = None

    def iniciar(self):
        entorno = dict(os.environ)
        entorno["PYTHONIOENCODING"] = "utf-8"
        self.proc = subprocess.Popen(
            [sys.executable, "-u", str(APP), "--puerto", "0", "--datos", str(self.datos), "--no-abrir"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=entorno,
        )

        def matar_si_colgado():
            if self.proc.poll() is None:
                self.proc.kill()

        vigia = threading.Timer(25.0, matar_si_colgado)
        vigia.start()
        try:
            while True:
                linea = self.proc.stdout.readline()
                if not linea:
                    err = self.proc.stderr.read() if self.proc.stderr else ""
                    raise RuntimeError("El servidor no arrancó. stderr: " + err)
                m = re.search(r"(http://127\.0\.0\.1:\d+)", linea)
                if m:
                    self.base = m.group(1)
                    return self
        finally:
            vigia.cancel()

    def detener(self):
        if self.proc is None:
            return
        if self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                try:
                    self.proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    pass
        for flujo in (self.proc.stdout, self.proc.stderr):
            try:
                if flujo:
                    flujo.close()
            except Exception:
                pass


def pedir(base, metodo, ruta, cuerpo=None, json_body=None, headers=None, raw=False, timeout=60):
    url = base + ruta
    datos = cuerpo
    cabeceras = dict(headers or {})
    if json_body is not None:
        datos = json.dumps(json_body).encode("utf-8")
        cabeceras.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=datos, method=metodo, headers=cabeceras)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            contenido = resp.read()
            estado = resp.status
            ct = resp.headers.get("Content-Type", "")
            cab = dict(resp.headers)
    except urllib.error.HTTPError as e:
        try:
            contenido = e.read()
            estado = e.code
            ct = e.headers.get("Content-Type", "")
            cab = dict(e.headers)
        finally:
            e.close()
    if raw:
        return estado, contenido, cab
    if contenido and "application/json" in ct:
        try:
            return estado, json.loads(contenido.decode("utf-8")), cab
        except ValueError:
            return estado, contenido, cab
    return estado, contenido, cab


class BasePruebas(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="inventario_test_"))
        self.servidores = []
        self.srv = self.nuevo_servidor(self.tmp / "datos")
        self.base = self.srv.base

    def tearDown(self):
        for s in self.servidores:
            s.detener()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def nuevo_servidor(self, datos):
        s = ServidorPrueba(datos).iniciar()
        self.servidores.append(s)
        return s

    def api(self, metodo, ruta, **kw):
        return pedir(self.base, metodo, ruta, **kw)


class PruebasInventario(BasePruebas):

    # ------------------------------------------------------------------ semilla
    def test_semilla_inicial_y_no_se_repone(self):
        st, cats, _ = self.api("GET", "/api/categorias")
        self.assertEqual(st, 200)
        self.assertEqual({c["nombre"] for c in cats}, {"Libros", "Electrónica", "Herramientas"})
        self.assertTrue(all(c["items_count"] == 0 for c in cats))

        for c in cats:
            self.assertEqual(self.api("DELETE", f"/api/categorias/{c['id']}")[0], 204)
        self.assertEqual(self.api("GET", "/api/categorias")[1], [])

        # Reiniciar sobre los mismos datos no vuelve a sembrar
        self.srv.detener()
        s2 = self.nuevo_servidor(self.tmp / "datos")
        st, cats2, _ = pedir(s2.base, "GET", "/api/categorias")
        self.assertEqual(st, 200)
        self.assertEqual(cats2, [])

    # --------------------------------------------------------------- categorías
    def test_categorias_crud_y_proteccion(self):
        st, c, _ = self.api("POST", "/api/categorias", json_body={"nombre": "  Cocina  "})
        self.assertEqual(st, 201)
        self.assertEqual(c["nombre"], "Cocina")
        self.assertEqual(c["items_count"], 0)

        # Duplicados (sin distinguir mayúsculas ni acentos)
        self.assertEqual(self.api("POST", "/api/categorias", json_body={"nombre": "cocina"})[0], 409)
        self.assertEqual(self.api("POST", "/api/categorias", json_body={"nombre": "Electronica"})[0], 409)
        self.assertEqual(self.api("POST", "/api/categorias", json_body={"nombre": "   "})[0], 400)
        self.assertEqual(self.api("POST", "/api/categorias", json_body={"nombre": "x" * 81})[0], 400)
        self.assertEqual(self.api("POST", "/api/categorias", json_body={})[0], 400)

        st, c2, _ = self.api("PUT", f"/api/categorias/{c['id']}", json_body={"nombre": "Cocina y mesa"})
        self.assertEqual(st, 200)
        self.assertEqual(c2["nombre"], "Cocina y mesa")

        st, it, _ = self.api("POST", "/api/items", json_body={"nombre": "Olla", "categoria_id": c["id"]})
        self.assertEqual(st, 201)

        # No se puede borrar una categoría en uso
        st, err, _ = self.api("DELETE", f"/api/categorias/{c['id']}")
        self.assertEqual(st, 409)
        self.assertIn("error", err)

        st, cats, _ = self.api("GET", "/api/categorias")
        self.assertEqual(next(x for x in cats if x["id"] == c["id"])["items_count"], 1)

        self.assertEqual(self.api("DELETE", f"/api/items/{it['id']}")[0], 204)
        self.assertEqual(self.api("DELETE", f"/api/categorias/{c['id']}")[0], 204)
        self.assertEqual(self.api("PUT", "/api/categorias/99999", json_body={"nombre": "X"})[0], 404)
        self.assertEqual(self.api("DELETE", "/api/categorias/99999")[0], 404)

    # -------------------------------------------------------------- ubicaciones
    def test_ubicaciones_crud_y_reglas(self):
        st, living, _ = self.api("POST", "/api/ubicaciones", json_body={"nombre": "Living", "padre_id": None, "tipo": "ambiente"})
        self.assertEqual(st, 201)
        self.assertIsNone(living["padre_id"])
        self.assertEqual(living["tipo"], "ambiente")
        self.assertEqual(living["items_directos"], 0)
        self.assertEqual(living["items_subarbol"], 0)

        st, biblio, _ = self.api("POST", "/api/ubicaciones", json_body={"nombre": "Biblioteca", "padre_id": living["id"], "tipo": "mueble"})
        self.assertEqual(st, 201)
        st, estante, _ = self.api("POST", "/api/ubicaciones", json_body={"nombre": "Estante 2", "padre_id": biblio["id"], "tipo": "contenedor"})
        self.assertEqual(st, 201)

        # Duplicado entre hermanos
        st, err, _ = self.api("POST", "/api/ubicaciones", json_body={"nombre": "estante 2", "padre_id": biblio["id"]})
        self.assertEqual(st, 409)
        # Mismo nombre en otro nivel: permitido
        st, _, _ = self.api("POST", "/api/ubicaciones", json_body={"nombre": "Estante 2", "padre_id": living["id"]})
        self.assertEqual(st, 201)

        # Validaciones
        self.assertEqual(self.api("POST", "/api/ubicaciones", json_body={"nombre": ""})[0], 400)
        self.assertEqual(self.api("POST", "/api/ubicaciones", json_body={"nombre": "X", "tipo": "castillo"})[0], 400)
        self.assertEqual(self.api("POST", "/api/ubicaciones", json_body={"nombre": "X", "padre_id": 99999})[0], 400)
        self.assertEqual(self.api("POST", "/api/ubicaciones", json_body={"nombre": "X", "padre_id": "uno"})[0], 400)

        # No se puede mover a sí misma ni a un descendiente
        st, _, _ = self.api("PUT", f"/api/ubicaciones/{living['id']}", json_body={"padre_id": estante["id"]})
        self.assertEqual(st, 400)
        st, _, _ = self.api("PUT", f"/api/ubicaciones/{living['id']}", json_body={"padre_id": living["id"]})
        self.assertEqual(st, 400)

        # Renombrar / mover válido
        st, mov, _ = self.api("PUT", f"/api/ubicaciones/{biblio['id']}", json_body={"nombre": "Biblioteca grande"})
        self.assertEqual(st, 200)
        self.assertEqual(mov["nombre"], "Biblioteca grande")
        self.assertEqual(mov["padre_id"], living["id"])

        # No se puede borrar con hijos
        st, _, _ = self.api("DELETE", f"/api/ubicaciones/{living['id']}")
        self.assertEqual(st, 409)

        # Contadores con ítems
        st, it1, _ = self.api("POST", "/api/items", json_body={"nombre": "Libro A", "ubicacion_id": estante["id"]})
        self.assertEqual(st, 201)
        st, it2, _ = self.api("POST", "/api/items", json_body={"nombre": "Libro B", "ubicacion_id": biblio["id"]})
        self.assertEqual(st, 201)

        st, ubis, _ = self.api("GET", "/api/ubicaciones")
        self.assertEqual(st, 200)
        por_id = {u["id"]: u for u in ubis}
        self.assertEqual(por_id[estante["id"]]["items_directos"], 1)
        self.assertEqual(por_id[estante["id"]]["items_subarbol"], 1)
        self.assertEqual(por_id[biblio["id"]]["items_directos"], 1)
        self.assertEqual(por_id[biblio["id"]]["items_subarbol"], 2)
        self.assertEqual(por_id[living["id"]]["items_directos"], 0)
        self.assertEqual(por_id[living["id"]]["items_subarbol"], 2)

        # No se puede borrar con ítems
        st, err, _ = self.api("DELETE", f"/api/ubicaciones/{estante['id']}")
        self.assertEqual(st, 409)
        self.assertIn("error", err)

        self.assertEqual(self.api("DELETE", f"/api/items/{it1['id']}")[0], 204)
        self.assertEqual(self.api("DELETE", f"/api/items/{it2['id']}")[0], 204)
        self.assertEqual(self.api("DELETE", f"/api/ubicaciones/{estante['id']}")[0], 204)
        self.assertEqual(self.api("PUT", "/api/ubicaciones/99999", json_body={"nombre": "X"})[0], 404)
        self.assertEqual(self.api("DELETE", "/api/ubicaciones/99999")[0], 404)

    # -------------------------------------------------------------------- ítems
    def test_items_crud_y_validaciones(self):
        casos = [
            ({}, 400),
            ({"nombre": ""}, 400),
            ({"nombre": "   "}, 400),
            ({"nombre": "x" * 201}, 400),
            ({"nombre": "A", "cantidad": -1}, 400),
            ({"nombre": "A", "cantidad": 1.5}, 400),
            ({"nombre": "A", "cantidad": "dos"}, 400),
            ({"nombre": "A", "cantidad": True}, 400),
            ({"nombre": "A", "cantidad": 1000001}, 400),
            ({"nombre": "A", "categoria_id": 99999}, 400),
            ({"nombre": "A", "ubicacion_id": 99999}, 400),
            ({"nombre": "A", "observaciones": "x" * 5001}, 400),
        ]
        for cuerpo, esperado in casos:
            st, err, _ = self.api("POST", "/api/items", json_body=cuerpo)
            self.assertEqual(st, esperado, f"Cuerpo: {cuerpo!r}")
            self.assertIsInstance(err, dict, f"Cuerpo: {cuerpo!r}")
            self.assertIn("error", err)

        st, it, _ = self.api("POST", "/api/items", json_body={"nombre": "  Destornillador  "})
        self.assertEqual(st, 201)
        self.assertEqual(it["nombre"], "Destornillador")
        self.assertEqual(it["cantidad"], 1)
        self.assertEqual(it["observaciones"], "")
        self.assertIsNone(it["categoria_id"])
        self.assertIsNone(it["categoria_nombre"])
        self.assertIsNone(it["ubicacion_id"])
        self.assertIsNone(it["ubicacion_ruta"])
        self.assertIsNone(it["foto_url"])
        self.assertTrue(it["creado_en"])
        self.assertTrue(it["actualizado_en"])

        _, cats, _ = self.api("GET", "/api/categorias")
        herramientas = next(c for c in cats if c["nombre"] == "Herramientas")
        _, garage, _ = self.api("POST", "/api/ubicaciones", json_body={"nombre": "Garage", "tipo": "ambiente"})
        _, caja, _ = self.api("POST", "/api/ubicaciones", json_body={"nombre": "Caja roja", "padre_id": garage["id"], "tipo": "contenedor"})

        st, it2, _ = self.api("PUT", f"/api/items/{it['id']}", json_body={
            "categoria_id": herramientas["id"],
            "ubicacion_id": caja["id"],
            "cantidad": 6,
            "observaciones": "Comprado en 2023 por 5000 colones; uno prestado a Juan",
        })
        self.assertEqual(st, 200)
        self.assertEqual(it2["cantidad"], 6)
        self.assertEqual(it2["categoria_nombre"], "Herramientas")
        self.assertEqual(it2["ubicacion_id"], caja["id"])
        self.assertEqual(it2["ubicacion_nombre"], "Caja roja")
        self.assertEqual(it2["ubicacion_ruta"], "Garage > Caja roja")

        # PUT parcial: conserva lo que no se envía
        st, it3, _ = self.api("PUT", f"/api/items/{it['id']}", json_body={"cantidad": 5})
        self.assertEqual(st, 200)
        self.assertEqual(it3["nombre"], "Destornillador")
        self.assertEqual(it3["categoria_id"], herramientas["id"])
        self.assertEqual(it3["ubicacion_id"], caja["id"])
        self.assertEqual(it3["cantidad"], 5)
        self.assertTrue(it3["observaciones"].startswith("Comprado en 2023"))

        # Quitar la categoría y la ubicación (null explícito)
        st, it4, _ = self.api("PUT", f"/api/items/{it['id']}", json_body={"categoria_id": None, "ubicacion_id": None})
        self.assertEqual(st, 200)
        self.assertIsNone(it4["categoria_id"])
        self.assertIsNone(it4["ubicacion_id"])
        self.assertIsNone(it4["ubicacion_ruta"])

        self.assertEqual(self.api("PUT", f"/api/items/{it['id']}", json_body={"nombre": ""})[0], 400)
        self.assertEqual(self.api("PUT", f"/api/items/{it['id']}", json_body={"cantidad": -3})[0], 400)
        self.assertEqual(self.api("GET", f"/api/items/{it['id']}")[0], 200)
        self.assertEqual(self.api("GET", "/api/items/99999")[0], 404)
        self.assertEqual(self.api("PUT", "/api/items/99999", json_body={"nombre": "X"})[0], 404)
        self.assertEqual(self.api("DELETE", "/api/items/99999")[0], 404)
        self.assertEqual(self.api("DELETE", f"/api/items/{it['id']}")[0], 204)
        self.assertEqual(self.api("GET", f"/api/items/{it['id']}")[0], 404)

        # JSON inválido y cuerpo que no es objeto
        st, err, _ = self.api("POST", "/api/items", cuerpo=b"{no es json", headers={"Content-Type": "application/json"})
        self.assertEqual(st, 400)
        self.assertIn("error", err)
        st, err, _ = self.api("POST", "/api/items", cuerpo=b"[1, 2, 3]", headers={"Content-Type": "application/json"})
        self.assertEqual(st, 400)
        # Método no permitido en ruta conocida
        self.assertEqual(self.api("DELETE", "/api/items")[0], 405)
        self.assertEqual(self.api("GET", "/api/no-existe")[0], 404)

    # ------------------------------------------------------- filtros y búsqueda
    def test_filtros_y_busqueda(self):
        _, cats, _ = self.api("GET", "/api/categorias")
        cat = {c["nombre"]: c["id"] for c in cats}
        _, living, _ = self.api("POST", "/api/ubicaciones", json_body={"nombre": "Living", "tipo": "ambiente"})
        _, biblio, _ = self.api("POST", "/api/ubicaciones", json_body={"nombre": "Biblioteca", "padre_id": living["id"], "tipo": "mueble"})
        _, estante, _ = self.api("POST", "/api/ubicaciones", json_body={"nombre": "Estante 2", "padre_id": biblio["id"]})
        _, garage, _ = self.api("POST", "/api/ubicaciones", json_body={"nombre": "Garage", "tipo": "ambiente"})
        _, caja, _ = self.api("POST", "/api/ubicaciones", json_body={"nombre": "Caja roja", "padre_id": garage["id"]})

        self.api("POST", "/api/items", json_body={"nombre": "Destornillador Phillips", "categoria_id": cat["Herramientas"], "ubicacion_id": caja["id"], "cantidad": 6, "observaciones": "Comprado en 2024"})
        self.api("POST", "/api/items", json_body={"nombre": "Cien años de soledad", "categoria_id": cat["Libros"], "ubicacion_id": estante["id"], "cantidad": 1, "observaciones": "Tapa dura"})
        self.api("POST", "/api/items", json_body={"nombre": "Cable HDMI", "categoria_id": cat["Electrónica"], "cantidad": 2, "observaciones": "Regalo de mamá"})
        self.api("POST", "/api/items", json_body={"nombre": "Tornillos 3mm", "ubicacion_id": caja["id"], "cantidad": 100})
        self.api("POST", "/api/items", json_body={"nombre": "Multímetro digital", "categoria_id": cat["Electrónica"], "ubicacion_id": living["id"], "cantidad": 1, "observaciones": "Con estuche"})

        def consultar(qs=""):
            st, data, _ = self.api("GET", "/api/items" + (("?" + qs) if qs else ""))
            self.assertEqual(st, 200, qs)
            return data

        def nombres(qs=""):
            return [i["nombre"] for i in consultar(qs)]

        self.assertCountEqual(nombres(), ["Destornillador Phillips", "Cien años de soledad", "Cable HDMI", "Tornillos 3mm", "Multímetro digital"])

        # q busca en nombre (sin acentos), observaciones, categoría y ruta de ubicación; sin distinguir mayúsculas
        self.assertCountEqual(nombres("q=electronica"), ["Cable HDMI", "Multímetro digital"])
        self.assertEqual(nombres("q=REGALO"), ["Cable HDMI"])
        self.assertEqual(nombres("q=biblioteca"), ["Cien años de soledad"])
        self.assertEqual(nombres("q=comprado"), ["Destornillador Phillips"])
        self.assertEqual(nombres("q=multimetro"), ["Multímetro digital"])
        self.assertEqual(nombres("q=no-existe-xyz"), [])

        # categoria_id
        self.assertEqual(nombres(f"categoria_id={cat['Herramientas']}"), ["Destornillador Phillips"])
        self.assertCountEqual(nombres(f"categoria_id={cat['Electrónica']}"), ["Cable HDMI", "Multímetro digital"])

        # ubicacion_id incluye subárbol
        self.assertCountEqual(nombres(f"ubicacion_id={living['id']}"), ["Cien años de soledad", "Multímetro digital"])
        self.assertCountEqual(nombres(f"ubicacion_id={biblio['id']}"), ["Cien años de soledad"])
        self.assertEqual(nombres(f"ubicacion_id={caja['id']}"), ["Destornillador Phillips", "Tornillos 3mm"])

        # combinaciones
        self.assertEqual(nombres(f"ubicacion_id={living['id']}&q=tapa"), ["Cien años de soledad"])
        self.assertEqual(nombres(f"categoria_id={cat['Herramientas']}&ubicacion_id={garage['id']}"), ["Destornillador Phillips"])

        # sin ubicación / sin categoría
        self.assertEqual(nombres("sin_ubicacion=1"), ["Cable HDMI"])
        self.assertEqual(nombres("sin_categoria=1"), ["Tornillos 3mm"])
        self.assertEqual(nombres("q=regalo&sin_ubicacion=1"), ["Cable HDMI"])

        # Campos serializados
        items = consultar(f"ubicacion_id={estante['id']}")
        self.assertEqual(items[0]["ubicacion_ruta"], "Living > Biblioteca > Estante 2")
        self.assertEqual(items[0]["categoria_nombre"], "Libros")
        suelto = consultar("sin_ubicacion=1")[0]
        self.assertIsNone(suelto["ubicacion_ruta"])
        self.assertIsNone(suelto["ubicacion_nombre"])

        # Parámetros inválidos
        self.assertEqual(self.api("GET", "/api/items?categoria_id=abc")[0], 400)
        self.assertEqual(self.api("GET", "/api/items?ubicacion_id=-4")[0], 400)
        self.assertEqual(self.api("GET", "/api/items?ubicacion_id=99999")[0], 404)

    # --------------------------------------------------------------------- fotos
    def test_fotos(self):
        st, it, _ = self.api("POST", "/api/items", json_body={"nombre": "Cámara"})
        iid = it["id"]

        st, it2, _ = self.api("POST", f"/api/items/{iid}/foto", cuerpo=PNG_1X1, headers={"Content-Type": "image/png"})
        self.assertEqual(st, 200)
        primera = it2["foto_url"]
        self.assertRegex(primera, rf"^/fotos/{iid}_[0-9a-f]{{8}}\.png$")
        st, datos, _ = self.api("GET", primera, raw=True)
        self.assertEqual(st, 200)
        self.assertEqual(datos, PNG_1X1)
        self.assertTrue((self.tmp / "datos" / "fotos" / primera.rsplit("/", 1)[1]).is_file())

        # Reemplazo por JPEG: se borra el archivo anterior
        st, it3, _ = self.api("POST", f"/api/items/{iid}/foto", cuerpo=JPEG_FALSO, headers={"Content-Type": "image/jpeg"})
        self.assertEqual(st, 200)
        segunda = it3["foto_url"]
        self.assertNotEqual(primera, segunda)
        self.assertRegex(segunda, rf"^/fotos/{iid}_[0-9a-f]{{8}}\.jpg$")
        self.assertEqual(self.api("GET", segunda, raw=True)[0], 200)
        self.assertEqual(self.api("GET", primera, raw=True)[0], 404)

        # WEBP
        st, it4, _ = self.api("POST", f"/api/items/{iid}/foto", cuerpo=WEBP_FALSO, headers={"Content-Type": "image/webp"})
        self.assertEqual(st, 200)
        self.assertRegex(it4["foto_url"], rf"^/fotos/{iid}_[0-9a-f]{{8}}\.webp$")

        # Contenido inválido, vacío y demasiado grande
        st, err, _ = self.api("POST", f"/api/items/{iid}/foto", cuerpo=b"esto no es una imagen", headers={"Content-Type": "image/png"})
        self.assertEqual(st, 400)
        self.assertIn("error", err)
        st, err, _ = self.api("POST", f"/api/items/{iid}/foto", cuerpo=b"", headers={"Content-Type": "image/png"})
        self.assertEqual(st, 400)
        st, err, _ = self.api("POST", f"/api/items/{iid}/foto", cuerpo=b"\x89PNG\r\n\x1a\n" + b"0" * (10 * 1024 * 1024), headers={"Content-Type": "image/png"})
        self.assertEqual(st, 413)
        self.assertIn("error", err)
        self.assertEqual(self.api("POST", "/api/items/99999/foto", cuerpo=PNG_1X1, headers={"Content-Type": "image/png"})[0], 404)

        # Tras los intentos fallidos, la foto válida anterior sigue intacta
        st, actual, _ = self.api("GET", f"/api/items/{iid}")
        self.assertEqual(actual["foto_url"], it4["foto_url"])
        self.assertEqual(self.api("GET", it4["foto_url"], raw=True)[0], 200)

        # Quitar foto (y que sea idempotente)
        st, it5, _ = self.api("DELETE", f"/api/items/{iid}/foto")
        self.assertEqual(st, 200)
        self.assertIsNone(it5["foto_url"])
        self.assertEqual(self.api("GET", it4["foto_url"], raw=True)[0], 404)
        self.assertEqual(self.api("DELETE", f"/api/items/{iid}/foto")[0], 200)
        self.assertEqual(self.api("DELETE", "/api/items/99999/foto")[0], 404)

        # Al borrar el ítem se borra su foto
        st, it6, _ = self.api("POST", f"/api/items/{iid}/foto", cuerpo=PNG_1X1, headers={"Content-Type": "image/png"})
        self.assertEqual(st, 200)
        url = it6["foto_url"]
        self.assertEqual(self.api("DELETE", f"/api/items/{iid}")[0], 204)
        self.assertEqual(self.api("GET", url, raw=True)[0], 404)

        # Sin path traversal
        for ruta in [
            "/fotos/..%2F..%2Finventario.db",
            "/fotos/..%5C..%5Cdatos%5Cinventario.db",
            "/fotos/inventario.db",
            "/fotos/",
            "/fotos/..",
        ]:
            st, _, _ = self.api("GET", ruta, raw=True)
            self.assertIn(st, (400, 404), ruta)

    # ----------------------------------------------- respaldo, restauración, CSV
    def test_respaldo_restauracion_y_csv(self):
        _, cats, _ = self.api("GET", "/api/categorias")
        cat = {c["nombre"]: c["id"] for c in cats}
        _, living, _ = self.api("POST", "/api/ubicaciones", json_body={"nombre": "Living", "tipo": "ambiente"})
        _, estante, _ = self.api("POST", "/api/ubicaciones", json_body={"nombre": "Estante 1", "padre_id": living["id"], "tipo": "contenedor"})
        _, it1, _ = self.api("POST", "/api/items", json_body={
            "nombre": 'Libro "raro"; con punto y coma',
            "categoria_id": cat["Libros"],
            "ubicacion_id": estante["id"],
            "cantidad": 3,
            "observaciones": 'Nota con; punto y coma, y "comillas"',
        })
        _, it2, _ = self.api("POST", "/api/items", json_body={"nombre": "Linterna", "cantidad": 2})
        _, it3, _ = self.api("POST", f"/api/items/{it2['id']}/foto", cuerpo=PNG_1X1, headers={"Content-Type": "image/png"})
        foto_url = it3["foto_url"]
        nombre_foto = foto_url.rsplit("/", 1)[1]

        # --- Respaldo
        st, zip_bytes, cab = self.api("GET", "/api/respaldo", raw=True)
        self.assertEqual(st, 200)
        self.assertEqual(cab.get("Content-Type"), "application/zip")
        self.assertRegex(cab.get("Content-Disposition", ""), r'attachment; filename="inventario_respaldo_\d{8}-\d{6}\.zip"')
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as z:
            nombres = z.namelist()
            self.assertIn("inventario.db", nombres)
            self.assertIn("fotos/" + nombre_foto, nombres)

        # --- CSV
        st, csv_bytes, cab = self.api("GET", "/api/exportar.csv", raw=True)
        self.assertEqual(st, 200)
        self.assertTrue(cab.get("Content-Type", "").startswith("text/csv"))
        self.assertRegex(cab.get("Content-Disposition", ""), r'attachment; filename="inventario_\d{8}-\d{6}\.csv"')
        self.assertTrue(csv_bytes.startswith(b"\xef\xbb\xbf"))
        texto = csv_bytes.decode("utf-8-sig")
        lineas = [l for l in texto.split("\r\n") if l]
        self.assertEqual(lineas[0], LINEA_CSV)
        self.assertEqual(len(lineas), 3)
        self.assertTrue(lineas[1].startswith('"Libro ""raro""; con punto y coma";Libros;3;Living > Estante 1;"Nota con; punto y coma, y ""comillas""";No;'))
        self.assertTrue(lineas[2].startswith("Linterna;Sin categoría;2;Sin ubicación;;Sí;"))

        # --- Servidor B con datos distintos
        s2 = self.nuevo_servidor(self.tmp / "datos_b")
        st, local, _ = pedir(s2.base, "POST", "/api/items", json_body={"nombre": "Ítem local que se pierde"})
        self.assertEqual(st, 201)

        # Restaurar basura no toca nada
        st, err, _ = pedir(s2.base, "POST", "/api/restaurar", cuerpo=b"esto no es un zip", headers={"Content-Type": "application/zip"})
        self.assertEqual(st, 400)
        self.assertIn("error", err)

        # Zip válido pero sin inventario.db
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("otra_cosa.txt", "hola")
        st, err, _ = pedir(s2.base, "POST", "/api/restaurar", cuerpo=buf.getvalue(), headers={"Content-Type": "application/zip"})
        self.assertEqual(st, 400)

        # Zip con una base que no es inventario
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("inventario.db", b"esto no es sqlite")
        st, err, _ = pedir(s2.base, "POST", "/api/restaurar", cuerpo=buf.getvalue(), headers={"Content-Type": "application/zip"})
        self.assertEqual(st, 400)

        # Zip con una base sqlite a la que le faltan tablas
        import sqlite3
        with tempfile.TemporaryDirectory() as td:
            otra = Path(td) / "otra.db"
            con = sqlite3.connect(str(otra))
            con.execute("CREATE TABLE items (id INTEGER PRIMARY KEY, nombre TEXT)")
            con.commit()
            con.close()
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.write(otra, "inventario.db")
            st, err, _ = pedir(s2.base, "POST", "/api/restaurar", cuerpo=buf.getvalue(), headers={"Content-Type": "application/zip"})
            self.assertEqual(st, 400)

        # Los intentos inválidos no modificaron los datos de B
        st, items_antes, _ = pedir(s2.base, "GET", "/api/items")
        self.assertEqual([i["nombre"] for i in items_antes], ["Ítem local que se pierde"])

        # Restauración válida
        st, res, _ = pedir(s2.base, "POST", "/api/restaurar", cuerpo=zip_bytes, headers={"Content-Type": "application/zip"})
        self.assertEqual(st, 200)
        self.assertEqual(res, {"ok": True, "items": 2})

        st, items, _ = pedir(s2.base, "GET", "/api/items")
        self.assertCountEqual([i["nombre"] for i in items], ['Libro "raro"; con punto y coma', "Linterna"])
        linterna = next(i for i in items if i["nombre"] == "Linterna")
        self.assertEqual(linterna["foto_url"], foto_url)
        st, img, _ = pedir(s2.base, "GET", foto_url, raw=True)
        self.assertEqual(st, 200)
        self.assertEqual(img, PNG_1X1)

        st, cats2, _ = pedir(s2.base, "GET", "/api/categorias")
        self.assertCountEqual([c["nombre"] for c in cats2], ["Libros", "Electrónica", "Herramientas"])
        st, ubis2, _ = pedir(s2.base, "GET", "/api/ubicaciones")
        self.assertEqual(len(ubis2), 2)

        # Copia previa automática del estado de B
        respaldos = sorted((self.tmp / "datos_b" / "respaldos").glob("previo_restauracion_*.zip"))
        self.assertEqual(len(respaldos), 1)
        with zipfile.ZipFile(respaldos[0]) as z:
            self.assertIn("inventario.db", z.namelist())

        # Restaurar esa copia previa en un servidor C devuelve el estado anterior de B
        s3 = self.nuevo_servidor(self.tmp / "datos_c")
        st, res3, _ = pedir(s3.base, "POST", "/api/restaurar", cuerpo=respaldos[0].read_bytes(), headers={"Content-Type": "application/zip"})
        self.assertEqual(st, 200)
        self.assertEqual(res3, {"ok": True, "items": 1})
        st, items3, _ = pedir(s3.base, "GET", "/api/items")
        self.assertEqual([i["nombre"] for i in items3], ["Ítem local que se pierde"])

    # ------------------------------------------------------------- estáticos
    def test_estaticos_y_raiz(self):
        st, cuerpo, cab = self.api("GET", "/", raw=True)
        self.assertEqual(st, 200)
        self.assertIn("text/html", cab.get("Content-Type", ""))
        self.assertIn(b"<title>Inventario</title>", cuerpo)
        st, cuerpo, cab = self.api("GET", "/app.js", raw=True)
        self.assertEqual(st, 200)
        self.assertIn("javascript", cab.get("Content-Type", ""))
        st, cuerpo, cab = self.api("GET", "/estilos.css", raw=True)
        self.assertEqual(st, 200)
        self.assertIn("text/css", cab.get("Content-Type", ""))
        self.assertEqual(self.api("GET", "/no-existe.html", raw=True)[0], 404)
        self.assertEqual(self.api("POST", "/", raw=True)[0], 405)


if __name__ == "__main__":
    unittest.main(verbosity=2)
