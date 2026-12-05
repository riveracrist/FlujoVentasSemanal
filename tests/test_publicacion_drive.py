"""Publicación simulada sin red ni acceso a credenciales reales."""

from contextlib import redirect_stdout
import copy
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import publicar_reporte_drive as publicacion
from test_reporte import datos
from ventas_semanales.reporte import guardar_html


class PublicacionDrive(unittest.TestCase):
    def setUp(self):
        self.temporal = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporal.cleanup)
        self.registros = Path(self.temporal.name) / "registros"
        self.nombre = "reporte_ventas_2026_semana_28.html"
        self.contenido = b"<html>Reporte de prueba</html>"
        self.remotos = {}
        self.carpeta = {"id": "carpeta", "mimeType": publicacion.FOLDER_MIME,
                        "capabilities": {"canAddChildren": True}}
        self.servicio = Mock()
        archivos = self.servicio.files.return_value
        archivos.get.return_value.execute.side_effect = self.leer_remoto
        archivos.get.side_effect = self.solicitud_get
        archivos.list.return_value.execute.side_effect = lambda: {
            "files": [{"id": k, "name": a["name"]} for k, a in self.remotos.items()]
        }
        archivos.generateIds.return_value.execute.return_value = {"ids": ["nuevo_id"]}
        archivos.create.side_effect = self.solicitud_crear
        self.media = patch.object(publicacion, "crear_media", side_effect=lambda b: b)
        self.media.start()
        self.addCleanup(self.media.stop)

    def solicitud_get(self, **kwargs):
        return Mock(execute=lambda: self.leer_remoto(kwargs["fileId"]))

    def leer_remoto(self, archivo_id):
        if archivo_id == "carpeta":
            return copy.deepcopy(self.carpeta)
        if archivo_id not in self.remotos:
            raise FileNotFoundError("ID no publicado en la simulación")
        return copy.deepcopy(self.remotos[archivo_id])

    def solicitud_crear(self, **kwargs):
        def ejecutar(**opciones):
            contenido = kwargs["media_body"]
            cuerpo = kwargs["body"]
            self.remotos[cuerpo["id"]] = {
                **cuerpo, "size": str(len(contenido)),
                "md5Checksum": hashlib.md5(contenido, usedforsecurity=False).hexdigest(),
            }
            return {"id": cuerpo["id"]}
        return Mock(execute=ejecutar)

    def publicar(self, contenido=None):
        return publicacion.publicar(
            self.servicio, "carpeta", self.nombre,
            self.contenido if contenido is None else contenido, self.registros, "cliente-ficticio",
        )

    def test_crea_y_verifica_sin_modificar_permisos_ni_archivos_previos(self):
        resultado = self.publicar()
        self.assertEqual(resultado["id"], "nuevo_id")
        self.assertEqual(self.servicio.files.return_value.create.call_args.kwargs["body"]["parents"], ["carpeta"])
        registro = next(self.registros.glob("*.json"))
        self.assertEqual(registro.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(registro.read_text())["estado"], "verificada")
        self.assertEqual(set(self.servicio.files.return_value._mock_children), {"get", "list", "generateIds", "create"})

    def test_rechaza_reporte_existente_incluso_al_repetir(self):
        self.publicar()
        self.servicio.files.return_value.create.reset_mock()
        with self.assertRaisesRegex(publicacion.ErrorPrueba, "Ya existe"):
            self.publicar()
        self.servicio.files.return_value.create.assert_not_called()
        self.assertEqual(len(self.remotos), 1)

    def test_aparece_reporte_tras_primer_control_no_crea(self):
        self.servicio.files.return_value.list.return_value.execute.side_effect = [
            {"files": []}, {"files": [{"id": "otro", "name": self.nombre}]},
        ]
        with self.assertRaisesRegex(publicacion.ErrorPrueba, "apareció"):
            self.publicar()
        self.servicio.files.return_value.create.assert_not_called()

    def test_detecta_concurrencia_externa_sin_borrar_ninguno(self):
        self.servicio.files.return_value.list.return_value.execute.side_effect = [
            {"files": []}, {"files": []},
            {"files": [{"id": "nuevo_id"}, {"id": "otro"}]},
        ]
        with self.assertRaisesRegex(publicacion.ErrorPrueba, "no es único"):
            self.publicar()
        self.assertIn("nuevo_id", self.remotos)
        self.assertEqual(json.loads(next(self.registros.glob("*.json")).read_text())["estado"], "pendiente")

    def test_no_crea_en_carpeta_invalida_o_sin_permiso(self):
        for cambio in [{"mimeType": "text/html"}, {"trashed": True},
                       {"capabilities": {"canAddChildren": False}}]:
            with self.subTest(cambio=cambio):
                original = self.carpeta
                self.carpeta = {**original, **cambio}
                try:
                    with self.assertRaises(publicacion.ErrorPrueba):
                        self.publicar()
                    self.servicio.files.return_value.create.assert_not_called()
                finally:
                    self.carpeta = original

    def test_no_confirma_integridad_incorrecta(self):
        crear = self.solicitud_crear
        def corromper(**kwargs):
            solicitud = crear(**kwargs)
            def ejecutar(**opciones):
                resultado = solicitud.execute()
                self.remotos[resultado["id"]]["md5Checksum"] = "0" * 32
                return resultado
            return Mock(execute=ejecutar)
        self.servicio.files.return_value.create.side_effect = corromper
        with self.assertRaisesRegex(publicacion.ErrorPrueba, "no coincide"):
            self.publicar()

    def test_respuesta_perdida_tras_crear_se_verifica_por_id(self):
        crear = self.solicitud_crear
        def respuesta_perdida(**kwargs):
            solicitud = crear(**kwargs)
            def ejecutar(**opciones):
                solicitud.execute()
                raise TimeoutError("respuesta perdida")
            return Mock(execute=ejecutar)
        self.servicio.files.return_value.create.side_effect = respuesta_perdida
        self.assertEqual(self.publicar()["id"], "nuevo_id")
        self.assertEqual(len(self.remotos), 1)

    def test_reintento_conserva_id_reservado(self):
        self.servicio.files.return_value.create.side_effect = TimeoutError("sin conexión")
        with self.assertRaisesRegex(publicacion.ErrorPrueba, "No se confirmó"):
            self.publicar()
        self.servicio.files.return_value.create.side_effect = self.solicitud_crear
        self.assertEqual(self.publicar()["id"], "nuevo_id")
        self.servicio.files.return_value.generateIds.assert_called_once()

    def test_reintento_con_otro_contenido_se_detiene(self):
        self.servicio.files.return_value.create.side_effect = TimeoutError("sin conexión")
        with self.assertRaises(publicacion.ErrorPrueba):
            self.publicar()
        with self.assertRaisesRegex(publicacion.ErrorPrueba, "otro contenido"):
            self.publicar(b"otro reporte")
        self.assertEqual(self.servicio.files.return_value.create.call_count, 1)

    def test_bloquea_dos_publicaciones_locales_simultaneas(self):
        with publicacion.bloquear(self.registros, "misma-clave"):
            with self.assertRaisesRegex(publicacion.ErrorPrueba, "en curso"):
                with publicacion.bloquear(self.registros, "misma-clave"):
                    self.fail("No debe adquirir el segundo bloqueo")

    def test_listado_incompleto_no_crea(self):
        self.servicio.files.return_value.list.return_value.execute.return_value = {"incompleteSearch": True}
        self.servicio.files.return_value.list.return_value.execute.side_effect = None
        with self.assertRaisesRegex(publicacion.ErrorPrueba, "incompleta"):
            self.publicar()
        self.servicio.files.return_value.create.assert_not_called()

    def test_html_debe_coincidir_con_json_y_generador(self):
        carpeta = Path(self.temporal.name)
        fuente = carpeta / "resultados_ventas_2026_semana_28.json"
        fuente.write_text(json.dumps(datos(True)), encoding="utf-8")
        html = guardar_html(fuente, carpeta)
        self.assertEqual(publicacion.validar_reporte(html), html.read_bytes())
        html.write_text("<html>alterado</html>")
        with self.assertRaisesRegex(publicacion.ErrorPrueba, "no coincide"):
            publicacion.validar_reporte(html)


if __name__ == "__main__":
    unittest.main()
