"""Orquestación del workflow con Drive y Docker simulados, sin secretos reales."""

from contextlib import ExitStack, redirect_stderr
import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import ModuleType
import unittest
from unittest.mock import MagicMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import ejecutar_actions_drive as actions


def entorno():
    def token(scopes):
        return json.dumps({"client_id": "cliente-ficticio", "client_secret": "secreto-ficticio",
                           "refresh_token": "refresh-ficticio", "scopes": scopes,
                           "token_uri": "https://oauth2.googleapis.com/token"})
    return {"VENTAS_ANIO": "2026", "VENTAS_SEMANA": "28",
            "DRIVE_INPUT_FOLDER_ID": "entrada", "DRIVE_OUTPUT_FOLDER_ID": "salida",
            actions.SECRETOS[0]: token(actions.SCOPES_LECTURA),
            actions.SECRETOS[1]: token(actions.SCOPES_PUBLICACION)}


class ActionsDrive(unittest.TestCase):
    def test_configuracion_valida_y_no_acepta_inyeccion_o_periodos_invalidos(self):
        self.assertEqual(actions.configuracion(entorno())[0].semana, 28)
        for cambios in [{"VENTAS_ANIO": "2026; echo fallo"}, {"VENTAS_SEMANA": "$(id)"},
                        {"VENTAS_SEMANA": "99"}, {"VENTAS_SEMANA": "1"},
                        {"DRIVE_OUTPUT_FOLDER_ID": "https://drive.google.com/folder/id"},
                        {actions.SECRETOS[0]: ""}]:
            with self.subTest(cambios=cambios), self.assertRaises(ValueError):
                actions.configuracion({**entorno(), **cambios})

    def test_rechaza_tokens_sin_refresh_servidor_ajeno_y_permisos_excesivos(self):
        original = json.loads(entorno()[actions.SECRETOS[0]])
        for cambios in [{"refresh_token": ""}, {"token_uri": "https://otro.invalid/token"},
                        {"scopes": ["https://www.googleapis.com/auth/drive"]}]:
            with self.subTest(cambios=cambios), self.assertRaises(actions.ErrorPrueba):
                actions.leer_token(json.dumps({**original, **cambios}), actions.SCOPES_LECTURA)
        otro = json.loads(entorno()[actions.SECRETOS[1]])
        otro["client_id"] = "otro-cliente"
        with self.assertRaises(actions.ErrorPrueba):
            actions.configuracion({**entorno(), actions.SECRETOS[1]: json.dumps(otro)})

    def test_docker_no_recibe_tokens_y_no_expone_datos_al_fallar(self):
        with patch.dict(os.environ, entorno()), patch.object(actions.subprocess, "run") as run:
            run.return_value = Mock(returncode=1, stdout=b"VENTAS PRIVADAS", stderr=b"refresh-ficticio")
            with self.assertRaises(actions.ErrorPrueba) as error:
                actions.ejecutar_comando(["docker", "build", "."], "Construcción", 10)
            for nombre in actions.SECRETOS:
                self.assertNotIn(nombre, run.call_args.kwargs["env"])
            self.assertNotIn("PRIVADAS", str(error.exception))
            self.assertNotIn("refresh-ficticio", str(error.exception))

    def test_renovacion_sin_navegador_verifica_permisos_concedidos(self):
        transporte = ModuleType("google.auth.transport.requests")
        transporte.Request = Mock()
        oauth = ModuleType("google.oauth2.credentials")
        oauth.Credentials = Mock()
        credencial = oauth.Credentials.from_authorized_user_info.return_value
        credencial.valid = True
        credencial.granted_scopes = actions.SCOPES_LECTURA
        datos = actions.configuracion(entorno())[3]
        with patch.dict(sys.modules, {transporte.__name__: transporte, oauth.__name__: oauth}):
            self.assertIs(actions.renovar(datos), credencial)
            credencial.refresh.assert_called_once_with(transporte.Request.return_value)
            credencial.granted_scopes = ["otro-permiso"]
            with self.assertRaises(actions.ErrorPrueba):
                actions.renovar(datos)
            credencial.granted_scopes = None
            credencial.valid = False
            with self.assertRaises(actions.ErrorPrueba):
                actions.renovar(datos)

    def test_montajes_con_entrada_solo_lectura_y_sin_red(self):
        with tempfile.TemporaryDirectory() as temporal, patch.object(actions, "ejecutar_comando") as run:
            raiz = Path(temporal)
            actions.procesar_docker(raiz / "entradas", raiz / "reportes", actions.configuracion(entorno())[0])
            comando = run.call_args_list[1].args[0]
            self.assertIn(f"type=bind,src={raiz / 'entradas'},dst=/datos,readonly", comando)
            self.assertIn("--read-only", comando)
            self.assertEqual(comando[comando.index("--network") + 1], "none")

    def test_destino_ocupado_se_detiene_antes_de_descargar(self):
        servicio = Mock()
        servicio.files.return_value.get.return_value.execute.return_value = {
            "mimeType": actions.FOLDER_MIME, "capabilities": {"canAddChildren": True}}
        with patch.object(actions, "buscar_reportes", return_value=[{"id": "previo"}]):
            with self.assertRaisesRegex(actions.ErrorPrueba, "Ya existe"):
                actions.comprobar_destino(servicio, "salida", "reporte_ventas_2026_semana_28.html")
        servicio.files.return_value.create.assert_not_called()

    def simular(self, fallo=None):
        stack = ExitStack()
        self.addCleanup(stack.close)
        modulo = ModuleType("googleapiclient.discovery")
        modulo.build = MagicMock()
        stack.enter_context(patch.dict(sys.modules, {"googleapiclient.discovery": modulo}))
        pasos = {}
        for nombre, valor in [("renovar", Mock()), ("comprobar_destino", None),
                              ("descargar_lote", Path("/entrada-ficticia")),
                              ("procesar_docker", None), ("validar_reporte", b"HTML-verificado"),
                              ("publicar", {"id": "html-verificado"})]:
            pasos[nombre] = stack.enter_context(patch.object(actions, nombre, return_value=valor))
        if fallo:
            pasos[fallo].side_effect = actions.ErrorPrueba("fallo controlado")
        return pasos

    def test_fallo_previo_impide_publicar_y_no_escribe_exito(self):
        for fase in ("renovar", "comprobar_destino", "descargar_lote", "procesar_docker", "validar_reporte"):
            with self.subTest(fase=fase), tempfile.TemporaryDirectory() as temporal:
                pasos = self.simular(fase)
                resumen = Path(temporal) / "resumen"
                with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(resumen)}):
                    with self.assertRaises(actions.ErrorPrueba):
                        actions.ejecutar(actions.configuracion(entorno()), Path(temporal))
                pasos["publicar"].assert_not_called()
                self.assertFalse(resumen.exists())

    def test_exito_solo_tras_publicar_y_verificar(self):
        pasos = self.simular()
        with tempfile.TemporaryDirectory() as temporal:
            resumen = Path(temporal) / "resumen"
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(resumen)}):
                enlace = actions.ejecutar(actions.configuracion(entorno()), Path(temporal))
            self.assertTrue(enlace.endswith("/html-verificado/view"))
            self.assertIn(enlace, resumen.read_text())
            self.assertNotIn("refresh-ficticio", resumen.read_text())
            self.assertEqual(pasos["publicar"].call_args.args[3], b"HTML-verificado")

    def test_subida_no_confirmada_no_escribe_resumen_de_exito(self):
        self.simular("publicar")
        with tempfile.TemporaryDirectory() as temporal:
            resumen = Path(temporal) / "resumen"
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(resumen)}):
                with self.assertRaises(actions.ErrorPrueba):
                    actions.ejecutar(actions.configuracion(entorno()), Path(temporal))
            self.assertFalse(resumen.exists())

    def test_main_limpia_lote_y_no_muestra_excepciones_con_secretos(self):
        lote = []
        def fallar(config, ruta):
            lote.append(ruta)
            (ruta / "privado").write_text("datos ficticios")
            raise RuntimeError("refresh-ficticio")
        with patch.dict(os.environ, entorno()), patch.object(actions, "ejecutar", side_effect=fallar):
            salida = io.StringIO()
            with redirect_stderr(salida):
                self.assertEqual(actions.main(), 1)
            self.assertNotIn("refresh-ficticio", salida.getvalue())
        self.assertFalse(lote[0].exists())


if __name__ == "__main__":
    unittest.main()
