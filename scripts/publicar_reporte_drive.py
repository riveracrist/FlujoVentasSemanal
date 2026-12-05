"""Publica un HTML validado en Drive, conservando cualquier reporte existente.

Solo crea archivos: no actualiza, borra ni cambia permisos. El token y el
registro de publicación se guardan en credentials/, fuera de Git y Docker.
"""

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from comprobar_drive import ErrorPrueba, FOLDER_MIME, autorizar, leer_configuracion
from comprobar_drive import guardar_token as guardar_privado


RAIZ = Path(__file__).resolve().parents[1]
SCOPES = ["https://www.googleapis.com/auth/drive.metadata.readonly",
          "https://www.googleapis.com/auth/drive.file"]
CAMPOS = "id,name,mimeType,parents,size,md5Checksum,trashed,webViewLink"


def validar_reporte(ruta):
    """Comprueba el reporte contra su JSON usando el generador ya validado."""
    nombre = re.fullmatch(r"reporte_ventas_(\d{4})_semana_(\d{2})\.html", ruta.name)
    if not nombre or not ruta.is_file() or not 0 < ruta.stat().st_size <= 5_000_000:
        raise ErrorPrueba("Se requiere reporte_ventas_AAAA_semana_SS.html, no vacío y de máximo 5 MB.")
    contenido = ruta.read_bytes()
    fuente = ruta.with_name(f"resultados_ventas_{nombre[1]}_semana_{nombre[2]}.json")
    resultado = json.loads(fuente.read_text(encoding="utf-8"))
    periodo = resultado["periodo"]
    if (periodo["anio"], periodo["semana"]) != (int(nombre[1]), int(nombre[2])):
        raise ErrorPrueba("El periodo del JSON no coincide con el nombre del HTML.")
    with tempfile.TemporaryDirectory(prefix="verificar-publicacion-") as temporal:
        prueba = subprocess.run([
            str(RAIZ / ".venv" / "bin" / "python"), str(RAIZ / "generar_reporte.py"),
            "--resultado", str(fuente.resolve()), "--salida", temporal,
        ], cwd=RAIZ, capture_output=True, timeout=60, check=False)
        if prueba.returncode or (Path(temporal) / ruta.name).read_bytes() != contenido:
            raise ErrorPrueba("El HTML no coincide con su JSON y el generador actual; regénéralo antes de publicar.")
    return contenido


def buscar_reportes(servicio, carpeta, nombre):
    encontrados, pagina = [], None
    while True:
        respuesta = servicio.files().list(
            q=f"'{carpeta}' in parents and name = '{nombre}' and trashed = false",
            fields="nextPageToken,incompleteSearch,files(id,name)", pageSize=100,
            pageToken=pagina, supportsAllDrives=True, includeItemsFromAllDrives=True,
        ).execute()
        if respuesta.get("incompleteSearch"):
            raise ErrorPrueba("Búsqueda incompleta; no se puede confirmar que el nombre esté libre.")
        encontrados.extend(respuesta.get("files", []))
        pagina = respuesta.get("nextPageToken")
        if not pagina:
            return encontrados


def verificar_remoto(servicio, archivo_id, carpeta, nombre, contenido):
    archivo = servicio.files().get(
        fileId=archivo_id, fields=CAMPOS, supportsAllDrives=True,
    ).execute()
    if (archivo.get("id") != archivo_id or archivo.get("name") != nombre
            or archivo.get("mimeType") != "text/html" or archivo.get("trashed")
            or carpeta not in archivo.get("parents", [])
            or str(archivo.get("size")) != str(len(contenido))
            or archivo.get("md5Checksum", "").lower() != hashlib.md5(
                contenido, usedforsecurity=False).hexdigest()):
        raise ErrorPrueba("La verificación de Drive no coincide con el HTML; no se confirma la publicación.")
    return archivo


@contextmanager
def bloquear(directorio, clave):
    directorio.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(directorio / (clave + ".lock"), os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "w") as archivo:
        try:
            fcntl.flock(archivo, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ErrorPrueba("Ya hay una publicación local en curso para este reporte.") from None
        try:
            yield directorio / (clave + ".json")
        finally:
            fcntl.flock(archivo, fcntl.LOCK_UN)


def crear_media(contenido):
    from googleapiclient.http import MediaIoBaseUpload
    return MediaIoBaseUpload(io.BytesIO(contenido), mimetype="text/html", resumable=False)


def publicar(servicio, carpeta, nombre, contenido, registros, cliente_id):
    # Validar antes de interpolar nombres/IDs en la búsqueda de Drive.
    if not re.fullmatch(r"[A-Za-z0-9_-]+", carpeta) or not re.fullmatch(
        r"reporte_ventas_\d{4}_semana_\d{2}\.html", nombre
    ):
        raise ErrorPrueba("Carpeta o nombre de reporte no válidos.")
    clave = hashlib.sha256((cliente_id + "\0" + carpeta + "\0" + nombre).encode()).hexdigest()
    with bloquear(registros, clave) as ruta_estado:
        destino = servicio.files().get(
            fileId=carpeta, fields="id,mimeType,trashed,capabilities(canAddChildren)",
            supportsAllDrives=True,
        ).execute()
        if destino.get("mimeType") != FOLDER_MIME or destino.get("trashed"):
            raise ErrorPrueba("El destino no es una carpeta activa.")
        if not destino.get("capabilities", {}).get("canAddChildren"):
            raise ErrorPrueba("La cuenta no puede añadir archivos a la carpeta destino.")
        if buscar_reportes(servicio, carpeta, nombre):
            raise ErrorPrueba("Ya existe un reporte con ese nombre. Se conserva el existente; no se subió otro.")
        esperado = {"carpeta": carpeta, "nombre": nombre,
                    "sha256": hashlib.sha256(contenido).hexdigest()}
        if ruta_estado.exists():
            estado = json.loads(ruta_estado.read_text(encoding="utf-8"))
            if any(estado.get(k) != v for k, v in esperado.items()) or not re.fullmatch(
                r"[A-Za-z0-9_-]+", estado.get("id", "")
            ):
                raise ErrorPrueba("Hay una tentativa previa con otro contenido. Revisa el registro antes de continuar.")
        else:
            generados = servicio.files().generateIds(count=1, space="drive", type="files").execute()
            estado = {**esperado, "id": generados["ids"][0], "estado": "pendiente"}
            guardar_privado(ruta_estado, json.dumps(estado, ensure_ascii=False, indent=2) + "\n")
        # Un segundo control reduce la ventana de cambios externos tras reservar el ID.
        if buscar_reportes(servicio, carpeta, nombre):
            raise ErrorPrueba("El nombre apareció durante la preparación. Se conserva el reporte existente.")
        try:
            servicio.files().create(
                body={"id": estado["id"], "name": nombre, "mimeType": "text/html", "parents": [carpeta]},
                media_body=crear_media(contenido), fields="id", supportsAllDrives=True,
            ).execute(num_retries=0)
        except Exception:
            # La respuesta puede haberse perdido tras una creación correcta.
            # Consultar el ID reservado permite verificarla sin volver a crear.
            try:
                verificar_remoto(servicio, estado["id"], carpeta, nombre, contenido)
            except Exception:
                raise ErrorPrueba(
                    "No se confirmó la subida. Conserva el registro y reejecuta la misma orden para reutilizar su ID."
                ) from None
        archivo = verificar_remoto(servicio, estado["id"], carpeta, nombre, contenido)
        coincidencias = buscar_reportes(servicio, carpeta, nombre)
        if len(coincidencias) != 1 or coincidencias[0].get("id") != estado["id"]:
            raise ErrorPrueba("El listado final no es único o está incompleto. No se confirma el resultado; no se borró ningún archivo.")
        estado.update(estado="verificada", size=len(contenido), md5Checksum=archivo["md5Checksum"])
        guardar_privado(ruta_estado, json.dumps(estado, ensure_ascii=False, indent=2) + "\n")
        return archivo


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--credenciales", required=True, type=Path)
    parser.add_argument("--carpeta", required=True)
    parser.add_argument("--reporte", required=True, type=Path)
    parser.add_argument("--verificar-local", action="store_true", help="Solo comprueba el HTML; no autoriza ni contacta Drive.")
    args = parser.parse_args(argv)
    token = RAIZ / "credentials" / "token_publicacion.json"
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.carpeta):
        parser.error("--carpeta debe ser el ID, no la URL.")
    if args.credenciales.resolve() == token.resolve():
        parser.error("El archivo de credenciales no puede ser el token de publicación.")
    try:
        contenido = validar_reporte(args.reporte)
        print("HTML verificado contra su JSON y generador actual.", flush=True)
        if args.verificar_local:
            print("Verificación local completada. No se contactó Drive ni se subió el reporte.")
            return 0
        config = leer_configuracion(args.credenciales)
        from googleapiclient.discovery import build
        credenciales = autorizar(
            config, token, SCOPES,
            "Permisos: consultar metadatos de Drive y crear/gestionar archivos usados con esta app. "
            "El comando solo crea este HTML si no existe; no reemplaza ni cambia permisos.",
        )
        with build("drive", "v3", credentials=credenciales, cache_discovery=False) as servicio:
            archivo = publicar(servicio, args.carpeta, args.reporte.name, contenido,
                               RAIZ / "credentials" / "publicaciones", config["installed"]["client_id"])
        print("Reporte subido y verificado en Drive:", args.reporte.name)
        print("Enlace:", "https://drive.google.com/file/d/" + archivo["id"] + "/view")
        return 0
    except Exception as exc:
        if isinstance(exc, ErrorPrueba):
            mensaje = str(exc)
        elif getattr(exc, "resp", None) is not None:
            mensaje = f"Drive devolvió HTTP {exc.resp.status}. Revisa permisos y acceso a la carpeta."
        else:
            mensaje = type(exc).__name__
        print("Publicación sin completar: " + mensaje, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
