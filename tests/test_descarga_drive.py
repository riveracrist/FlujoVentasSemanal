"""Descargas simuladas: integridad, cambios remotos y flujo local real aislado."""

from contextlib import redirect_stdout
import copy
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from openpyxl import Workbook

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import validar_descarga_drive as descarga
from comprobar_drive import validar_token
from test_procesamiento import COLUMNAS, fila


def xlsx(tienda):
    libro = Workbook()
    libro.active.append(COLUMNAS)
    libro.active.append(fila(tienda))
    salida = io.BytesIO()
    libro.save(salida)
    libro.close()
    return salida.getvalue()


class DescargaDrive(unittest.TestCase):
    def setUp(self):
        self.archivos = [
            {"id": t, "name": f"Ventas semana 28 tienda {t}.xlsx", "mimeType": descarga.XLSX_MIME}
            for t in ("id1", "id2", "id3")
        ]
        self.contenido = {a["id"]: xlsx(a["id"]) for a in self.archivos}
        self.metadatos = {
            a["id"]: {**a, "parents": ["carpeta"], "size": str(len(self.contenido[a["id"]])),
                       "md5Checksum": hashlib.md5(self.contenido[a["id"]], usedforsecurity=False).hexdigest(),
                       "version": "1", "capabilities": {"canDownload": True}}
            for a in self.archivos
        }
        self.servicio = Mock()
        self.servicio.files.return_value.get.side_effect = lambda **k: SimpleNamespace(
            execute=lambda: copy.deepcopy(self.metadatos[k["fileId"]])
        )
        self.servicio.files.return_value.get_media.side_effect = lambda **k: k["fileId"]

    def crear_descarga(self, archivo, archivo_id):
        def siguiente(**kwargs):
            archivo.write(self.contenido[archivo_id])
            return None, True
        return SimpleNamespace(next_chunk=siguiente)

    def test_tres_descargas_verificadas_y_flujo_real_aislado(self):
        with tempfile.TemporaryDirectory() as temporal:
            base = Path(temporal)
            original = base / "original.xlsx"
            original.write_bytes(b"conservar")
            previo = base / "reporte.html"
            previo.write_text("reporte anterior")
            lote = base / "lote"
            lote.mkdir()
            with patch.object(descarga, "consultar_carpeta", return_value=({"name": "Ventas"}, self.archivos)), \
                 patch.object(descarga, "crear_descarga", side_effect=self.crear_descarga), \
                 redirect_stdout(io.StringIO()):
                entrada = descarga.descargar_lote(self.servicio, "carpeta", 28, lote)
                descarga.validar_lote(entrada, lote, 2026, 28)
            resultado = json.loads((lote / "reportes" / "resultados_ventas_2026_semana_28.json").read_text())
            self.assertEqual(resultado["consolidado"]["resumen"]["ventas_cop"], "60")
            self.assertEqual(resultado["consolidado"]["resumen"]["transacciones"], 3)
            self.assertTrue((lote / "reportes" / "reporte_ventas_2026_semana_28.html").is_file())
            self.assertEqual(original.read_bytes(), b"conservar")
            self.assertEqual(previo.read_text(), "reporte anterior")
            manifest = json.loads((lote / "descarga.json").read_text())
            self.assertEqual(len(manifest["fuentes"]), 3)
            for fuente in manifest["fuentes"]:
                contenido = (entrada / fuente["archivo_local"]).read_bytes()
                self.assertEqual(fuente["sha256"], hashlib.sha256(contenido).hexdigest())
            self.assertFalse((lote / "descargas_parciales").exists())
            self.assertEqual(set(self.servicio.files.return_value._mock_children), {"get", "get_media"})

    def test_faltantes_duplicados_nombres_inseguros_y_tipo_incorrecto(self):
        casos = [self.archivos[:2], self.archivos + [self.archivos[0]],
                 [{**self.archivos[0], "name": "../otra.xlsx"}, *self.archivos[1:]],
                 [{**self.archivos[0], "mimeType": "application/vnd.google-apps.spreadsheet"},
                  *self.archivos[1:]]]
        for archivos in casos:
            with self.subTest(archivos=archivos), self.assertRaises(descarga.ErrorPrueba):
                descarga.seleccionar(archivos, 28)

    def test_no_descarga_otras_semanas_ni_html(self):
        otros = [{**self.archivos[0], "name": "Ventas semana 29 tienda id1.xlsx"},
                 {"id": "html", "name": "reporte.html", "mimeType": "text/html"}]
        self.assertEqual(len(descarga.seleccionar(self.archivos + otros, 28)), 3)

    def test_detiene_antes_de_descargar_si_no_hay_permiso_o_integridad(self):
        for cambio in [{"capabilities": {"canDownload": False}}, {"parents": ["otra"]},
                       {"size": "0"}, {"size": str(descarga.MAX_BYTES + 1)},
                       {"md5Checksum": ""}, {"version": ""}]:
            with self.subTest(cambio=cambio), tempfile.TemporaryDirectory() as temporal:
                original = self.metadatos["id2"]
                self.metadatos["id2"] = {**original, **cambio}
                try:
                    with patch.object(descarga, "consultar_carpeta", return_value=({}, self.archivos)), \
                         patch.object(descarga, "crear_descarga") as crear, \
                         self.assertRaises(descarga.ErrorPrueba):
                        descarga.descargar_lote(self.servicio, "carpeta", 28, Path(temporal))
                    crear.assert_not_called()
                finally:
                    self.metadatos["id2"] = original

    def test_checksum_y_tamanio_incorrectos_no_publican_archivo(self):
        for cambio in [{"md5Checksum": "0" * 32}, {"size": "1"},
                       {"size": str(len(self.contenido["id1"]) + 1)}]:
            with self.subTest(cambio=cambio), tempfile.TemporaryDirectory() as temporal:
                destino = Path(temporal) / "entrada.xlsx"
                with patch.object(descarga, "crear_descarga", side_effect=self.crear_descarga), \
                     self.assertRaises(descarga.ErrorPrueba):
                    descarga.descargar_archivo(self.servicio, {**self.metadatos["id1"], **cambio}, destino)
                self.assertEqual(list(destino.parent.iterdir()), [])

    def test_fallo_intermedio_elimina_parcial(self):
        def fallo(archivo, peticion):
            def siguiente(**kwargs):
                archivo.write(b"parcial")
                raise OSError("transferencia interrumpida")
            return SimpleNamespace(next_chunk=siguiente)
        with tempfile.TemporaryDirectory() as temporal:
            destino = Path(temporal) / "entrada.xlsx"
            with patch.object(descarga, "crear_descarga", side_effect=fallo), self.assertRaises(OSError):
                descarga.descargar_archivo(self.servicio, self.metadatos["id1"], destino)
            self.assertEqual(list(destino.parent.iterdir()), [])

    def test_cambio_durante_descarga_no_publica(self):
        with tempfile.TemporaryDirectory() as temporal:
            destino = Path(temporal) / "entrada.xlsx"
            antes = copy.deepcopy(self.metadatos["id1"])
            self.metadatos["id1"]["version"] = "2"
            with patch.object(descarga, "crear_descarga", side_effect=self.crear_descarga), \
                 self.assertRaisesRegex(descarga.ErrorPrueba, "cambió"):
                descarga.descargar_archivo(self.servicio, antes, destino)
            self.assertFalse(destino.exists())

    def test_cambia_conjunto_de_tiendas_no_publica_lote(self):
        with tempfile.TemporaryDirectory() as temporal:
            lote = Path(temporal)
            with patch.object(descarga, "consultar_carpeta", side_effect=[
                ({}, self.archivos), ({}, self.archivos + [self.archivos[0]]),
            ]), patch.object(descarga, "crear_descarga", side_effect=self.crear_descarga), \
                 redirect_stdout(io.StringIO()), self.assertRaises(descarga.ErrorPrueba):
                descarga.descargar_lote(self.servicio, "carpeta", 28, lote)
            self.assertFalse((lote / "entradas").exists())
            self.assertFalse((lote / "reportes").exists())

    def test_token_de_metadatos_no_se_reutiliza_para_descargar(self):
        cliente = {"client_id": "cliente", "token_uri": "https://oauth2.googleapis.com/token"}
        datos = {**cliente, "scopes": ["https://www.googleapis.com/auth/drive.metadata.readonly"]}
        with self.assertRaises(descarga.ErrorPrueba):
            validar_token(datos, cliente, descarga.SCOPES)
        validar_token({**datos, "scopes": descarga.SCOPES}, cliente, descarga.SCOPES)


if __name__ == "__main__":
    unittest.main()
