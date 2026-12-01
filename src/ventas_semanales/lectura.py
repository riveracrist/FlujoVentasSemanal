"""Lector XLSX con openpyxl en modo de solo lectura.

No evalúa fórmulas ni modifica libros. Los resultados de fórmulas deben estar
guardados por Excel/Sheets; después se validan contra las reglas del contrato.
"""

import hashlib
from io import BytesIO
import re
import unicodedata
import xml.etree.ElementTree as ET
from decimal import Decimal
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from openpyxl import load_workbook
from openpyxl.utils.cell import get_column_letter
from openpyxl.utils.datetime import CALENDAR_MAC_1904
from openpyxl.utils.exceptions import InvalidFileException

from .modelo import COLUMNAS, TIENDAS, ErrorDatos, Venta, fecha, numero, producto_exacto

def normalizar(valor):
    return " ".join(unicodedata.normalize("NFKC", str(valor)).strip().split())


def vacio(valor):
    return valor is None or isinstance(valor, str) and valor.strip().casefold() in {"", "null", "none", "n/a", "nan"}


def leer_libro(ruta):
    """Lee valores y fórmulas por separado, sin ejecutar ni guardar el libro.

    La copia data_only=True aporta los resultados guardados; la otra permite
    detectar fórmulas sin caché. Cada lectura tiene un flujo independiente.
    """
    libros = []
    try:
        contenido = ruta.read() if hasattr(ruta, "read") else Path(ruta).read_bytes()
        with ZipFile(BytesIO(contenido)) as archivo:
            if sum(i.file_size for i in archivo.infolist()) > 100_000_000:
                raise ErrorDatos("Libro demasiado grande: máximo 100 MB descomprimidos.")
        for data_only in (False, True):
            libros.append(load_workbook(BytesIO(contenido), read_only=True,
                                        data_only=data_only, keep_links=False))
        original, guardado = libros
        if len(original.sheetnames) != 1 or len(original.worksheets) != 1:
            raise ErrorDatos("Se requiere exactamente una hoja por archivo.")
        hojas = original.worksheets[0], guardado.worksheets[0]
        # No confiar en dimensiones incorrectas o infladas del archivo fuente.
        for hoja in hojas:
            hoja.reset_dimensions()
        filas, formulas = [], 0
        for numero_fila, (celdas, resultados) in enumerate(
                zip(hojas[0].iter_rows(), hojas[1].iter_rows(), strict=True), 1):
            valores = {}
            for columna, (celda, resultado) in enumerate(zip(celdas, resultados, strict=True), 1):
                coordenada = f"{get_column_letter(columna)}{numero_fila}"
                if celda.data_type == "e" or resultado.data_type == "e":
                    raise ErrorDatos(f"celda {coordenada}: Celda con error de Excel.")
                es_formula = celda.data_type == "f"
                valor = resultado.value
                if es_formula:
                    formulas += 1
                    if valor is None:
                        raise ErrorDatos(f"celda {coordenada}: Fórmula sin resultado guardado; "
                                         "recalcular y guardar el libro de origen.")
                if isinstance(valor, (int, float)) and not isinstance(valor, bool):
                    valor = Decimal(str(valor))
                valores[get_column_letter(columna)] = valor
            filas.append((numero_fila, valores))
        return filas, original.epoch == CALENDAR_MAC_1904, formulas
    except ErrorDatos:
        raise
    except (BadZipFile, ET.ParseError, InvalidFileException, KeyError, IndexError,
            StopIteration, TypeError, ValueError, OverflowError, OSError) as exc:
        raise ErrorDatos(f"No se puede leer el XLSX ({type(exc).__name__}).") from None
    finally:
        for libro in libros:
            libro.close()


def descubrir(directorio, semana):
    if not directorio.is_dir():
        raise ErrorDatos(f"No existe el directorio de entrada: {directorio}")
    archivos = {}
    omitidos = []
    patron = re.compile(r"ventas semana (\d+) tienda (id[123])\.xlsx", re.IGNORECASE)
    for ruta in sorted(directorio.iterdir()):
        if not ruta.is_file() or ruta.suffix.lower() != ".xlsx" or ruta.name.startswith("~$"):
            continue
        match = patron.fullmatch(ruta.name)
        if match is None:
            raise ErrorDatos(f"Nombre de Excel no reconocido: {ruta.name}")
        if int(match[1]) != semana:
            omitidos.append(ruta.name)
            continue
        tienda = match[2].lower()
        if tienda in archivos:
            raise ErrorDatos(f"Más de un archivo para {tienda} y semana {semana}.")
        archivos[tienda] = ruta
    faltantes = set(TIENDAS) - archivos.keys()
    if faltantes:
        raise ErrorDatos("Faltan archivos de tiendas: " + ", ".join(sorted(faltantes)))
    return archivos, omitidos


def leer_ventas(directorio: Path, periodo):
    archivos, omitidos = descubrir(directorio, periodo.semana)
    ventas, fuentes = [], []
    duplicados, tickets, vendedores, productos = set(), {}, {}, {}
    for tienda, ruta in sorted(archivos.items()):
        digest = hashlib.sha256(ruta.read_bytes()).hexdigest()
        try:
            filas, epoca, formulas = leer_libro(ruta)
            if not filas:
                raise ErrorDatos("Archivo sin encabezado.")
            _, cabecera = filas[0]
            mapa = {}
            esperadas = {normalizar(c).casefold(): c for c in COLUMNAS}
            for columna, valor in cabecera.items():
                if vacio(valor):
                    continue
                nombre = normalizar(valor).casefold()
                if nombre in mapa:
                    raise ErrorDatos("Encabezado duplicado: " + nombre)
                mapa[nombre] = columna
            if not esperadas.keys() <= mapa.keys():
                raise ErrorDatos("Faltan columnas: " + ", ".join(sorted(esperadas.keys() - mapa.keys())))
            contadores = {"filas_leidas": 0, "filas_vacias": 0, "fuera_periodo": 0, "filas_incluidas": 0}
            for fila, celdas in filas[1:]:
                if all(v is None or isinstance(v, str) and not v.strip() for v in celdas.values()):
                    contadores["filas_vacias"] += 1
                    continue
                contadores["filas_leidas"] += 1
                try:
                    valores = [celdas.get(mapa[normalizar(c).casefold()]) for c in COLUMNAS]
                    for nombre, valor in zip(COLUMNAS, valores):
                        if vacio(valor):
                            raise ErrorDatos(f"Campo obligatorio vacío: {nombre}.")
                    textos = [normalizar(v) for v in valores[:4]]
                    if any(isinstance(v, bool) for v in valores[:4]):
                        raise ErrorDatos("Identificador booleano no admitido.")
                    cuando = fecha(valores[4], epoca)
                    q, u, total = [numero(v) for v in valores[7:]]
                    if producto_exacto(q, u) != total:
                        raise ErrorDatos("Cantidad × Precio Unitario no coincide con Precio Total.")
                    venta = Venta(*textos, cuando, normalizar(valores[5]), normalizar(valores[6]), q, u, total)
                    if venta.tienda != tienda:
                        raise ErrorDatos("Tienda ID no coincide con el archivo.")
                    if venta in duplicados:
                        raise ErrorDatos("Fila duplicada.")
                    duplicados.add(venta)
                    detalle = (venta.fecha.date(), venta.cliente, venta.vendedor)
                    if venta.transaccion in tickets and tickets[venta.transaccion] != detalle:
                        raise ErrorDatos("Un ticket presenta fecha, cliente o vendedor inconsistentes.")
                    tickets[venta.transaccion] = detalle
                    if venta.vendedor in vendedores and vendedores[venta.vendedor] != tienda:
                        raise ErrorDatos("Vendedor ID aparece en tiendas diferentes.")
                    vendedores[venta.vendedor] = tienda
                    if venta.producto_id in productos and productos[venta.producto_id] != venta.producto:
                        raise ErrorDatos("Producto ID tiene nombres diferentes; validar el catálogo con el usuario.")
                    productos[venta.producto_id] = venta.producto
                    if periodo.inicio <= venta.fecha.date() <= periodo.fin:
                        ventas.append(venta)
                        contadores["filas_incluidas"] += 1
                    else:
                        contadores["fuera_periodo"] += 1
                except ErrorDatos as exc:
                    raise ErrorDatos(f"fila {fila}: {exc}") from None
            fuentes.append({"archivo": ruta.name, "tienda_id": tienda, "sha256": digest,
                            "formulas_con_resultado_guardado": formulas, **contadores})
        except ErrorDatos as exc:
            raise ErrorDatos(f"{ruta.name}: {exc}") from None
        if hashlib.sha256(ruta.read_bytes()).hexdigest() != digest:
            raise ErrorDatos(f"{ruta.name}: el archivo cambió durante la lectura.")
    return ventas, {"fuentes": fuentes, "archivos_otras_semanas": omitidos}
