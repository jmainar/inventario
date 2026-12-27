# Inventario personal

Aplicación local para registrar tus cosas por **tipo + cantidad**, saber **dónde están** (árbol de ubicaciones: Ambiente → Mueble → Estante/Caja), con **una foto opcional** y **observaciones** de texto libre por ítem.

Pensada para usarse en **una sola PC con Windows**, por **una sola persona** y **sin internet**. No tiene login, nube ni sincronización.

## Cómo iniciar

1. Hacé doble clic en **`iniciar_inventario.bat`**.
2. Se abre una ventana negra (consola) y, a los pocos segundos, el navegador (Edge o Chrome) en `http://127.0.0.1:8765`.
3. Usá la app normalmente.

**Para detenerla:** cerrá la ventana negra de la consola (o presioná `Ctrl+C` en ella).

- Solo acepta conexiones desde esta PC (`127.0.0.1`).
- Si el puerto 8765 está ocupado, prueba automáticamente con 8766, 8767… hasta 8780.
- Requiere Python 3.14 (ya instalado en esta PC). No usa ninguna librería externa: no hace falta `pip install` ni conexión a internet.

## Dónde están los datos

Todo vive en la carpeta **`datos\`**:

```
datos\
├─ inventario.db   ← base de datos SQLite (ítems, categorías, ubicaciones)
├─ fotos\          ← una foto por ítem (JPG, PNG o WEBP)
└─ respaldos\      ← copias previas automáticas antes de cada restauración
```

## Qué se puede hacer

- **Inventario:** crear, editar y eliminar ítems (nombre obligatorio; categoría, ubicación, cantidad, observaciones y foto opcionales). Búsqueda por nombre, observación, categoría o ubicación (sin distinguir mayúsculas ni acentos) y filtros por categoría y por ubicación (incluye sububicaciones). Se muestra el total de ítems y de unidades filtradas.
- **Ubicaciones:** árbol expandible. Crear en la raíz o dentro de otra ubicación, editar (nombre, tipo y padre), eliminar y ver el contenido de cada ubicación con su cantidad. Tipos: Ambiente, Mueble, Contenedor (o sin tipo).
- **Categorías:** crear, renombrar y eliminar. Arranca con Libros, Electrónica y Herramientas. Una categoría en uso no se puede eliminar.
- **Fotos:** una foto opcional por ítem (JPG, PNG o WEBP, hasta 10 MB). Reemplazarla o quitarla borra el archivo anterior.
- **Respaldo:** botón *Respaldo* en la esquina superior derecha.

## Respaldo y restauración

**Descargar copia de seguridad:** botón *Respaldo → Descargar copia de seguridad*. Se descarga un `.zip` (`inventario_respaldo_AAAAMMDD-HHMMSS.zip`) con `inventario.db` y la carpeta `fotos/`.

**Copia manual (alternativa):** con la app cerrada, copiá la carpeta `datos\` completa a un pendrive, disco externo o nube.

**Restaurar copia:** botón *Respaldo → Restaurar copia…*, elegí el `.zip` y confirmá. Se reemplazan **todos** los datos actuales por los de la copia. Antes de reemplazar, la app guarda automáticamente una copia del estado actual en `datos\respaldos\previo_restauracion_<fecha>.zip` (se puede restaurar igual que cualquier respaldo).

Si el archivo no es una copia válida, no se modifica nada.

## Exportar a CSV

Botón *Respaldo → Exportar CSV*. Genera un archivo con separador `;` y codificación UTF-8 con BOM (se abre bien en Excel), columnas:

`nombre;categoria;cantidad;ubicacion;observaciones;foto;creado_en;actualizado_en`

- `ubicacion` es la ruta completa, por ejemplo `Living > Biblioteca > Estante 2`.
- `foto` vale `Sí` o `No`.
- Las fechas están en formato ISO 8601 (hora local).

## Pruebas

Desde la carpeta del proyecto:

```
python -m unittest discover -s tests -v
```

## Alcance NO incluido en esta versión

- Préstamos (registrar a quién se prestó algo).
- Importar ítems desde CSV/Excel.
- Códigos QR o de barras.
- Papelera, historial de cambios o deshacer.
- Reportes imprimibles.
- Campos estructurados de precio, moneda o fecha de compra: el precio y la fecha van como texto dentro de **Observaciones** (no hay totales por valor ni filtros por fecha).
- Login, multiusuario, acceso desde el celular, nube o sincronización.
- Seguimiento por unidad individual: cada fila es un tipo de objeto con su cantidad y una única ubicación.

## Limitaciones conocidas

- Fotos: máximo 10 MB por ítem, formatos JPG, PNG y WEBP.
- Solo accesible desde esta PC (`http://127.0.0.1`), sin cifrado ni autenticación (no hace falta: no sale de la máquina).
- No hay control de concurrencia entre varias ventanas a la vez; está pensada para un solo usuario.
- Si movés o renombrás la carpeta del proyecto, los datos viajan con ella (van en `datos\`), pero el acceso directo o el `.bat` deben apuntar a la nueva ubicación.

## Estructura del proyecto

```
Inventario\
├─ iniciar_inventario.bat   ← doble clic para arrancar
├─ app.py                   ← servidor local + API + SQLite (solo biblioteca estándar)
├─ static\
│   ├─ index.html
│   ├─ estilos.css
│   └─ app.js
├─ tests\
│   └─ test_api.py
├─ README.md
└─ datos\                   ← se crea al ejecutar
```

## Uso por línea de comandos (opcional)

```
python app.py --puerto 8765 --datos "C:\ruta\a\datos" --no-abrir
```

- `--puerto N`: puerto local (por defecto 8765; `0` elige uno libre).
- `--datos RUTA`: carpeta de datos (por defecto `datos\` junto a `app.py`).
- `--no-abrir`: no abre el navegador automáticamente.
