"""Comprueba acceso a una carpeta sin descargar, modificar ni subir archivos.

Solicita drive.metadata.readonly: el permiso permite consultar metadatos de todo
Drive; las consultas de esta herramienta se limitan a la carpeta indicada y sus
hijos directos. No implica acceso al contenido ni cierra la etapa de integración.
"""

import argparse
import json
import os
from pathlib import Path
import re
import sys
import tempfile


SCOPES = ["https://www.googleapis.com/auth/drive.metadata.readonly"]
FOLDER_MIME = "application/vnd.google-apps.folder"


class ErrorPrueba(ValueError):
    """Diagnóstico propio que no contiene credenciales ni respuestas OAuth."""


def guardar_token(ruta, contenido):
    """Publica el token atómicamente y con permisos 0600 desde su creación."""
    ruta.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temporal = tempfile.mkstemp(prefix=".token-", dir=ruta.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as archivo:
            archivo.write(contenido)
        os.replace(temporal, ruta)
    finally:
        Path(temporal).unlink(missing_ok=True)


def leer_configuracion(ruta):
    config = json.loads(ruta.read_text(encoding="utf-8"))
    cliente = config.get("installed", {})
    if not isinstance(cliente, dict) or not all(
        cliente.get(campo) for campo in ("client_id", "client_secret", "auth_uri", "token_uri")
    ):
        raise ErrorPrueba("Se requiere el JSON de un cliente de escritorio.")
    # Las credenciales no deben redirigir la autorización hacia otros servidores.
    if cliente["auth_uri"] != "https://accounts.google.com/o/oauth2/auth" and cliente[
        "auth_uri"
    ] != "https://accounts.google.com/o/oauth2/v2/auth":
        raise ErrorPrueba("Servidor de autorización no reconocido.")
    if cliente["token_uri"] != "https://oauth2.googleapis.com/token":
        raise ErrorPrueba("Servidor de tokens no reconocido.")
    return config


def validar_token(datos, cliente, scopes=SCOPES):
    if datos.get("client_id") != cliente["client_id"]:
        raise ErrorPrueba("El token pertenece a otro cliente; usa otra ruta --token.")
    if set(datos.get("scopes", [])) != set(scopes):
        raise ErrorPrueba("El token tiene otros permisos; usa otra ruta --token.")
    if datos.get("token_uri") != cliente["token_uri"]:
        raise ErrorPrueba("Servidor de tokens no reconocido en el token guardado.")


def autorizar(config, ruta_token, scopes, descripcion):
    """Autoriza en el equipo del usuario y separa tokens por conjunto de permisos."""
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow

    credenciales = None
    if ruta_token.exists():
        datos = json.loads(ruta_token.read_text(encoding="utf-8"))
        validar_token(datos, config["installed"], scopes)
        ruta_token.chmod(0o600)
        credenciales = Credentials.from_authorized_user_info(datos, scopes)
    if not credenciales or not credenciales.valid:
        if credenciales and credenciales.expired and credenciales.refresh_token:
            credenciales.refresh(Request())
        else:
            print("Autoriza con tu cuenta institucional en el navegador.")
            print(descripcion)
            flujo = InstalledAppFlow.from_client_config(config, scopes)
            credenciales = flujo.run_local_server(
                host="127.0.0.1", port=0, timeout_seconds=300,
                prompt="consent select_account",
                success_message="Autorización completada. Vuelve a la terminal.",
            )
        concedidos = credenciales.granted_scopes
        if not credenciales.has_scopes(scopes) or (
            concedidos is not None and not set(scopes) <= set(concedidos)
        ):
            raise ErrorPrueba("No se concedió el permiso de consulta requerido.")
        guardar_token(ruta_token, credenciales.to_json())
    return credenciales


def consultar_carpeta(servicio, carpeta_id):
    carpeta = servicio.files().get(
        fileId=carpeta_id, fields="id,name,mimeType,trashed", supportsAllDrives=True
    ).execute()
    if carpeta.get("trashed") or carpeta.get("mimeType") != FOLDER_MIME:
        raise ErrorPrueba("El ID no corresponde a una carpeta activa.")
    archivos = []
    pagina = None
    while True:
        respuesta = servicio.files().list(
            q=f"'{carpeta_id}' in parents and trashed = false",
            fields="nextPageToken,incompleteSearch,files(id,name,mimeType)",
            pageSize=100,
            pageToken=pagina,
            supportsAllDrives=True,
            includeItemsFromAllDrives=True,
        ).execute()
        if respuesta.get("incompleteSearch"):
            raise ErrorPrueba("Drive devolvió una búsqueda incompleta; no se confirma el listado.")
        archivos.extend(respuesta.get("files", []))
        pagina = respuesta.get("nextPageToken")
        if not pagina:
            break
    return carpeta, archivos


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--credenciales", required=True, type=Path)
    parser.add_argument("--carpeta", required=True, help="ID de carpeta de Drive")
    parser.add_argument("--token", type=Path, default=(
        Path(__file__).resolve().parents[1] / "credentials" / "token_metadatos.json"
    ))
    args = parser.parse_args(argv)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", args.carpeta):
        parser.error("--carpeta debe ser el ID, no la URL completa.")
    if args.token.resolve() == args.credenciales.resolve():
        parser.error("El token y las credenciales deben usar archivos distintos.")
    try:
        config = leer_configuracion(args.credenciales)
    except (OSError, ValueError):
        print("No se pudo leer un JSON válido de cliente de escritorio.", file=sys.stderr)
        return 1
    try:
        from googleapiclient.discovery import build
        from googleapiclient.errors import HttpError
    except ImportError:
        print("Faltan dependencias. Instala requirements-drive.txt en .venv-drive.", file=sys.stderr)
        return 1

    try:
        credenciales = autorizar(
            config, args.token, SCOPES,
            "Permiso: consultar metadatos de Drive; no permite leer contenido ni escribir.",
        )
        with build("drive", "v3", credentials=credenciales, cache_discovery=False) as servicio:
            carpeta, archivos = consultar_carpeta(servicio, args.carpeta)
        print("Carpeta accesible:", json.dumps(carpeta["name"], ensure_ascii=False))
        print("Elementos directos:", len(archivos))
        for archivo in sorted(archivos, key=lambda a: (a["name"], a["id"])):
            print(json.dumps({k: archivo[k] for k in ("name", "mimeType", "id")}, ensure_ascii=False))
        print("Consulta completada. Aún no se validaron descargas, datos ni carga del HTML.")
        return 0
    except HttpError as exc:
        print(f"Drive devolvió HTTP {exc.resp.status}. No se confirma el acceso.", file=sys.stderr)
        return 1
    except Exception as exc:
        # Evitar volcar tokens o respuestas OAuth en logs o capturas.
        mensaje = str(exc) if isinstance(exc, ErrorPrueba) else type(exc).__name__
        print(f"No se completó la prueba: {mensaje}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
