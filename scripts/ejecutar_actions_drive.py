"""Orquesta Drive → Docker → Drive dentro de semana_N_AAAA.

DRIVE_INPUT_FOLDER_ID identifica la carpeta principal, cuyos hijos directos son
las carpetas semanales (N y AAAA son la semana y el año ISO). La carpeta del periodo debe existir: no se crea ni se
elige por fecha de modificación. Sus tres XLSX y el HTML comparten ubicación.
"""

from contextlib import ExitStack
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from comprobar_drive import ErrorPrueba, FOLDER_MIME, consultar_carpeta
from validar_descarga_drive import descargar_lote, SCOPES as SCOPES_LECTURA
from publicar_reporte_drive import (
    buscar_reportes, publicar, validar_reporte, SCOPES as SCOPES_PUBLICACION,
)

RAIZ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAIZ / "src"))
from ventas_semanales.modelo import ErrorDatos, Periodo, ZONA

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


def periodo_ejecucion(entorno, ahora=None):
    """Schedule procesa la última semana ISO completa en Colombia.

    Las recuperaciones se lanzan manualmente con año/semana explícitos. No se
    usa el número de semana menos uno: el año ISO también cambia en enero.
    """
    evento = entorno.get("VENTAS_EVENTO", "workflow_dispatch")
    if evento == "schedule":
        ahora = ahora if ahora is not None else datetime.now(ZONA)
        if ahora.utcoffset() is None:
            raise ErrorPrueba("El reloj de la programación debe incluir zona horaria.")
        hoy = ahora.astimezone(ZONA).date()
        domingo_cerrado = hoy - timedelta(days=hoy.weekday() + 1)
        anio, semana, _ = domingo_cerrado.isocalendar()
        return Periodo.crear(anio, semana)
    if evento != "workflow_dispatch":
        raise ErrorPrueba("Solo se admiten ejecuciones manuales o programadas.")
    anio, semana = entorno.get("VENTAS_ANIO", ""), entorno.get("VENTAS_SEMANA", "")
    if not re.fullmatch(r"[0-9]{4}", anio) or not re.fullmatch(r"[0-9]{1,2}", semana):
        raise ErrorPrueba("Indica un año de cuatro cifras y una semana numérica.")
    return Periodo.crear(int(anio), int(semana))


def configuracion(entorno):
    periodo = periodo_ejecucion(entorno)
    principal = entorno.get("DRIVE_INPUT_FOLDER_ID", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", principal):
        raise ErrorPrueba("Configura DRIVE_INPUT_FOLDER_ID con el ID de la carpeta principal, sin URL.")
    lectura = leer_token(entorno.get(SECRETOS[0]), SCOPES_LECTURA)
    escritura = leer_token(entorno.get(SECRETOS[1]), SCOPES_PUBLICACION)
    if lectura["client_id"] != escritura["client_id"]:
        raise ErrorPrueba("Los dos tokens deben pertenecer al mismo cliente OAuth.")
    return periodo, principal, lectura, escritura


def resolver_carpeta_semanal(servicio, principal, periodo):
    """Exige una única carpeta real del periodo, directamente bajo la principal.

    consultar_carpeta valida la raíz y recorre todas las páginas; una búsqueda
    incompleta no permite confirmar unicidad. No se siguen accesos directos.
    """
    nombre = f"semana_{periodo.semana}_{periodo.anio}"
    _, hijos = consultar_carpeta(servicio, principal)
    carpetas = [hijo for hijo in hijos
                if hijo.get("name") == nombre and hijo.get("mimeType") == FOLDER_MIME]
    if not carpetas:
        raise ErrorPrueba(f"No existe la carpeta semanal {nombre} en la carpeta principal o no es accesible.")
    if len(carpetas) != 1:
        raise ErrorPrueba(f"Hay varias carpetas llamadas {nombre}; no se elegirá una automáticamente.")
    carpeta_id = carpetas[0].get("id", "")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", carpeta_id):
        raise ErrorPrueba("Drive no aportó un ID válido para la carpeta semanal.")
    carpeta = servicio.files().get(
        fileId=carpeta_id, fields="id,name,mimeType,parents,trashed",
        supportsAllDrives=True,
    ).execute()
    if (carpeta.get("id") != carpeta_id or carpeta.get("name") != nombre
            or carpeta.get("mimeType") != FOLDER_MIME or carpeta.get("trashed")
            or principal not in carpeta.get("parents", [])):
        raise ErrorPrueba("La carpeta semanal cambió o dejó de estar en la carpeta principal.")
    return carpeta_id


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

    periodo, principal, token_lectura, token_publicacion = config
    nombre = f"reporte_ventas_{periodo.anio}_semana_{periodo.semana:02d}.html"
    with ExitStack() as stack:
        lectura = stack.enter_context(build("drive", "v3", credentials=renovar(token_lectura), cache_discovery=False))
        escritura = stack.enter_context(build("drive", "v3", credentials=renovar(token_publicacion), cache_discovery=False))
        semanal = resolver_carpeta_semanal(lectura, principal, periodo)
        comprobar_destino(escritura, semanal, nombre)
        print(f"Carpeta semana_{periodo.semana}_{periodo.anio} verificada como entrada y salida.", flush=True)
        entrada = descargar_lote(lectura, semanal, periodo.semana, lote)
        salida = lote / "reportes"
        procesar_docker(entrada, salida, periodo)
        contenido = validar_reporte(salida / nombre)
        print("Docker completado; HTML verificado contra su JSON y generador.", flush=True)
        # No publicar en otra carpeta si la original fue movida o sustituida.
        if resolver_carpeta_semanal(lectura, principal, periodo) != semanal:
            raise ErrorPrueba("Cambió la carpeta semanal durante la ejecución; no se publicará el reporte.")
        archivo = publicar(escritura, semanal, nombre, contenido,
                           lote / "publicaciones", token_publicacion["client_id"])
    enlace = "https://drive.google.com/file/d/" + archivo["id"] + "/view"
    print("Reporte subido y verificado en Drive:", enlace, flush=True)
    # Solo escribir éxito después de verificar la publicación remota.
    resumen = os.environ.get("GITHUB_STEP_SUMMARY")
    if resumen:
        with open(resumen, "a", encoding="utf-8") as archivo:
            archivo.write(f"Reporte ISO {periodo.anio}-W{periodo.semana:02d} ({periodo.inicio} a {periodo.fin}): [abrir HTML en Drive]({enlace}).\n\n")
            archivo.write(f"Carpeta de entradas y reporte: `semana_{periodo.semana}_{periodo.anio}`.\n\n")
            archivo.write(f"SHA-256 HTML: `{hashlib.sha256(contenido).hexdigest()}`\n")
    return enlace


def main():
    try:
        config = configuracion(os.environ)
        periodo = config[0]
        modo = "programada" if os.environ.get("VENTAS_EVENTO") == "schedule" else "manual"
        print(f"Ejecución {modo}: ISO {periodo.anio}-W{periodo.semana:02d}, "
              f"{periodo.inicio} a {periodo.fin} · America/Bogota.", flush=True)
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
