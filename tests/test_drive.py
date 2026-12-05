"""Pruebas sin red: listado completo y protección de credenciales locales."""

import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch


spec = importlib.util.spec_from_file_location(
    "comprobar_drive", Path(__file__).resolve().parents[1] / "scripts" / "comprobar_drive.py"
)
drive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(drive)


class PruebaDrive(unittest.TestCase):
    def test_lista_todas_las_paginas_solo_de_la_carpeta(self):
        servicio = Mock()
        servicio.files.return_value.get.return_value.execute.return_value = {
            "name": "Semana", "mimeType": drive.FOLDER_MIME,
        }
        servicio.files.return_value.list.return_value.execute.side_effect = [
            {"files": [{"id": "1"}], "nextPageToken": "segunda"},
            {"files": [{"id": "2"}]},
        ]
        _, archivos = drive.consultar_carpeta(servicio, "carpeta")
        self.assertEqual([a["id"] for a in archivos], ["1", "2"])
        for llamada in servicio.files.return_value.list.call_args_list:
            self.assertEqual(llamada.kwargs["q"], "'carpeta' in parents and trashed = false")
        self.assertEqual(servicio.files.return_value.list.call_args.kwargs["pageToken"], "segunda")
        self.assertEqual(set(servicio.files.return_value._mock_children), {"get", "list"})

    def test_no_confirma_listado_incompleto_ni_archivo_como_carpeta(self):
        for carpeta, respuesta in [
            ({"mimeType": "application/pdf"}, {}),
            ({"mimeType": drive.FOLDER_MIME, "trashed": True}, {}),
            ({"mimeType": drive.FOLDER_MIME}, {"incompleteSearch": True}),
        ]:
            with self.subTest(carpeta=carpeta, respuesta=respuesta):
                servicio = Mock()
                servicio.files.return_value.get.return_value.execute.return_value = carpeta
                servicio.files.return_value.list.return_value.execute.return_value = respuesta
                with self.assertRaises(drive.ErrorPrueba):
                    drive.consultar_carpeta(servicio, "carpeta")

    def test_token_privado_y_conservado_ante_error(self):
        with tempfile.TemporaryDirectory() as temporal:
            ruta = Path(temporal) / "privado" / "token.json"
            drive.guardar_token(ruta, "original")
            self.assertEqual(ruta.stat().st_mode & 0o777, 0o600)
            with patch.object(drive.os, "replace", side_effect=OSError):
                with self.assertRaises(OSError):
                    drive.guardar_token(ruta, "nuevo")
            self.assertEqual(ruta.read_text(), "original")
            self.assertEqual(list(ruta.parent.iterdir()), [ruta])

    def test_no_reutiliza_token_de_otro_cliente_o_permisos(self):
        cliente = {"client_id": "cliente", "token_uri": "https://oauth2.googleapis.com/token"}
        datos = {**cliente, "scopes": drive.SCOPES}
        drive.validar_token(datos, cliente)
        for cambio in [
            {"client_id": "otro"},
            {"scopes": ["https://www.googleapis.com/auth/drive"]},
            {"token_uri": "https://servidor-no-autorizado.invalid"},
        ]:
            with self.subTest(cambio=cambio), self.assertRaises(drive.ErrorPrueba):
                drive.validar_token({**datos, **cambio}, cliente)


if __name__ == "__main__":
    unittest.main()
