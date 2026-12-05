"""Orquesta Drive → Docker → Drive sin autorización interactiva ni reemplazos."""

from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from comprobar_drive import ErrorPrueba, FOLDER_MIME
from validar_descarga_drive import descargar_lote, SCOPES as SCOPES_LECTURA
from publicar_reporte_drive import (
    buscar_reportes, publicar, validar_reporte, SCOPES as SCOPES_PUBLICACION,
)

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "src"))
from ventas_semanales.modelo import ErrorDatos, Periodo

SECRETOS = ("GOOGLE_DRIVE_TOKEN_LECTURA", "GOOGLE_DRIVE_TOKEN_PUBLICACION")


def leer_token(valor, scopes):
    try:
        datos = json.loads(valor)
    except (ValueError, TypeError):
        raise ErrorPrueba("Falta un Secret con JSON de token válido.") from None
    if not isinstance(datos, dict) or not all(
        isinstance(datos.get(k), str) and datos[k]
        for k in ("client_id", "client_secret", "refresh_token")
    ):
        raise ErrorPrueba("El token debe incluir cliente y refresh_token; no basta el JSON de escritorio.")
    if datos.get("token_uri") != "https://oauth2.googleapis.com/token":
        raise ErrorPrueba("Servidor de tokens no reconocido.")
    if not isinstance(datos.get("scopes"), list) or set(datos["scopes"]) != set(scopes):
        raise ErrorPrueba("El token no tiene el conjunto de permisos esperado.")
    # No reutilizar access tokens, expiry, quota_project ni campos externos del JSON.
    return {k: datos[k] for k in (
        "client_id", "client_secret", "refresh_token", "token_uri", "scopes",
    )}


def configuracion(entorno):
    anio, semana = entorno.get("VENTAS_ANIO", ""), entorno.get("VENTAS_SEMANA", "")
    if not re.fullmatch(r"[0-9]{4}", anio) or not re.fullmatch(r"[0-9]{1,2}", semana):
        raise ErrorPrueba("Indica un año de cuatro cifras y una semana numérica.")
    periodo = Periodo.crear(int(anio), int(semana))
    carpetas = [entorno.get(k, "") for k in ("DRIVE_INPUT_FOLDER_ID", "DRIVE_OUTPUT_FOLDER_ID")]
    if not all(re.fullmatch(r"[A-Za-z0-9_-]+", c) for c in carpetas):
        raise ErrorPrueba("Configura los IDs de las carpetas de entrada y salida, sin URL.")
    lectura = leer_token(entorno.get(SECRETOS[0]), SCOPES_LECTURA)
    escritura = leer_token(entorno.get(SECRETOS[1]), SCOPES_PUBLICACION)
    if lectura["client_id"] != escritura["client_id"]:
        raise ErrorPrueba("Los dos tokens deben pertenecer al mismo cliente OAuth.")
    return periodo, *carpetas, lectura, escritura


def renovar(datos):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    credenciales = Credentials.from_authorized_user_info(datos, scopes=datos["scopes"])
    credenciales.refresh(Request())
    concedidos = credenciales.granted_scopes
    if not credenciales.valid or (concedidos is not None and not set(datos["scopes"]) <= set(concedidos)):
        raise ErrorPrueba("No se concedieron los permisos requeridos al renovar el token.")
    return credenciales


def comprobar_destino(servicio, carpeta, nombre):
    destino = servicio.files().get(
        fileId=carpeta, fields="id,mimeType,trashed,capabilities(canAddChildren)",
        supportsAllDrives=True,
    ).execute()
    if (destino.get("mimeType") != FOLDER_MIME or destino.get("trashed")
            or not destino.get("capabilities", {}).get("canAddChildren")):
        raise ErrorPrueba("La carpeta de salida no está disponible para crear el HTML.")
    if buscar_reportes(servicio, carpeta, nombre):
        raise ErrorPrueba("Ya existe el reporte de ese periodo. Se conserva; no se sobrescribe ni se duplica.")


def ejecutar_comando(argumentos, descripcion, timeout):
    # Los tokens solo los usa el proceso Python que contacta Drive.
    entorno = {k: v for k, v in os.environ.items() if k not in SECRETOS}
    try:
        resultado = subprocess.run(
            argumentos, cwd=RAIZ, env=entorno, capture_output=True, timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired:
        raise ErrorPrueba(descripcion + ": tiempo agotado.") from None
    if resultado.returncode:
        # El procesador puede incluir datos comerciales en stdout/stderr.
        raise ErrorPrueba(descripcion + ": falló. No se publicará el reporte; las salidas con datos no se vuelcan al log.")


def procesar_docker(entrada, salida, periodo):
    salida.mkdir(mode=0o700)
    ejecutar_comando(["docker", "build", "--tag", "flujo-ventas:manual", "."], "Construcción Docker", 600)
    ejecutar_comando([
        "docker", "run", "--rm", "--read-only", "--network", "none",
        "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--user", f"{os.getuid()}:{os.getgid()}",
        "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m",
        "--mount", f"type=bind,src={entrada},dst=/datos,readonly",
        "--mount", f"type=bind,src={salida},dst=/salida",
        "flujo-ventas:manual", "--entrada", "/datos", "--salida", "/salida",
        "--anio", str(periodo.anio), "--semana", str(periodo.semana),
    ], "Procesamiento Docker", 300)


def ejecutar(config, lote):
    from googleapiclient.discovery import build

    periodo, origen, destino, token_lectura, token_publicacion = config
    nombre = f"reporte_ventas_{periodo.anio}_semana_{periodo.semana:02d}.html"
    with ExitStack() as stack:
        lectura = stack.enter_context(build("drive", "v3", credentials=renovar(token_lectura), cache_discovery=False))
        escritura = stack.enter_context(build("drive", "v3", credentials=renovar(token_publicacion), cache_discovery=False))
        comprobar_destino(escritura, destino, nombre)
        print("Autenticación no interactiva y destino verificados.", flush=True)
        entrada = descargar_lote(lectura, origen, periodo.semana, lote)
        salida = lote / "reportes"
        procesar_docker(entrada, salida, periodo)
        contenido = validar_reporte(salida / nombre)
        print("Docker completado; HTML verificado contra su JSON y generador.", flush=True)
        archivo = publicar(escritura, destino, nombre, contenido,
                           lote / "publicaciones", token_publicacion["client_id"])
    enlace = "https://drive.google.com/file/d/" + archivo["id"] + "/view"
    print("Reporte subido y verificado en Drive:", enlace, flush=True)
    # Solo escribir éxito después de verificar la publicación remota.
    resumen = os.environ.get("GITHUB_STEP_SUMMARY")
    if resumen:
        with open(resumen, "a", encoding="utf-8") as archivo:
            archivo.write(f"Reporte {periodo.anio}, semana {periodo.semana}: [abrir HTML en Drive]({enlace}).\n\n")
            archivo.write(f"SHA-256 HTML: `{hashlib.sha256(contenido).hexdigest()}`\n")
    return enlace


def main():
    try:
        config = configuracion(os.environ)
        # Todo el lote está fuera del checkout/contexto Docker y se elimina al terminar.
        mascara_anterior = os.umask(0o077)
        try:
            with tempfile.TemporaryDirectory(prefix="ventas-actions-", dir=os.environ.get("RUNNER_TEMP")) as temporal:
                ejecutar(config, Path(temporal))
        finally:
            os.umask(mascara_anterior)
        return 0
    except Exception as exc:
        if isinstance(exc, (ErrorPrueba, ErrorDatos)):
            mensaje = str(exc)
        elif getattr(exc, "resp", None) is not None:
            mensaje = f"Drive devolvió HTTP {exc.resp.status}."
        else:
            mensaje = type(exc).__name__
        print("Ejecución sin completar: " + mensaje, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
