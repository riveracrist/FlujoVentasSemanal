"""Descarga tres XLSX a un lote temporal privado y ejecuta el flujo local.

Solicita solo drive.readonly. No sube reportes ni modifica archivos de Drive.
Cada ejecución usa entradas y salidas nuevas; conserva los originales locales.
"""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from comprobar_drive import ErrorPrueba, autorizar, consultar_carpeta, leer_configuracion


SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
RAIZ = Path(__file__).resolve().parents[1]
MAX_BYTES = 100_000_000
CAMPOS = "id,name,mimeType,size,md5Checksum,version,parents,trashed,capabilities(canDownload)"


def seleccionar(archivos, semana):
    """Aplica la convención de entrada sin elegir silenciosamente duplicados."""
    seleccion = {}
    patron = re.compile(r"ventas semana (\d+) tienda (id[123])\.xlsx", re.IGNORECASE)
    for archivo in archivos:
        nombre = archivo["name"]
        if not nombre.lower().endswith(".xlsx") or nombre.startswith("~$"):
            continue
        coincidencia = patron.fullmatch(nombre)
        if not coincidencia:
            raise ErrorPrueba("Hay un Excel con nombre no reconocido; revisa el listado de la carpeta.")
        if int(coincidencia[1]) != semana:
            continue
        tienda = coincidencia[2].lower()
        if tienda in seleccion:
            raise ErrorPrueba(f"Más de un Excel para {tienda} y semana {semana}.")
        if archivo["mimeType"] != XLSX_MIME:
            raise ErrorPrueba(f"La entrada de {tienda} no es un XLSX almacenado en Drive.")
        seleccion[tienda] = archivo
    faltantes = {"id1", "id2", "id3"} - seleccion.keys()
    if faltantes:
        raise ErrorPrueba("Faltan Excel de la semana: " + ", ".join(sorted(faltantes)))
    return seleccion


def metadatos(servicio, archivo_id):
    return servicio.files().get(
        fileId=archivo_id, fields=CAMPOS, supportsAllDrives=True,
    ).execute()


def validar_metadatos(datos, listado, carpeta_id):
    if any(datos.get(campo) != listado.get(campo) for campo in ("id", "name", "mimeType")):
        raise ErrorPrueba("Una entrada cambió desde el listado; vuelve a ejecutar la prueba.")
    if datos.get("trashed") or carpeta_id not in datos.get("parents", []):
        raise ErrorPrueba("Una entrada fue eliminada o movida de la carpeta.")
    if not datos.get("capabilities", {}).get("canDownload"):
        raise ErrorPrueba("La cuenta no tiene permitido descargar una de las entradas.")
    if not datos.get("version") or not re.fullmatch(r"[a-fA-F0-9]{32}", datos.get("md5Checksum", "")):
        raise ErrorPrueba("Drive no aportó versión y checksum para verificar el XLSX.")
    try:
        tamanio = int(datos["size"])
    except (KeyError, ValueError, TypeError):
        raise ErrorPrueba("Drive no aportó un tamaño válido para el XLSX.") from None
    if not 0 < tamanio <= MAX_BYTES:
        raise ErrorPrueba("El XLSX está vacío o supera el límite de descarga de 100 MB.")


def comprobar_sin_cambios(servicio, antes):
    despues = metadatos(servicio, antes["id"])
    if any(antes.get(campo) != despues.get(campo) for campo in (
        "id", "version", "md5Checksum", "size", "name", "mimeType", "parents", "trashed",
    )):
        raise ErrorPrueba("Una entrada cambió durante la descarga; no se procesará este lote.")


def crear_descarga(archivo, peticion):
    from googleapiclient.http import MediaIoBaseDownload

    return MediaIoBaseDownload(archivo, peticion, chunksize=1024 * 1024)


def descargar_archivo(servicio, datos, destino):
    parcial = destino.with_suffix(".xlsx.part")
    try:
        fd = os.open(parcial, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as archivo:
            peticion = servicio.files().get_media(fileId=datos["id"], supportsAllDrives=True)
            descarga = crear_descarga(archivo, peticion)
            terminado = False
            while not terminado:
                _, terminado = descarga.next_chunk(num_retries=2)
                if archivo.tell() > min(MAX_BYTES, int(datos["size"])):
                    raise ErrorPrueba("La descarga supera el tamaño esperado; no se procesará el lote.")
        if parcial.stat().st_size != int(datos["size"]):
            raise ErrorPrueba("La descarga no coincide con el tamaño registrado por Drive.")
        contenido = parcial.read_bytes()
        if hashlib.md5(contenido, usedforsecurity=False).hexdigest() != datos["md5Checksum"].lower():
            raise ErrorPrueba("El checksum de la descarga no coincide con Drive.")
        comprobar_sin_cambios(servicio, datos)
        os.replace(parcial, destino)
        return hashlib.sha256(contenido).hexdigest()
    finally:
        parcial.unlink(missing_ok=True)


def descargar_lote(servicio, carpeta_id, semana, lote):
    carpeta, archivos = consultar_carpeta(servicio, carpeta_id)
    seleccion = seleccionar(archivos, semana)
    # Obtener y validar los tres metadatos antes de transferir contenido.
    fuentes = {}
    for tienda, listado in sorted(seleccion.items()):
        fuentes[tienda] = metadatos(servicio, listado["id"])
        validar_metadatos(fuentes[tienda], listado, carpeta_id)
    pendientes = lote / "descargas_parciales"
    pendientes.mkdir(mode=0o700)
    manifest = []
    for tienda, datos in sorted(fuentes.items()):
        nombre = f"Ventas semana {semana} tienda {tienda}.xlsx"
        digest = descargar_archivo(servicio, datos, pendientes / nombre)
        manifest.append({"tienda": tienda, "archivo_local": nombre, "sha256": digest,
                         "drive": datos})
        print(f"Descargado y verificado: {nombre}", flush=True)
    for datos in fuentes.values():
        comprobar_sin_cambios(servicio, datos)
    _, listado_final = consultar_carpeta(servicio, carpeta_id)
    if seleccionar(listado_final, semana) != seleccion:
        raise ErrorPrueba("Cambió el conjunto de entradas durante la descarga; repite la prueba.")
    entrada = lote / "entradas"
    pendientes.rename(entrada)
    evidencia = {"carpeta": carpeta, "semana": semana, "fuentes": manifest}
    (lote / "descarga.json").write_text(
        json.dumps(evidencia, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    return entrada


def validar_lote(entrada, lote, anio, semana):
    """Reutiliza los comandos de negocio, con su entorno Python ya validado."""
    salida = lote / "reportes"
    resultado = subprocess.run([
        str(RAIZ / ".venv" / "bin" / "python"), str(RAIZ / "ejecutar_flujo.py"),
        "--entrada", str(entrada), "--anio", str(anio), "--semana", str(semana),
        "--salida", str(salida),
    ], cwd=RAIZ, timeout=120, check=False)
    if resultado.returncode:
        raise ErrorPrueba("El flujo local rechazó los datos o falló al generar el reporte; revisa el diagnóstico anterior.")
    print("Descarga y validación local completadas.", flush=True)
    print("JSON:", salida / f"resultados_ventas_{anio}_semana_{semana:02d}.json")
    print("HTML:", salida / f"reporte_ventas_{anio}_semana_{semana:02d}.html")
    print("El reporte todavía no se ha subido a Drive.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--credenciales", required=True, type=Path)
    parser.add_argument("--carpeta", required=True, help="ID de carpeta de Drive")
    parser.add_argument("--anio", required=True, type=int, help="Año ISO de la semana.")
    parser.add_argument("--semana", required=True, type=int, help="Semana ISO de lunes a domingo.")
    parser.add_argument("--token", type=Path, default=RAIZ / "credentials" / "token_lectura.json")
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.carpeta):
        parser.error("--carpeta debe ser el ID, no la URL completa.")
    if args.token.resolve() == args.credenciales.resolve():
        parser.error("El token y las credenciales deben usar archivos distintos.")
    # Validación de periodo compartida: no duplicar la regla de semanas.
    sys.path.insert(0, str(RAIZ / "src"))
    from ventas_semanales.modelo import ErrorDatos, Periodo
    try:
        Periodo.crear(args.anio, args.semana)
        config = leer_configuracion(args.credenciales)
        if not (RAIZ / ".venv" / "bin" / "python").is_file():
            raise ErrorPrueba("No se encontró .venv/bin/python para validar los Excel.")
    except (OSError, ValueError, ErrorDatos):
        print("Revisa el periodo, el JSON de escritorio y el entorno .venv del procesador.", file=sys.stderr)
        return 1
    try:
        from googleapiclient.discovery import build
        from googleapiclient.errors import HttpError
    except ImportError:
        print("Faltan dependencias. Instala requirements-drive.txt en .venv-drive.", file=sys.stderr)
        return 1
    lote = None
    try:
        credenciales = autorizar(
            config, args.token, SCOPES,
            "Permiso: leer y descargar archivos de Drive. No permite modificar ni subir archivos.",
        )
        lote = Path(tempfile.mkdtemp(prefix=f"ventas-drive-{args.anio}-{args.semana:02d}-"))
        print("Carpeta temporal de esta prueba:", lote, flush=True)
        with build("drive", "v3", credentials=credenciales, cache_discovery=False) as servicio:
            entrada = descargar_lote(servicio, args.carpeta, args.semana, lote)
        validar_lote(entrada, lote, args.anio, args.semana)
        return 0
    except HttpError as exc:
        print(f"Drive devolvió HTTP {exc.resp.status}. Descarga/validación sin completar.", file=sys.stderr)
    except Exception as exc:
        mensaje = str(exc) if isinstance(exc, ErrorPrueba) else type(exc).__name__
        print(f"No se completó la prueba: {mensaje}", file=sys.stderr)
    if lote is not None:
        print("Lote temporal conservado para diagnóstico:", lote, file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
