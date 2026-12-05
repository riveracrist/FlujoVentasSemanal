"""Orquestación del workflow con Drive y Docker simulados, sin secretos reales."""

from contextlib import ExitStack, redirect_stderr
from datetime import datetime, timezone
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
            "DRIVE_INPUT_FOLDER_ID": "principal",
            actions.SECRETOS[0]: token(actions.SCOPES_LECTURA),
            actions.SECRETOS[1]: token(actions.SCOPES_PUBLICACION)}


class ActionsDrive(unittest.TestCase):
    def test_configuracion_valida_y_no_acepta_inyeccion_o_periodos_invalidos(self):
        self.assertEqual(actions.configuracion(entorno())[0].semana, 28)
        for cambios in [{"VENTAS_ANIO": "2026; echo fallo"}, {"VENTAS_SEMANA": "$(id)"},
                        {"VENTAS_SEMANA": "99"}, {"VENTAS_ANIO": "2025", "VENTAS_SEMANA": "53"},
                        {"DRIVE_INPUT_FOLDER_ID": "https://drive.google.com/folder/id"},
                        {"DRIVE_INPUT_FOLDER_ID": ""},
                        {actions.SECRETOS[0]: ""}]:
            with self.subTest(cambios=cambios), self.assertRaises(ValueError):
                actions.configuracion({**entorno(), **cambios})

    def test_configuracion_no_depende_del_antiguo_destino(self):
        config = actions.configuracion(entorno())
        self.assertEqual(config[1], "principal")
        self.assertEqual(config, actions.configuracion({**entorno(), "DRIVE_OUTPUT_FOLDER_ID": "antiguo"}))

    def test_configuracion_usa_anio_iso_al_cruzar_diciembre(self):
        periodo = actions.configuracion({**entorno(), "VENTAS_SEMANA": "1"})[0]
        self.assertEqual((periodo.anio, periodo.inicio.isoformat(), periodo.fin.isoformat()),
                         (2026, "2025-12-29", "2026-01-04"))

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
        datos = actions.configuracion(entorno())[2]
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
        for nombre, valor in [("renovar", Mock()), ("resolver_carpeta_semanal", "carpeta-semanal"),
                              ("comprobar_destino", None),
                              ("descargar_lote", Path("/entrada-ficticia")),
                              ("procesar_docker", None), ("validar_reporte", b"HTML-verificado"),
                              ("publicar", {"id": "html-verificado"})]:
            pasos[nombre] = stack.enter_context(patch.object(actions, nombre, return_value=valor))
        if fallo:
            pasos[fallo].side_effect = actions.ErrorPrueba("fallo controlado")
        return pasos

    def test_fallo_previo_impide_publicar_y_no_escribe_exito(self):
        for fase in ("renovar", "resolver_carpeta_semanal", "comprobar_destino",
                     "descargar_lote", "procesar_docker", "validar_reporte"):
            with self.subTest(fase=fase), tempfile.TemporaryDirectory() as temporal:
                pasos = self.simular(fase)
                resumen = Path(temporal) / "resumen"
                with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(resumen)}):
                    with self.assertRaises(actions.ErrorPrueba):
                        actions.ejecutar(actions.configuracion(entorno()), Path(temporal))
                pasos["publicar"].assert_not_called()
                self.assertFalse(resumen.exists())
                if fase in ("renovar", "resolver_carpeta_semanal", "comprobar_destino"):
                    pasos["descargar_lote"].assert_not_called()
                    pasos["procesar_docker"].assert_not_called()

    def test_exito_solo_tras_publicar_y_verificar(self):
        pasos = self.simular()
        with tempfile.TemporaryDirectory() as temporal:
            resumen = Path(temporal) / "resumen"
            with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(resumen)}):
                enlace = actions.ejecutar(actions.configuracion(entorno()), Path(temporal))
            self.assertTrue(enlace.endswith("/html-verificado/view"))
            self.assertIn(enlace, resumen.read_text())
            self.assertNotIn("refresh-ficticio", resumen.read_text())
            self.assertIn("semana_28_2026", resumen.read_text())
            self.assertEqual(pasos["publicar"].call_args.args[3], b"HTML-verificado")
            self.assertEqual(pasos["comprobar_destino"].call_args.args[1], "carpeta-semanal")
            self.assertEqual(pasos["descargar_lote"].call_args.args[1:3], ("carpeta-semanal", 28))
            self.assertEqual(pasos["publicar"].call_args.args[1:3],
                             ("carpeta-semanal", "reporte_ventas_2026_semana_28.html"))
            self.assertEqual(pasos["resolver_carpeta_semanal"].call_count, 2)

    def test_carpeta_sustituida_o_inaccesible_antes_de_subir_no_publica(self):
        for segunda in ("otra-carpeta", actions.ErrorPrueba("carpeta movida o duplicada")):
            with self.subTest(segunda=segunda), tempfile.TemporaryDirectory() as temporal:
                pasos = self.simular()
                pasos["resolver_carpeta_semanal"].side_effect = ["carpeta-semanal", segunda]
                resumen = Path(temporal) / "resumen"
                with patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(resumen)}):
                    with self.assertRaises(actions.ErrorPrueba):
                        actions.ejecutar(actions.configuracion(entorno()), Path(temporal))
                pasos["validar_reporte"].assert_called_once()
                pasos["publicar"].assert_not_called()
                self.assertFalse(resumen.exists())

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


class ProgramacionSemanal(unittest.TestCase):
    def test_lunes_procesa_semana_iso_recien_cerrada_sin_inputs(self):
        periodo = actions.periodo_ejecucion({"VENTAS_EVENTO": "schedule"},
                                          datetime(2026, 7, 13, 10, tzinfo=timezone.utc))
        self.assertEqual((periodo.anio, periodo.semana, periodo.inicio.isoformat(), periodo.fin.isoformat()),
                         (2026, 28, "2026-07-06", "2026-07-12"))

    def test_cambios_de_anio_iso_con_52_y_53_semanas(self):
        for instante, esperado in [
            ("2027-01-04T10:00:00+00:00", (2026, 53)),
            ("2026-01-05T10:00:00+00:00", (2026, 1)),
            ("2024-01-01T10:00:00+00:00", (2023, 52)),
        ]:
            with self.subTest(instante=instante):
                p = actions.periodo_ejecucion({"VENTAS_EVENTO": "schedule"}, datetime.fromisoformat(instante))
                self.assertEqual((p.anio, p.semana), esperado)
                self.assertEqual(p.inicio.weekday(), 0)
                self.assertEqual(p.fin.weekday(), 6)

    def test_usa_fecha_de_colombia_y_admite_retraso_dentro_de_la_semana(self):
        for instante, esperado in [
            ("2026-07-13T00:30:00+00:00", (2026, 27)),  # En Colombia aún es domingo.
            ("2026-07-13T04:59:59+00:00", (2026, 27)),
            ("2026-07-13T05:00:00+00:00", (2026, 28)),
            ("2026-07-14T15:00:00+00:00", (2026, 28)),
        ]:
            with self.subTest(instante=instante):
                p = actions.periodo_ejecucion({"VENTAS_EVENTO": "schedule"}, datetime.fromisoformat(instante))
                self.assertEqual((p.anio, p.semana), esperado)

    def test_manual_conserva_periodo_explicito_independiente_del_reloj(self):
        for evento in ({}, {"VENTAS_EVENTO": "workflow_dispatch"}):
            p = actions.periodo_ejecucion({**entorno(), **evento}, datetime(2027, 1, 4, tzinfo=timezone.utc))
            self.assertEqual((p.anio, p.semana), (2026, 28))
        with self.assertRaises(actions.ErrorPrueba):
            actions.periodo_ejecucion({"VENTAS_EVENTO": "workflow_dispatch"})

    def test_programacion_no_usa_inputs_manuales_y_valida_credenciales(self):
        with patch.object(actions, "datetime") as reloj:
            reloj.now.return_value = datetime(2026, 7, 13, 5, tzinfo=actions.ZONA)
            config = actions.configuracion({**entorno(), "VENTAS_EVENTO": "schedule",
                                           "VENTAS_ANIO": "", "VENTAS_SEMANA": ""})
            self.assertEqual((config[0].anio, config[0].semana), (2026, 28))
            reloj.now.assert_called_once_with(actions.ZONA)
            with self.assertRaises(actions.ErrorPrueba):
                actions.configuracion({**entorno(), "VENTAS_EVENTO": "schedule", actions.SECRETOS[0]: ""})
        p = actions.periodo_ejecucion({**entorno(), "VENTAS_EVENTO": "schedule"},
                                     datetime(2027, 1, 4, 10, tzinfo=timezone.utc))
        self.assertEqual((p.anio, p.semana), (2026, 53))

    def test_rechaza_reloj_sin_zona_y_eventos_no_admitidos(self):
        with self.assertRaises(actions.ErrorPrueba):
            actions.periodo_ejecucion({"VENTAS_EVENTO": "schedule"}, datetime(2026, 7, 13, 5))
        with self.assertRaises(actions.ErrorPrueba):
            actions.configuracion({**entorno(), "VENTAS_EVENTO": "pull_request"})


class CarpetasSemanales(unittest.TestCase):
    def servicio(self, paginas, cambios=None):
        servicio = Mock()
        servicio.files.return_value.list.return_value.execute.side_effect = paginas
        servicio.files.return_value.get.return_value.execute.side_effect = [
            {"id": "principal", "mimeType": actions.FOLDER_MIME},
            {"id": "semanal", "name": "semana_28_2026", "mimeType": actions.FOLDER_MIME,
             "parents": ["principal"], **(cambios or {})},
        ]
        return servicio

    def carpeta(self, **cambios):
        return {"id": "semanal", "name": "semana_28_2026", "mimeType": actions.FOLDER_MIME, **cambios}

    def resolver(self, servicio):
        return actions.resolver_carpeta_semanal(servicio, "principal", actions.configuracion(entorno())[0])

    def test_busca_periodo_exacto_entre_todos_los_hijos_y_paginas(self):
        servicio = self.servicio([
            {"files": [self.carpeta(name="semana_29_2026"), self.carpeta(name="semana_28_2025"),
                       self.carpeta(name="Ventas semana 28 tienda id1.xlsx", mimeType="otro")],
             "nextPageToken": "segunda"},
            {"files": [self.carpeta()]},
        ])
        self.assertEqual(self.resolver(servicio), "semanal")
        for llamada in servicio.files.return_value.list.call_args_list:
            self.assertEqual(llamada.kwargs["q"], "'principal' in parents and trashed = false")
        self.assertEqual(servicio.files.return_value.list.call_args.kwargs["pageToken"], "segunda")
        self.assertEqual(set(servicio.files.return_value._mock_children), {"get", "list"})

    def test_rechaza_duplicados_incluso_en_paginas_distintas(self):
        servicio = self.servicio([
            {"files": [self.carpeta()], "nextPageToken": "segunda"},
            {"files": [self.carpeta(id="duplicada")]},
        ])
        with self.assertRaisesRegex(actions.ErrorPrueba, "varias carpetas"):
            self.resolver(servicio)

    def test_falta_carpeta_no_recurre_a_raiz_otra_semana_archivo_o_acceso_directo(self):
        for hijos in ([], [self.carpeta(name="semana_29_2026")],
                      [self.carpeta(name="semana_28_2025")],
                      [self.carpeta(mimeType="text/html")],
                      [self.carpeta(mimeType="application/vnd.google-apps.shortcut")]):
            with self.subTest(hijos=hijos):
                servicio = self.servicio([{"files": hijos}])
                with self.assertRaisesRegex(actions.ErrorPrueba, "No existe la carpeta semanal semana_28_2026"):
                    self.resolver(servicio)
                servicio.files.return_value.create.assert_not_called()

    def test_nombre_sin_cero_inicial_para_semana_de_un_digito(self):
        servicio = self.servicio([{"files": [self.carpeta(name="semana_7_2026")]}],
                                 {"name": "semana_7_2026"})
        periodo = actions.configuracion({**entorno(), "VENTAS_SEMANA": "07"})[0]
        self.assertEqual(actions.resolver_carpeta_semanal(servicio, "principal", periodo), "semanal")

    def test_rechaza_busqueda_incompleta_aunque_aparezca_una_carpeta(self):
        servicio = self.servicio([{"files": [self.carpeta()], "incompleteSearch": True}])
        with self.assertRaisesRegex(actions.ErrorPrueba, "incompleta"):
            self.resolver(servicio)

    def test_rechaza_carpeta_movida_renombrada_eliminada_o_sustituida(self):
        for cambios in ({"parents": ["otra"]}, {"name": "semana_29_2026"},
                        {"trashed": True}, {"mimeType": "text/html"}, {"id": "otra"}):
            with self.subTest(cambios=cambios):
                servicio = self.servicio([{"files": [self.carpeta()]}], cambios)
                with self.assertRaisesRegex(actions.ErrorPrueba, "carpeta semanal cambió"):
                    self.resolver(servicio)

    def test_ejecucion_con_reporte_previo_en_carpeta_semanal_no_descarga_ni_publica(self):
        lectura = self.servicio([{"files": [self.carpeta()]}])
        escritura = Mock()
        escritura.files.return_value.get.return_value.execute.return_value = {
            "id": "semanal", "mimeType": actions.FOLDER_MIME,
            "capabilities": {"canAddChildren": True},
        }
        escritura.files.return_value.list.return_value.execute.return_value = {
            "files": [{"id": "html-previo", "name": "reporte_ventas_2026_semana_28.html"}],
        }
        modulo = ModuleType("googleapiclient.discovery")
        modulo.build = Mock(side_effect=[MagicMock(__enter__=Mock(return_value=lectura)),
                                        MagicMock(__enter__=Mock(return_value=escritura))])
        with ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules, {modulo.__name__: modulo}))
            stack.enter_context(patch.object(actions, "renovar"))
            descargar = stack.enter_context(patch.object(actions, "descargar_lote"))
            docker = stack.enter_context(patch.object(actions, "procesar_docker"))
            publicar = stack.enter_context(patch.object(actions, "publicar"))
            temporal = stack.enter_context(tempfile.TemporaryDirectory())
            resumen = Path(temporal) / "resumen"
            stack.enter_context(patch.dict(os.environ, {"GITHUB_STEP_SUMMARY": str(resumen)}))
            with self.assertRaisesRegex(actions.ErrorPrueba, "Ya existe el reporte de ese periodo"):
                actions.ejecutar(actions.configuracion(entorno()), Path(temporal))
            self.assertEqual(escritura.files.return_value.list.call_args.kwargs["q"],
                             "'semanal' in parents and name = 'reporte_ventas_2026_semana_28.html' and trashed = false")
            descargar.assert_not_called()
            docker.assert_not_called()
            publicar.assert_not_called()
            escritura.files.return_value.create.assert_not_called()
            self.assertFalse(resumen.exists())


if __name__ == "__main__":
    unittest.main()
