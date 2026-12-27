#!/usr/bin/env python3
"""Inventario personal: servidor local hecho solo con la biblioteca estándar de Python.

Uso:
    python app.py [--puerto 8765] [--datos RUTA] [--no-abrir]
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import threading
import traceback
import unicodedata
import webbrowser
import zipfile
from contextlib import contextmanager
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

BASE_DIR = Path(__file__).resolve().parent
ESTATICOS_DIR = BASE_DIR / "static"

# Rutas de datos (se configuran en main() con --datos)
DATOS = BASE_DIR / "datos"
DB_PATH = DATOS / "inventario.db"
FOTOS_DIR = DATOS / "fotos"
RESPALDOS_DIR = DATOS / "respaldos"

# Límites
MAX_JSON = 1 * 1024 * 1024
MAX_FOTO = 10 * 1024 * 1024
MAX_RESPALDO = 500 * 1024 * 1024
MAX_NOMBRE_ITEM = 200
MAX_OBSERVACIONES = 5000
MAX_CANTIDAD = 1_000_000
MAX_NOMBRE_CATEGORIA = 80
MAX_NOMBRE_UBICACION = 120
MAX_NOMBRE_UBICACION_PADRE_LARGO = 120

TIPOS_UBICACION = ("ambiente", "mueble", "contenedor")
CATEGORIAS_SEMILLA = ("Libros", "Electrónica", "Herramientas")

RE_FOTO_SEGURA = re.compile(r"^[A-Za-z0-9_-][A-Za-z0-9._-]*$")
MIME_FOTOS = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}

ESTATICOS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/estilos.css": ("estilos.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}

COLUMNAS_REQUERIDAS = {
    "categorias": {"id", "nombre"},
    "ubicaciones": {"id", "nombre", "padre_id", "tipo"},
    "items": {
        "id", "nombre", "categoria_id", "ubicacion_id", "cantidad",
        "observaciones", "foto", "creado_en", "actualizado_en",
    },
}

BLOQUEO = threading.Lock()  # serializa respaldo y restauración

SQL_ITEM = """
SELECT i.id, i.nombre, i.categoria_id, c.nombre AS categoria_nombre,
       i.ubicacion_id, i.cantidad, i.observaciones, i.foto,
       i.creado_en, i.actualizado_en
FROM items i
LEFT JOIN categorias c ON c.id = i.categoria_id
"""


class ErrorHTTP(Exception):
    def __init__(self, status: int, mensaje: str):
        super().__init__(mensaje)
        self.status = status
        self.mensaje = mensaje


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def configurar_datos(ruta: Path | str) -> None:
    global DATOS, DB_PATH, FOTOS_DIR, RESPALDOS_DIR
    DATOS = Path(ruta).expanduser().resolve()
    DB_PATH = DATOS / "inventario.db"
    FOTOS_DIR = DATOS / "fotos"
    RESPALDOS_DIR = DATOS / "respaldos"


def normalizar(texto: str) -> str:
    """Minúsculas, sin acentos y con espacios colapsados (para comparar y buscar)."""
    descompuesto = unicodedata.normalize("NFD", texto)
    sin_acentos = "".join(c for c in descompuesto if not unicodedata.combining(c))
    return " ".join(sin_acentos.casefold().split())


def ahora_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def plural(n: int, singular: str, plural_: str) -> str:
    return f"{n} {singular if n == 1 else plural_}"


def es_nombre_foto_seguro(nombre: str) -> bool:
    return bool(nombre) and ".." not in nombre and bool(RE_FOTO_SEGURA.match(nombre))


def borrar_archivo_foto(nombre: str | None) -> None:
    if not nombre or not es_nombre_foto_seguro(nombre):
        return
    try:
        (FOTOS_DIR / nombre).unlink(missing_ok=True)
    except OSError:
        pass


@contextmanager
def conexion():
    con = sqlite3.connect(str(DB_PATH), timeout=15)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


# ---------------------------------------------------------------------------
# Base de datos
# ---------------------------------------------------------------------------

ESQUEMA = """
CREATE TABLE IF NOT EXISTS meta (
    clave TEXT PRIMARY KEY,
    valor TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS categorias (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS ubicaciones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL,
    padre_id INTEGER NULL REFERENCES ubicaciones(id),
    tipo TEXT NULL CHECK (tipo IS NULL OR tipo IN ('ambiente', 'mueble', 'contenedor'))
);
CREATE TABLE IF NOT EXISTS items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nombre TEXT NOT NULL,
    categoria_id INTEGER NULL REFERENCES categorias(id),
    ubicacion_id INTEGER NULL REFERENCES ubicaciones(id),
    cantidad INTEGER NOT NULL DEFAULT 1 CHECK (cantidad >= 0),
    observaciones TEXT NOT NULL DEFAULT '',
    foto TEXT NULL,
    creado_en TEXT NOT NULL,
    actualizado_en TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_categoria ON items(categoria_id);
CREATE INDEX IF NOT EXISTS idx_items_ubicacion ON items(ubicacion_id);
CREATE INDEX IF NOT EXISTS idx_ubicaciones_padre ON ubicaciones(padre_id);
"""


def inicializar_bd(datos_dir: Path | None = None) -> None:
    datos_dir = Path(datos_dir or DATOS)
    datos_dir.mkdir(parents=True, exist_ok=True)
    (datos_dir / "fotos").mkdir(exist_ok=True)
    (datos_dir / "respaldos").mkdir(exist_ok=True)
    con = sqlite3.connect(str(datos_dir / "inventario.db"))
    try:
        con.executescript(ESQUEMA)
        ya_sembrado = con.execute("SELECT valor FROM meta WHERE clave = 'semilla_aplicada'").fetchone()
        if ya_sembrado is None:
            total = con.execute("SELECT COUNT(*) FROM categorias").fetchone()[0]
            if total == 0:
                con.executemany(
                    "INSERT INTO categorias (nombre) VALUES (?)",
                    [(n,) for n in CATEGORIAS_SEMILLA],
                )
            con.execute("INSERT OR REPLACE INTO meta (clave, valor) VALUES ('semilla_aplicada', '1')")
        con.commit()
    finally:
        con.close()


# ---------------------------------------------------------------------------
# Ítems
# ---------------------------------------------------------------------------

def _mapa_ubicaciones(con: sqlite3.Connection) -> dict[int, dict]:
    filas = con.execute("SELECT id, nombre, padre_id, tipo FROM ubicaciones").fetchall()
    return {f["id"]: dict(f) for f in filas}


def ruta_ubicacion(uid: int | None, mapa: dict[int, dict]) -> str | None:
    if uid is None or uid not in mapa:
        return None
    partes: list[str] = []
    vistos: set[int] = set()
    actual: int | None = uid
    while actual is not None and actual in mapa and actual not in vistos:
        vistos.add(actual)
        partes.append(mapa[actual]["nombre"])
        actual = mapa[actual]["padre_id"]
    return " > ".join(reversed(partes))


def serializar_item(fila: sqlite3.Row, mapa: dict[int, dict]) -> dict:
    uid = fila["ubicacion_id"]
    return {
        "id": fila["id"],
        "nombre": fila["nombre"],
        "categoria_id": fila["categoria_id"],
        "categoria_nombre": fila["categoria_nombre"],
        "ubicacion_id": uid,
        "ubicacion_nombre": mapa[uid]["nombre"] if uid in mapa else None,
        "ubicacion_ruta": ruta_ubicacion(uid, mapa),
        "cantidad": fila["cantidad"],
        "observaciones": fila["observaciones"],
        "foto_url": f"/fotos/{fila['foto']}" if fila["foto"] else None,
        "creado_en": fila["creado_en"],
        "actualizado_en": fila["actualizado_en"],
    }


def obtener_item(con: sqlite3.Connection, item_id: int) -> dict:
    fila = con.execute(SQL_ITEM + " WHERE i.id = ?", (item_id,)).fetchone()
    if fila is None:
        raise ErrorHTTP(404, "Ítem no encontrado.")
    return serializar_item(fila, _mapa_ubicaciones(con))


def _entero_no_bool(valor, mensaje: str) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ErrorHTTP(400, mensaje)
    return valor


def _entero_query(texto: str, nombre: str) -> int:
    try:
        valor = int(texto)
    except (TypeError, ValueError):
        raise ErrorHTTP(400, f"El parámetro {nombre} debe ser un número entero.")
    if valor < 1:
        raise ErrorHTTP(400, f"El parámetro {nombre} debe ser un número entero positivo.")
    return valor


def subarbol_ids(con: sqlite3.Connection, uid: int) -> list[int]:
    filas = con.execute(
        """
        WITH RECURSIVE sub(id) AS (
            SELECT id FROM ubicaciones WHERE id = ?
            UNION ALL
            SELECT u.id FROM ubicaciones u JOIN sub ON u.padre_id = sub.id
        )
        SELECT id FROM sub
        """,
        (uid,),
    ).fetchall()
    if not filas:
        raise ErrorHTTP(404, "La ubicación no existe.")
    return [f["id"] for f in filas]


def validar_item(con: sqlite3.Connection, datos: dict, existente: sqlite3.Row | None = None) -> dict:
    if existente is None:
        campos = {
            "nombre": None,
            "categoria_id": None,
            "ubicacion_id": None,
            "cantidad": 1,
            "observaciones": "",
        }
    else:
        campos = {
            "nombre": existente["nombre"],
            "categoria_id": existente["categoria_id"],
            "ubicacion_id": existente["ubicacion_id"],
            "cantidad": existente["cantidad"],
            "observaciones": existente["observaciones"],
        }

    if existente is None or "nombre" in datos:
        nombre = datos.get("nombre")
        if not isinstance(nombre, str) or not nombre.strip():
            raise ErrorHTTP(400, "El nombre es obligatorio.")
        nombre = nombre.strip()
        if len(nombre) > MAX_NOMBRE_ITEM:
            raise ErrorHTTP(400, f"El nombre no puede superar los {MAX_NOMBRE_ITEM} caracteres.")
        campos["nombre"] = nombre

    if "categoria_id" in datos:
        cat = datos["categoria_id"]
        if cat is not None:
            cat = _entero_no_bool(cat, "La categoría indicada no es válida.")
            existe = con.execute("SELECT 1 FROM categorias WHERE id = ?", (cat,)).fetchone()
            if not existe:
                raise ErrorHTTP(400, "La categoría indicada no existe.")
        campos["categoria_id"] = cat

    if "ubicacion_id" in datos:
        ubi = datos["ubicacion_id"]
        if ubi is not None:
            ubi = _entero_no_bool(ubi, "La ubicación indicada no es válida.")
            existe = con.execute("SELECT 1 FROM ubicaciones WHERE id = ?", (ubi,)).fetchone()
            if not existe:
                raise ErrorHTTP(400, "La ubicación indicada no existe.")
        campos["ubicacion_id"] = ubi

    if "cantidad" in datos:
        cant = datos["cantidad"]
        if isinstance(cant, bool) or not isinstance(cant, int):
            raise ErrorHTTP(400, "La cantidad debe ser un número entero.")
        if cant < 0 or cant > MAX_CANTIDAD:
            raise ErrorHTTP(400, f"La cantidad debe estar entre 0 y {MAX_CANTIDAD}.")
        campos["cantidad"] = cant

    if "observaciones" in datos:
        obs = datos["observaciones"]
        if obs is None:
            obs = ""
        if not isinstance(obs, str):
            raise ErrorHTTP(400, "Las observaciones deben ser texto.")
        if len(obs) > MAX_OBSERVACIONES:
            raise ErrorHTTP(400, f"Las observaciones no pueden superar los {MAX_OBSERVACIONES} caracteres.")
        campos["observaciones"] = obs

    return campos


def listar_items(con: sqlite3.Connection, consulta: dict) -> list[dict]:
    where: list[str] = []
    params: list = []

    cat_texto = (consulta.get("categoria_id") or [""])[0]
    if cat_texto != "":
        where.append("i.categoria_id = ?")
        params.append(_entero_query(cat_texto, "categoria_id"))
    if (consulta.get("sin_categoria") or [""])[0] == "1":
        where.append("i.categoria_id IS NULL")

    ubi_texto = (consulta.get("ubicacion_id") or [""])[0]
    if ubi_texto != "":
        uid = _entero_query(ubi_texto, "ubicacion_id")
        ids = subarbol_ids(con, uid)
        where.append("i.ubicacion_id IN (%s)" % ",".join("?" * len(ids)))
        params.extend(ids)
    if (consulta.get("sin_ubicacion") or [""])[0] == "1":
        where.append("i.ubicacion_id IS NULL")

    sql = SQL_ITEM
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY i.nombre COLLATE NOCASE, i.id"
    filas = con.execute(sql, params).fetchall()
    mapa = _mapa_ubicaciones(con)
    items = [serializar_item(f, mapa) for f in filas]

    q = (consulta.get("q") or [""])[0].strip()
    if q:
        nq = normalizar(q)

        def coincide(item: dict) -> bool:
            texto = " ".join(filter(None, [
                item["nombre"],
                item["observaciones"],
                item["categoria_nombre"] or "",
                item["ubicacion_ruta"] or "",
            ]))
            return nq in normalizar(texto)

        items = [it for it in items if coincide(it)]
    return items


def crear_item(con: sqlite3.Connection, datos: dict) -> dict:
    campos = validar_item(con, datos)
    ahora = ahora_iso()
    cur = con.execute(
        """
        INSERT INTO items (nombre, categoria_id, ubicacion_id, cantidad, observaciones, foto, creado_en, actualizado_en)
        VALUES (?, ?, ?, ?, ?, NULL, ?, ?)
        """,
        (
            campos["nombre"], campos["categoria_id"], campos["ubicacion_id"],
            campos["cantidad"], campos["observaciones"], ahora, ahora,
        ),
    )
    return obtener_item(con, cur.lastrowid)


def actualizar_item(con: sqlite3.Connection, item_id: int, datos: dict) -> dict:
    fila = con.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
    if fila is None:
        raise ErrorHTTP(404, "Ítem no encontrado.")
    campos = validar_item(con, datos, existente=fila)
    con.execute(
        """
        UPDATE items
        SET nombre = ?, categoria_id = ?, ubicacion_id = ?, cantidad = ?, observaciones = ?, actualizado_en = ?
        WHERE id = ?
        """,
        (
            campos["nombre"], campos["categoria_id"], campos["ubicacion_id"],
            campos["cantidad"], campos["observaciones"], ahora_iso(), item_id,
        ),
    )
    return obtener_item(con, item_id)


def eliminar_item(con: sqlite3.Connection, item_id: int) -> None:
    fila = con.execute("SELECT id, foto FROM items WHERE id = ?", (item_id,)).fetchone()
    if fila is None:
        raise ErrorHTTP(404, "Ítem no encontrado.")
    con.execute("DELETE FROM items WHERE id = ?", (item_id,))
    con.commit()
    borrar_archivo_foto(fila["foto"])


# ---------------------------------------------------------------------------
# Fotos
# ---------------------------------------------------------------------------

def detectar_formato(datos: bytes) -> str | None:
    if datos[:3] == b"\xff\xd8\xff":
        return "jpg"
    if datos[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if len(datos) >= 12 and datos[:4] == b"RIFF" and datos[8:12] == b"WEBP":
        return "webp"
    return None


def subir_foto(con: sqlite3.Connection, item_id: int, datos: bytes) -> dict:
    fila = con.execute("SELECT id, foto FROM items WHERE id = ?", (item_id,)).fetchone()
    if fila is None:
        raise ErrorHTTP(404, "Ítem no encontrado.")
    if not datos:
        raise ErrorHTTP(400, "La imagen está vacía.")
    if len(datos) > MAX_FOTO:
        raise ErrorHTTP(413, "La foto supera el máximo de 10 MB.")
    formato = detectar_formato(datos)
    if formato is None:
        raise ErrorHTTP(400, "Formato de imagen no admitido. Usá JPG, PNG o WEBP.")

    anterior = fila["foto"]
    nombre = f"{item_id}_{secrets.token_hex(4)}.{formato}"
    FOTOS_DIR.mkdir(parents=True, exist_ok=True)
    destino = FOTOS_DIR / nombre
    destino.write_bytes(datos)
    try:
        con.execute(
            "UPDATE items SET foto = ?, actualizado_en = ? WHERE id = ?",
            (nombre, ahora_iso(), item_id),
        )
        con.commit()
    except Exception:
        try:
            destino.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    if anterior and anterior != nombre:
        borrar_archivo_foto(anterior)
    return obtener_item(con, item_id)


def quitar_foto(con: sqlite3.Connection, item_id: int) -> dict:
    fila = con.execute("SELECT id, foto FROM items WHERE id = ?", (item_id,)).fetchone()
    if fila is None:
        raise ErrorHTTP(404, "Ítem no encontrado.")
    anterior = fila["foto"]
    if anterior:
        con.execute(
            "UPDATE items SET foto = NULL, actualizado_en = ? WHERE id = ?",
            (ahora_iso(), item_id),
        )
        con.commit()
        borrar_archivo_foto(anterior)
    return obtener_item(con, item_id)


# ---------------------------------------------------------------------------
# Categorías
# ---------------------------------------------------------------------------

def _serializar_categoria(fila: sqlite3.Row) -> dict:
    return {"id": fila["id"], "nombre": fila["nombre"], "items_count": fila["items_count"]}


SQL_CATEGORIA = """
SELECT c.id, c.nombre, (SELECT COUNT(*) FROM items i WHERE i.categoria_id = c.id) AS items_count
FROM categorias c
"""


def listar_categorias(con: sqlite3.Connection) -> list[dict]:
    filas = con.execute(SQL_CATEGORIA).fetchall()
    categorias = [_serializar_categoria(f) for f in filas]
    categorias.sort(key=lambda c: (normalizar(c["nombre"]), c["id"]))
    return categorias


def _validar_nombre_categoria(con: sqlite3.Connection, nombre, excluir_id: int | None = None) -> str:
    if not isinstance(nombre, str) or not nombre.strip():
        raise ErrorHTTP(400, "El nombre de la categoría es obligatorio.")
    nombre = nombre.strip()
    if len(nombre) > MAX_NOMBRE_CATEGORIA:
        raise ErrorHTTP(400, f"El nombre no puede superar los {MAX_NOMBRE_CATEGORIA} caracteres.")
    objetivo = normalizar(nombre)
    filas = con.execute("SELECT id, nombre FROM categorias").fetchall()
    for f in filas:
        if excluir_id is not None and f["id"] == excluir_id:
            continue
        if normalizar(f["nombre"]) == objetivo:
            raise ErrorHTTP(409, "Ya existe una categoría con ese nombre.")
    return nombre


def crear_categoria(con: sqlite3.Connection, datos: dict) -> dict:
    nombre = _validar_nombre_categoria(con, datos.get("nombre"))
    cur = con.execute("INSERT INTO categorias (nombre) VALUES (?)", (nombre,))
    return {"id": cur.lastrowid, "nombre": nombre, "items_count": 0}


def actualizar_categoria(con: sqlite3.Connection, cat_id: int, datos: dict) -> dict:
    fila = con.execute(SQL_CATEGORIA + " WHERE c.id = ?", (cat_id,)).fetchone()
    if fila is None:
        raise ErrorHTTP(404, "Categoría no encontrada.")
    if "nombre" in datos:
        nombre = _validar_nombre_categoria(con, datos.get("nombre"), excluir_id=cat_id)
        con.execute("UPDATE categorias SET nombre = ? WHERE id = ?", (nombre, cat_id))
    fila = con.execute(SQL_CATEGORIA + " WHERE c.id = ?", (cat_id,)).fetchone()
    return _serializar_categoria(fila)


def eliminar_categoria(con: sqlite3.Connection, cat_id: int) -> None:
    fila = con.execute(SQL_CATEGORIA + " WHERE c.id = ?", (cat_id,)).fetchone()
    if fila is None:
        raise ErrorHTTP(404, "Categoría no encontrada.")
    if fila["items_count"] > 0:
        raise ErrorHTTP(
            409,
            f"No se puede eliminar: la categoría está en uso por {plural(fila['items_count'], 'ítem', 'ítems')}.",
        )
    con.execute("DELETE FROM categorias WHERE id = ?", (cat_id,))


# ---------------------------------------------------------------------------
# Ubicaciones
# ---------------------------------------------------------------------------

def _validar_ubicacion(con: sqlite3.Connection, datos: dict, excluir_id: int | None = None) -> tuple[str, int | None, str | None]:
    nombre = datos.get("nombre")
    if not isinstance(nombre, str) or not nombre.strip():
        raise ErrorHTTP(400, "El nombre de la ubicación es obligatorio.")
    nombre = nombre.strip()
    if len(nombre) > MAX_NOMBRE_UBICACION:
        raise ErrorHTTP(400, f"El nombre no puede superar los {MAX_NOMBRE_UBICACION} caracteres.")

    padre_id = datos.get("padre_id")
    if padre_id is not None:
        padre_id = _entero_no_bool(padre_id, "La ubicación padre indicada no es válida.")
        if excluir_id is not None and padre_id == excluir_id:
            raise ErrorHTTP(400, "Una ubicación no puede ser su propia ubicación padre.")
        existe = con.execute("SELECT 1 FROM ubicaciones WHERE id = ?", (padre_id,)).fetchone()
        if not existe:
            raise ErrorHTTP(400, "La ubicación padre no existe.")

    tipo = datos.get("tipo")
    if tipo is not None:
        if not isinstance(tipo, str) or tipo not in TIPOS_UBICACION:
            raise ErrorHTTP(400, "Tipo de ubicación inválido. Valores permitidos: ambiente, mueble, contenedor.")

    if excluir_id is not None:
        filas = con.execute("SELECT id, nombre, padre_id FROM ubicaciones").fetchall()
        descendientes = _descendientes(filas, excluir_id)
        if padre_id is not None and padre_id in descendientes:
            raise ErrorHTTP(400, "No se puede mover una ubicación dentro de sí misma o de una sububicación.")

    objetivo = normalizar(nombre)
    filas = con.execute("SELECT id, nombre, padre_id FROM ubicaciones").fetchall()
    for f in filas:
        if excluir_id is not None and f["id"] == excluir_id:
            continue
        if f["padre_id"] == padre_id and normalizar(f["nombre"]) == objetivo:
            raise ErrorHTTP(409, "Ya existe una ubicación con ese nombre en ese nivel.")

    return nombre, padre_id, tipo


def _descendientes(filas, raiz_id: int) -> set[int]:
    hijos: dict[int | None, list[int]] = {}
    for f in filas:
        hijos.setdefault(f["padre_id"], []).append(f["id"])
    resultado: set[int] = set()
    pendientes = list(hijos.get(raiz_id, []))
    while pendientes:
        actual = pendientes.pop()
        if actual in resultado:
            continue
        resultado.add(actual)
        pendientes.extend(hijos.get(actual, []))
    return resultado


def listar_ubicaciones(con: sqlite3.Connection) -> list[dict]:
    nodos = con.execute("SELECT id, nombre, padre_id, tipo FROM ubicaciones").fetchall()
    directos = {
        f["ubicacion_id"]: f["n"]
        for f in con.execute(
            "SELECT ubicacion_id, COUNT(*) AS n FROM items WHERE ubicacion_id IS NOT NULL GROUP BY ubicacion_id"
        ).fetchall()
    }
    hijos: dict[int | None, list[int]] = {}
    for n in nodos:
        hijos.setdefault(n["padre_id"], []).append(n["id"])

    cache_subarbol: dict[int, int] = {}

    def contar_subarbol(nid: int) -> int:
        if nid in cache_subarbol:
            return cache_subarbol[nid]
        total = directos.get(nid, 0)
        for h in hijos.get(nid, []):
            total += contar_subarbol(h)
        cache_subarbol[nid] = total
        return total

    resultado = []
    for n in nodos:
        resultado.append({
            "id": n["id"],
            "nombre": n["nombre"],
            "padre_id": n["padre_id"],
            "tipo": n["tipo"],
            "items_directos": directos.get(n["id"], 0),
            "items_subarbol": contar_subarbol(n["id"]),
        })
    resultado.sort(key=lambda u: (normalizar(u["nombre"]), u["id"]))
    return resultado


def _obtener_ubicacion_serializada(con: sqlite3.Connection, ubi_id: int) -> dict:
    for u in listar_ubicaciones(con):
        if u["id"] == ubi_id:
            return u
    raise ErrorHTTP(404, "Ubicación no encontrada.")


def crear_ubicacion(con: sqlite3.Connection, datos: dict) -> dict:
    cuerpo = {
        "nombre": datos.get("nombre"),
        "padre_id": datos.get("padre_id"),
        "tipo": datos.get("tipo"),
    }
    nombre, padre_id, tipo = _validar_ubicacion(con, cuerpo)
    cur = con.execute(
        "INSERT INTO ubicaciones (nombre, padre_id, tipo) VALUES (?, ?, ?)",
        (nombre, padre_id, tipo),
    )
    return _obtener_ubicacion_serializada(con, cur.lastrowid)


def actualizar_ubicacion(con: sqlite3.Connection, ubi_id: int, datos: dict) -> dict:
    fila = con.execute("SELECT id, nombre, padre_id, tipo FROM ubicaciones WHERE id = ?", (ubi_id,)).fetchone()
    if fila is None:
        raise ErrorHTTP(404, "Ubicación no encontrada.")
    cuerpo = {
        "nombre": datos.get("nombre", fila["nombre"]),
        "padre_id": datos["padre_id"] if "padre_id" in datos else fila["padre_id"],
        "tipo": datos["tipo"] if "tipo" in datos else fila["tipo"],
    }
    nombre, padre_id, tipo = _validar_ubicacion(con, cuerpo, excluir_id=ubi_id)
    con.execute(
        "UPDATE ubicaciones SET nombre = ?, padre_id = ?, tipo = ? WHERE id = ?",
        (nombre, padre_id, tipo, ubi_id),
    )
    return _obtener_ubicacion_serializada(con, ubi_id)


def eliminar_ubicacion(con: sqlite3.Connection, ubi_id: int) -> None:
    fila = con.execute("SELECT id FROM ubicaciones WHERE id = ?", (ubi_id,)).fetchone()
    if fila is None:
        raise ErrorHTTP(404, "Ubicación no encontrada.")
    sububicaciones = con.execute("SELECT COUNT(*) FROM ubicaciones WHERE padre_id = ?", (ubi_id,)).fetchone()[0]
    if sububicaciones > 0:
        raise ErrorHTTP(409, "No se puede eliminar: la ubicación tiene sububicaciones.")
    items = con.execute("SELECT COUNT(*) FROM items WHERE ubicacion_id = ?", (ubi_id,)).fetchone()[0]
    if items > 0:
        raise ErrorHTTP(409, f"No se puede eliminar: la ubicación contiene {plural(items, 'ítem', 'ítems')}.")
    con.execute("DELETE FROM ubicaciones WHERE id = ?", (ubi_id,))


# ---------------------------------------------------------------------------
# Respaldo, restauración y CSV
# ---------------------------------------------------------------------------

def crear_zip_respaldo(datos_dir: Path | str) -> bytes:
    datos_dir = Path(datos_dir)
    with tempfile.TemporaryDirectory() as tmp:
        copia = Path(tmp) / "inventario.db"
        origen = sqlite3.connect(str(datos_dir / "inventario.db"))
        destino = sqlite3.connect(str(copia))
        try:
            origen.backup(destino)
        finally:
            destino.close()
            origen.close()
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(copia, "inventario.db")
            fotos = datos_dir / "fotos"
            if fotos.is_dir():
                for archivo in sorted(fotos.iterdir()):
                    if archivo.is_file():
                        z.write(archivo, "fotos/" + archivo.name)
        return buffer.getvalue()


def restaurar_respaldo(datos_dir: Path | str, datos_zip: bytes) -> dict:
    datos_dir = Path(datos_dir)
    if not datos_zip:
        raise ErrorHTTP(400, "El archivo de respaldo está vacío.")
    try:
        z = zipfile.ZipFile(io.BytesIO(datos_zip))
    except zipfile.BadZipFile:
        raise ErrorHTTP(400, "El archivo no es una copia de seguridad válida (no es un zip).")

    with z:
        nombres = z.namelist()
        if "inventario.db" not in nombres:
            raise ErrorHTTP(400, "La copia de seguridad no contiene inventario.db.")
        try:
            db_bytes = z.read("inventario.db")
        except Exception:
            raise ErrorHTTP(400, "No se pudo leer la base de datos de la copia de seguridad.")

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            tmp_db = tmp_path / "inventario.db"
            tmp_db.write_bytes(db_bytes)

            # Validar la base restaurada antes de tocar nada
            try:
                con = sqlite3.connect(str(tmp_db))
                try:
                    tablas = {f[0] for f in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
                    for tabla, columnas in COLUMNAS_REQUERIDAS.items():
                        if tabla not in tablas:
                            raise ValueError(f"falta la tabla {tabla}")
                        existentes = {f[1] for f in con.execute(f"PRAGMA table_info({tabla})")}
                        if not columnas <= existentes:
                            raise ValueError(f"columnas incompletas en {tabla}")
                    integridad = con.execute("PRAGMA integrity_check").fetchone()
                    if not integridad or integridad[0] != "ok":
                        raise ValueError("integridad")
                    con.execute("CREATE TABLE IF NOT EXISTS meta (clave TEXT PRIMARY KEY, valor TEXT NOT NULL)")
                    con.execute("INSERT OR REPLACE INTO meta (clave, valor) VALUES ('semilla_aplicada', '1')")
                    con.commit()
                finally:
                    con.close()
            except ErrorHTTP:
                raise
            except Exception:
                raise ErrorHTTP(400, "La base de datos de la copia no es válida o está dañada.")

            # Extraer fotos a una carpeta temporal (solo nombres seguros)
            fotos_tmp = tmp_path / "fotos_nuevas"
            fotos_tmp.mkdir()
            for info in z.infolist():
                if info.is_dir() or not info.filename.startswith("fotos/"):
                    continue
                nombre = info.filename[len("fotos/"):]
                if "/" in nombre or "\\" in nombre or not es_nombre_foto_seguro(nombre):
                    continue
                with z.open(info) as origen_f, open(fotos_tmp / nombre, "wb") as destino_f:
                    shutil.copyfileobj(origen_f, destino_f)

            # Copia previa automática del estado actual
            respaldos = datos_dir / "respaldos"
            respaldos.mkdir(parents=True, exist_ok=True)
            sello = datetime.now().strftime("%Y%m%d-%H%M%S")
            previo = respaldos / f"previo_restauracion_{sello}.zip"
            n = 1
            while previo.exists():
                previo = respaldos / f"previo_restauracion_{sello}_{n}.zip"
                n += 1
            previo.write_bytes(crear_zip_respaldo(datos_dir))

            # Reemplazar base y fotos
            shutil.copyfile(tmp_db, datos_dir / "inventario.db")
            fotos_dir = datos_dir / "fotos"
            fotos_dir.mkdir(parents=True, exist_ok=True)
            for archivo in fotos_dir.iterdir():
                if archivo.is_file():
                    archivo.unlink()
                elif archivo.is_dir():
                    shutil.rmtree(archivo)
            for archivo in fotos_tmp.iterdir():
                shutil.copyfile(archivo, fotos_dir / archivo.name)

    con = sqlite3.connect(str(datos_dir / "inventario.db"))
    try:
        total = con.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    finally:
        con.close()
    return {"ok": True, "items": total}


def exportar_csv(con: sqlite3.Connection) -> bytes:
    mapa = _mapa_ubicaciones(con)
    filas = con.execute(SQL_ITEM + " ORDER BY i.nombre COLLATE NOCASE, i.id").fetchall()
    salida = io.StringIO(newline="")
    escritor = csv.writer(salida, delimiter=";", lineterminator="\r\n")
    escritor.writerow([
        "nombre", "categoria", "cantidad", "ubicacion", "observaciones",
        "foto", "creado_en", "actualizado_en",
    ])
    for f in filas:
        escritor.writerow([
            f["nombre"],
            f["categoria_nombre"] or "Sin categoría",
            f["cantidad"],
            ruta_ubicacion(f["ubicacion_id"], mapa) or "Sin ubicación",
            f["observaciones"],
            "Sí" if f["foto"] else "No",
            f["creado_en"],
            f["actualizado_en"],
        ])
    return salida.getvalue().encode("utf-8-sig")


# ---------------------------------------------------------------------------
# Servidor HTTP
# ---------------------------------------------------------------------------

class Manejador(BaseHTTPRequestHandler):
    server_version = "InventarioLocal/1.0"

    def log_message(self, formato, *args):  # sin ruido en la consola
        pass

    # --- verbos -----------------------------------------------------------
    def do_GET(self):
        self._despachar("GET")

    def do_POST(self):
        self._despachar("POST")

    def do_PUT(self):
        self._despachar("PUT")

    def do_DELETE(self):
        self._despachar("DELETE")

    # --- utilidades de respuesta -------------------------------------------
    def _enviar(self, status: int, cuerpo: bytes = b"", content_type: str = "application/json; charset=utf-8", headers: dict | None = None):
        self.send_response(status)
        if status != 204:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for clave, valor in (headers or {}).items():
            self.send_header(clave, valor)
        self.end_headers()
        if cuerpo and status != 204:
            self.wfile.write(cuerpo)

    def _json(self, obj, status: int = 200, headers: dict | None = None):
        cuerpo = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self._enviar(status, cuerpo, "application/json; charset=utf-8", headers)

    def _enviar_error(self, status: int, mensaje: str):
        self._json({"error": mensaje}, status)

    def _texto(self, status: int, mensaje: str):
        self._enviar(status, mensaje.encode("utf-8"), "text/plain; charset=utf-8")

    # --- lectura de cuerpos ------------------------------------------------
    def _leer_cuerpo(self, maximo: int) -> bytes:
        largo_txt = self.headers.get("Content-Length")
        if largo_txt is None:
            raise ErrorHTTP(400, "Falta el encabezado Content-Length.")
        try:
            largo = int(largo_txt)
        except ValueError:
            raise ErrorHTTP(400, "Content-Length inválido.")
        if largo < 0:
            raise ErrorHTTP(400, "Content-Length inválido.")
        if largo > maximo:
            restante = largo
            while restante > 0:
                trozo = self.rfile.read(min(65536, restante))
                if not trozo:
                    break
                restante -= len(trozo)
            self.close_connection = True
            raise ErrorHTTP(413, f"El contenido supera el máximo permitido ({maximo // (1024 * 1024)} MB).")
        datos = self.rfile.read(largo) if largo else b""
        if len(datos) != largo:
            raise ErrorHTTP(400, "Cuerpo incompleto.")
        return datos

    def _leer_json(self) -> dict:
        datos = self._leer_cuerpo(MAX_JSON)
        try:
            obj = json.loads(datos.decode("utf-8"))
        except Exception:
            raise ErrorHTTP(400, "JSON inválido.")
        if not isinstance(obj, dict):
            raise ErrorHTTP(400, "Se esperaba un objeto JSON.")
        return obj

    # --- despacho ----------------------------------------------------------
    def _despachar(self, metodo: str):
        partes = urlsplit(self.path)
        ruta = unquote(partes.path)
        consulta = parse_qs(partes.query, keep_blank_values=True)
        try:
            if ruta.startswith("/api/"):
                self._api(metodo, ruta, consulta)
            elif ruta.startswith("/fotos/"):
                if metodo != "GET":
                    raise ErrorHTTP(405, "Método no permitido.")
                self._servir_foto(ruta[len("/fotos/"):])
            elif metodo == "GET":
                self._servir_estatico(ruta)
            else:
                raise ErrorHTTP(405, "Método no permitido.")
        except ErrorHTTP as e:
            self._enviar_error(e.status, e.mensaje)
        except (BrokenPipeError, ConnectionError):
            pass
        except Exception:
            traceback.print_exc()
            try:
                self._enviar_error(500, "Error interno del servidor.")
            except Exception:
                pass

    def _api(self, metodo: str, ruta: str, consulta: dict):
        if ruta == "/api/items":
            if metodo == "GET":
                with conexion() as con:
                    self._json(listar_items(con, consulta))
            elif metodo == "POST":
                datos = self._leer_json()
                with conexion() as con:
                    item = crear_item(con, datos)
                self._json(item, 201)
            else:
                raise ErrorHTTP(405, "Método no permitido.")

        elif (m := re.fullmatch(r"/api/items/(\d+)", ruta)):
            iid = int(m.group(1))
            if metodo == "GET":
                with conexion() as con:
                    self._json(obtener_item(con, iid))
            elif metodo == "PUT":
                datos = self._leer_json()
                with conexion() as con:
                    item = actualizar_item(con, iid, datos)
                self._json(item)
            elif metodo == "DELETE":
                with conexion() as con:
                    eliminar_item(con, iid)
                self._enviar(204)
            else:
                raise ErrorHTTP(405, "Método no permitido.")

        elif (m := re.fullmatch(r"/api/items/(\d+)/foto", ruta)):
            iid = int(m.group(1))
            if metodo == "POST":
                datos = self._leer_cuerpo(MAX_FOTO)
                with conexion() as con:
                    item = subir_foto(con, iid, datos)
                self._json(item)
            elif metodo == "DELETE":
                with conexion() as con:
                    item = quitar_foto(con, iid)
                self._json(item)
            else:
                raise ErrorHTTP(405, "Método no permitido.")

        elif ruta == "/api/categorias":
            if metodo == "GET":
                with conexion() as con:
                    self._json(listar_categorias(con))
            elif metodo == "POST":
                datos = self._leer_json()
                with conexion() as con:
                    categoria = crear_categoria(con, datos)
                self._json(categoria, 201)
            else:
                raise ErrorHTTP(405, "Método no permitido.")

        elif (m := re.fullmatch(r"/api/categorias/(\d+)", ruta)):
            cid = int(m.group(1))
            if metodo == "PUT":
                datos = self._leer_json()
                with conexion() as con:
                    categoria = actualizar_categoria(con, cid, datos)
                self._json(categoria)
            elif metodo == "DELETE":
                with conexion() as con:
                    eliminar_categoria(con, cid)
                self._enviar(204)
            else:
                raise ErrorHTTP(405, "Método no permitido.")

        elif ruta == "/api/ubicaciones":
            if metodo == "GET":
                with conexion() as con:
                    self._json(listar_ubicaciones(con))
            elif metodo == "POST":
                datos = self._leer_json()
                with conexion() as con:
                    ubicacion = crear_ubicacion(con, datos)
                self._json(ubicacion, 201)
            else:
                raise ErrorHTTP(405, "Método no permitido.")

        elif (m := re.fullmatch(r"/api/ubicaciones/(\d+)", ruta)):
            uid = int(m.group(1))
            if metodo == "PUT":
                datos = self._leer_json()
                with conexion() as con:
                    ubicacion = actualizar_ubicacion(con, uid, datos)
                self._json(ubicacion)
            elif metodo == "DELETE":
                with conexion() as con:
                    eliminar_ubicacion(con, uid)
                self._enviar(204)
            else:
                raise ErrorHTTP(405, "Método no permitido.")

        elif ruta == "/api/respaldo":
            if metodo != "GET":
                raise ErrorHTTP(405, "Método no permitido.")
            with BLOQUEO:
                datos = crear_zip_respaldo(DATOS)
            sello = datetime.now().strftime("%Y%m%d-%H%M%S")
            self._enviar(
                200, datos, "application/zip",
                {"Content-Disposition": f'attachment; filename="inventario_respaldo_{sello}.zip"'},
            )

        elif ruta == "/api/restaurar":
            if metodo != "POST":
                raise ErrorHTTP(405, "Método no permitido.")
            datos = self._leer_cuerpo(MAX_RESPALDO)
            with BLOQUEO:
                resultado = restaurar_respaldo(DATOS, datos)
            self._json(resultado)

        elif ruta == "/api/exportar.csv":
            if metodo != "GET":
                raise ErrorHTTP(405, "Método no permitido.")
            with conexion() as con:
                datos = exportar_csv(con)
            sello = datetime.now().strftime("%Y%m%d-%H%M%S")
            self._enviar(
                200, datos, "text/csv; charset=utf-8",
                {"Content-Disposition": f'attachment; filename="inventario_{sello}.csv"'},
            )

        else:
            raise ErrorHTTP(404, "Recurso no encontrado.")

    # --- archivos ----------------------------------------------------------
    def _servir_estatico(self, ruta: str):
        entrada = ESTATICOS.get(ruta)
        if entrada is None:
            raise ErrorHTTP(404, "Recurso no encontrado.")
        nombre, tipo = entrada
        archivo = ESTATICOS_DIR / nombre
        if not archivo.is_file():
            raise ErrorHTTP(404, "Archivo no encontrado.")
        self._enviar(200, archivo.read_bytes(), tipo)

    def _servir_foto(self, nombre: str):
        if not es_nombre_foto_seguro(nombre):
            raise ErrorHTTP(404, "Foto no encontrada.")
        archivo = (FOTOS_DIR / nombre).resolve()
        if archivo.parent != FOTOS_DIR.resolve() or not archivo.is_file():
            raise ErrorHTTP(404, "Foto no encontrada.")
        tipo = MIME_FOTOS.get(archivo.suffix.lower(), "application/octet-stream")
        self._enviar(200, archivo.read_bytes(), tipo)


class Servidor(ThreadingHTTPServer):
    allow_reuse_address = False
    allow_reuse_port = False
    daemon_threads = True


def crear_servidor(puerto_inicial: int) -> Servidor:
    if puerto_inicial == 0:
        candidatos = [0]
    else:
        if not (1 <= puerto_inicial <= 65535):
            raise SystemExit("Puerto inválido.")
        fin = min(65535, max(puerto_inicial + 15, 8780))
        candidatos = list(range(puerto_inicial, fin + 1))
    ultimo_error: OSError | None = None
    for puerto in candidatos:
        try:
            return Servidor(("127.0.0.1", puerto), Manejador)
        except OSError as e:
            ultimo_error = e
            if puerto == 0:
                raise
    print(f"No se encontró un puerto libre entre {candidatos[0]} y {candidatos[-1]}: {ultimo_error}", file=sys.stderr)
    raise SystemExit(1)


def main(argv: list[str] | None = None) -> int:
    for flujo in (sys.stdout, sys.stderr):
        try:
            flujo.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="Inventario personal: servidor local.")
    parser.add_argument("--puerto", type=int, default=8765, help="Puerto local (por defecto 8765).")
    parser.add_argument("--datos", default=None, help="Carpeta de datos (por defecto .\\datos).")
    parser.add_argument("--no-abrir", action="store_true", help="No abrir el navegador automáticamente.")
    args = parser.parse_args(argv)

    configurar_datos(args.datos if args.datos else BASE_DIR / "datos")
    inicializar_bd(DATOS)
    servidor = crear_servidor(args.puerto)
    puerto_real = servidor.server_address[1]
    url = f"http://127.0.0.1:{puerto_real}"

    print(f"Inventario disponible en {url}", flush=True)
    print("Dejá esta ventana abierta mientras usás la app. Cerrala (o presioná Ctrl+C) para detenerla.", flush=True)

    if not args.no_abrir:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()

    try:
        servidor.serve_forever(poll_interval=0.3)
    except KeyboardInterrupt:
        pass
    finally:
        servidor.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
