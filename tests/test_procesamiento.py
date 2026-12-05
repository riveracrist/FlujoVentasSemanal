"""Pruebas con datos mínimos en memoria, sin ventas reales ni Excel de ejemplo."""

import io
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from openpyxl import Workbook
from openpyxl.utils.datetime import CALENDAR_MAC_1904

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ventas_semanales.cli import main
from ventas_semanales.lectura import descubrir, leer_libro, leer_ventas
from ventas_semanales.metricas import calcular
from ventas_semanales.modelo import COLUMNAS, ErrorDatos, Periodo, Venta, fecha, numero
from ventas_semanales.proceso import guardar, procesar


PERIODO = Periodo.crear(2026, 28)


def fila(tienda, ticket="T1", producto="P1", cantidad="2", precio="10", total="20", cuando="2026-07-06"):
    return [ticket, tienda, "C1", "V" + tienda, cuando, producto, producto,
            Decimal(cantidad), Decimal(precio), Decimal(total)]


def libro(filas):
    return [(1, dict(zip("ABCDEFGHIJ", COLUMNAS))),
            *[(i, dict(zip("ABCDEFGHIJ", valores))) for i, valores in enumerate(filas, 2)]], False, 0


class Validaciones(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.rutas = {}
        self.filas = {}
        for tienda in ("id1", "id2", "id3"):
            # Marcadores binarios para comprobar la huella; nunca son libros XLSX.
            ruta = Path(self.temp.name) / (tienda + ".bin")
            ruta.write_bytes(tienda.encode())
            self.rutas[tienda] = ruta
            self.filas[tienda] = [fila(tienda)]

    def ejecutar(self):
        with patch("ventas_semanales.lectura.descubrir", return_value=(self.rutas, [])), \
             patch("ventas_semanales.lectura.leer_libro", side_effect=lambda ruta: libro(self.filas[ruta.stem])):
            return leer_ventas(Path(self.temp.name), PERIODO)

    def test_ticket_multilinea_y_consolidado(self):
        self.filas["id1"].append(fila("id1", producto="P2", cantidad="1", precio="5", total="5"))
        ventas, _ = self.ejecutar()
        r = calcular(ventas, PERIODO)
        self.assertEqual(r["consolidado"]["resumen"], {
            "ventas_cop": "65", "unidades": "7", "transacciones": 3,
            "lineas": 4, "ticket_promedio_cop": "21.67"})
        self.assertEqual(r["tiendas"]["id1"]["resumen"]["transacciones"], 1)
        self.assertEqual(r["tiendas"]["id1"]["por_vendedor"][0]["ticket_promedio_cop"], "25.00")
        self.assertEqual(r["consolidado"]["ranking_productos_por_unidades"], ["P1", "P2"])
        self.assertEqual(r["tiendas"]["id1"]["productos_menor_volumen"], ["P2", "P1"])
        self.assertEqual(r["tiendas"]["id1"]["participacion_ventas_pct"], "38.4615")

    def test_campos_obligatorios(self):
        for i, nombre in enumerate(COLUMNAS):
            with self.subTest(nombre=nombre):
                self.filas["id1"] = [fila("id1")]
                self.filas["id1"][0][i] = None
                with self.assertRaisesRegex(ErrorDatos, "fila 2: Campo obligatorio"):
                    self.ejecutar()

    def test_duplicados(self):
        self.filas["id1"] *= 2
        with self.assertRaisesRegex(ErrorDatos, "duplicada"):
            self.ejecutar()

    def test_importe_inconsistente(self):
        self.filas["id1"][0][-1] = Decimal("19.99")
        with self.assertRaisesRegex(ErrorDatos, "no coincide"):
            self.ejecutar()

    def test_importes_no_negativos_y_finitos(self):
        for valor in ["-1", "NaN", "Infinity", "1,000", True]:
            with self.subTest(valor=valor), self.assertRaises(ErrorDatos):
                numero(valor)

    def test_negativos_en_cada_columna(self):
        for indice in (7, 8, 9):
            with self.subTest(indice=indice):
                self.filas["id1"] = [fila("id1")]
                self.filas["id1"][0][indice] = Decimal(-1)
                with self.assertRaisesRegex(ErrorDatos, "no negativo"):
                    self.ejecutar()

    def test_decimal_exacto(self):
        self.filas["id1"] = [fila("id1", cantidad="3", precio="0.1", total="0.3")]
        ventas, _ = self.ejecutar()
        self.assertEqual(calcular(ventas, PERIODO)["consolidado"]["resumen"]["ventas_cop"], "40.3")

    def test_limites_fechas_y_zona(self):
        self.filas["id1"] = [fila("id1", ticket=str(i), cuando=f) for i, f in enumerate([
            "2026-07-05T23:59:59", "2026-07-06T00:00:00", "2026-07-12T23:59:59",
            "2026-07-13T00:00:00", "2026-07-13T04:59:59+00:00"])]
        ventas, calidad = self.ejecutar()
        self.assertEqual(len([v for v in ventas if v.tienda == "id1"]), 3)
        self.assertEqual(calidad["fuentes"][0]["fuera_periodo"], 2)

    def test_entradas_del_periodo_anterior_excluyen_domingo_5_y_no_inventan_domingo_12(self):
        for tienda in self.filas:
            self.filas[tienda] = [fila(tienda, ticket=f"T{dia}", cuando=f"2026-07-{dia:02d}")
                                  for dia in range(5, 12)]
        ventas, calidad = self.ejecutar()
        self.assertEqual([f["fuera_periodo"] for f in calidad["fuentes"]], [1, 1, 1])
        r = calcular(ventas, PERIODO)
        self.assertEqual(r["consolidado"]["resumen"]["ventas_cop"], "360")
        self.assertEqual(r["consolidado"]["por_dia"][0]["fecha"], "2026-07-06")
        domingo = r["consolidado"]["por_dia"][-1]
        self.assertEqual((domingo["fecha"], domingo["ventas_cop"], domingo["lineas"]),
                         ("2026-07-12", "0", 0))

    def test_fecha_invalida_no_se_descarta(self):
        self.filas["id1"][0][4] = "31/02/2026"
        with self.assertRaisesRegex(ErrorDatos, "Fecha inválida"):
            self.ejecutar()

    def test_filas_vacias_y_null(self):
        self.filas["id1"].append([None] * 10)
        _, calidad = self.ejecutar()
        self.assertEqual(calidad["fuentes"][0]["filas_vacias"], 1)
        self.filas["id1"][-1] = ["NULL"] * 10
        with self.assertRaisesRegex(ErrorDatos, "Campo obligatorio"):
            self.ejecutar()

    def test_tienda_incorrecta(self):
        self.filas["id1"][0][1] = "id2"
        with self.assertRaisesRegex(ErrorDatos, "Tienda ID no coincide"):
            self.ejecutar()

    def test_ticket_inconsistente(self):
        self.filas["id1"].append(fila("id1", producto="P2", cuando="2026-07-07"))
        with self.assertRaisesRegex(ErrorDatos, "ticket presenta"):
            self.ejecutar()

    def test_vendedor_en_dos_tiendas(self):
        self.filas["id2"][0][3] = "Vid1"
        with self.assertRaisesRegex(ErrorDatos, "tiendas diferentes"):
            self.ejecutar()

    def test_falta_tienda(self):
        with self.assertRaisesRegex(ErrorDatos, "Faltan archivos"):
            descubrir(Path(self.temp.name), 28)

    def test_faltan_columnas(self):
        datos, epoca, formulas = libro([fila("id1")])
        del datos[0][1]["C"]
        with patch("ventas_semanales.lectura.descubrir", return_value=(self.rutas, [])), \
             patch("ventas_semanales.lectura.leer_libro", return_value=(datos, epoca, formulas)):
            with self.assertRaisesRegex(ErrorDatos, "Faltan columnas"):
                leer_ventas(Path(self.temp.name), PERIODO)


class PeriodosYMetricas(unittest.TestCase):
    def test_calendario(self):
        self.assertEqual((PERIODO.inicio, PERIODO.fin), (date(2026, 7, 6), date(2026, 7, 12)))
        self.assertEqual(Periodo.crear(2026, 29).inicio, date(2026, 7, 13))
        self.assertEqual(Periodo.crear(2026, 30).fin, date(2026, 7, 26))

    def test_semana_invalida(self):
        for semana in [0, -1, 54]:
            with self.subTest(semana=semana), self.assertRaises(ErrorDatos):
                Periodo.crear(2026, semana)

    def test_iso_asigna_anio_y_admite_semanas_que_cruzan_diciembre(self):
        for anio, semana, inicio, fin in [
            (2026, 1, date(2025, 12, 29), date(2026, 1, 4)),
            (2026, 53, date(2026, 12, 28), date(2027, 1, 3)),
            (2027, 1, date(2027, 1, 4), date(2027, 1, 10)),
            (2020, 53, date(2020, 12, 28), date(2021, 1, 3)),
        ]:
            with self.subTest(anio=anio, semana=semana):
                periodo = Periodo.crear(anio, semana)
                self.assertEqual((periodo.inicio, periodo.fin), (inicio, fin))
                self.assertEqual(inicio.isocalendar(), (anio, semana, 1))
                self.assertEqual(fin.isocalendar(), (anio, semana, 7))

    def test_iso_rechaza_semana_53_en_anios_de_52_y_anios_fuera_de_limite(self):
        for anio, semana in [(2025, 53), (2027, 53), (1899, 1), (9999, 1)]:
            with self.subTest(anio=anio, semana=semana), self.assertRaises(ErrorDatos):
                Periodo.crear(anio, semana)

    def test_seriales_excel_y_texto(self):
        self.assertEqual(fecha(Decimal("46208")).date(), date(2026, 7, 5))
        self.assertEqual(fecha(Decimal(0), True).date(), date(1904, 1, 1))
        self.assertEqual(fecha("05/07/2026").date(), date(2026, 7, 5))
        with self.assertRaises(ErrorDatos):
            fecha(60)

    def test_ceros_y_dias_sin_ventas(self):
        r = calcular([], PERIODO)
        self.assertEqual(len(r["consolidado"]["por_dia"]), 7)
        self.assertIsNone(r["consolidado"]["resumen"]["ticket_promedio_cop"])
        self.assertIsNone(r["tiendas"]["id1"]["participacion_ventas_pct"])
        self.assertTrue(all(not v for v in r["hallazgos"].values()))

    def test_empates(self):
        ventas = [Venta("T1", t, "C1", "V" + t, fecha("2026-07-06"), "P1", "P1",
                        Decimal(1), Decimal(10), Decimal(10)) for t in ("id1", "id2", "id3")]
        r = calcular(ventas, PERIODO)
        self.assertEqual(r["hallazgos"]["tiendas_mayores_ventas"], ["id1", "id2", "id3"])
        self.assertEqual(len(r["hallazgos"]["dias_menores_ventas"]), 6)


class LectorOpenpyxl(unittest.TestCase):
    def abrir(self, celdas, epoca=False):
        # Metadatos válidos generados por openpyxl; celdas OOXML específicas
        # permiten probar cachés de fórmulas, que openpyxl no calcula al guardar.
        original = io.BytesIO()
        wb = Workbook()
        if epoca:
            wb.epoch = CALENDAR_MAC_1904
        wb.save(original)
        wb.close()
        buffer = io.BytesIO()
        with ZipFile(original) as origen, ZipFile(buffer, "w") as destino:
            for info in origen.infolist():
                contenido = origen.read(info.filename)
                if info.filename == "xl/worksheets/sheet1.xml":
                    contenido = ('<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
                                 '<dimension ref="A1:A1"/><sheetData><row r="1">' + celdas +
                                 '</row></sheetData></worksheet>').encode()
                destino.writestr(info, contenido)
        buffer.seek(0)
        return leer_libro(buffer)

    def test_formula_con_cache(self):
        filas, epoca, formulas = self.abrir('<c r="J1"><f>H1*I1</f><v>20</v></c>', True)
        self.assertEqual(filas[0][1]["J"], Decimal(20))
        self.assertTrue(epoca)
        self.assertEqual(formulas, 1)

    def test_formula_sin_cache(self):
        with self.assertRaisesRegex(ErrorDatos, "celda J1: Fórmula sin resultado"):
            self.abrir('<c r="J1"><f>H1*I1</f></c>')

    def test_error_excel(self):
        with self.assertRaisesRegex(ErrorDatos, "error de Excel"):
            self.abrir('<c r="J1" t="e"><v>#VALUE!</v></c>')

    def test_texto_inline_y_fecha_iso(self):
        filas, _, _ = self.abrir('<c r="A1" t="inlineStr"><is><t>Ticket ID</t></is></c><c r="E1" t="d"><v>2026-07-05</v></c>')
        self.assertEqual(filas[0][1]["A"], "Ticket ID")
        self.assertEqual(fecha(filas[0][1]["E"]).date(), date(2026, 7, 5))

    def test_fecha_con_formato_y_epoca_1904(self):
        wb = Workbook()
        wb.epoch = CALENDAR_MAC_1904
        wb.active["E1"] = datetime(2026, 7, 11, 23, 59, 59)
        buffer = io.BytesIO()
        wb.save(buffer)
        wb.close()
        buffer.seek(0)
        filas, epoca, _ = leer_libro(buffer)
        self.assertTrue(epoca)
        self.assertEqual(fecha(filas[0][1]["E"], epoca).isoformat(), "2026-07-11T23:59:59-05:00")

    def test_varias_hojas_rechazadas(self):
        wb = Workbook()
        wb.create_sheet("Segunda")
        buffer = io.BytesIO()
        wb.save(buffer)
        wb.close()
        buffer.seek(0)
        with self.assertRaisesRegex(ErrorDatos, "exactamente una hoja"):
            leer_libro(buffer)

    def test_archivo_corrupto(self):
        with self.assertRaisesRegex(ErrorDatos, "No se puede leer el XLSX"):
            leer_libro(io.BytesIO(b"no es un libro"))

    def test_numeros_se_convierten_a_decimal(self):
        filas, _, _ = self.abrir('<c r="I1"><v>0.1</v></c>')
        self.assertEqual(filas[0][1]["I"], Decimal("0.1"))



class EscrituraYCLI(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.resultado = {"periodo": {"anio": 2026, "semana": 28}, "valor": "0.3"}

    def test_repetible_y_json_valido(self):
        ruta = guardar(self.resultado, self.temp.name)
        primero = ruta.read_bytes()
        guardar(self.resultado, self.temp.name)
        self.assertEqual(ruta.read_bytes(), primero)
        self.assertEqual(json.loads(primero)["valor"], "0.3")

    def test_error_escritura_preserva_previo(self):
        ruta = guardar(self.resultado, self.temp.name)
        previo = ruta.read_bytes()
        with patch("ventas_semanales.proceso.os.replace", side_effect=OSError("fallo controlado")):
            with self.assertRaises(OSError):
                guardar({**self.resultado, "valor": "9"}, self.temp.name)
        self.assertEqual(ruta.read_bytes(), previo)
        self.assertFalse(list(Path(self.temp.name).glob("*.tmp")))

    def test_error_validacion_cli_preserva_previo(self):
        ruta = guardar(self.resultado, self.temp.name)
        previo = ruta.read_bytes()
        with patch("ventas_semanales.cli.procesar", side_effect=ErrorDatos("archivo: fila 2: dato inválido")), \
             patch("sys.stderr", new_callable=io.StringIO) as err:
            codigo = main(["--entrada", self.temp.name, "--anio", "2026", "--semana", "28", "--salida", self.temp.name])
        self.assertEqual(codigo, 2)
        self.assertIn("fila 2", err.getvalue())
        self.assertEqual(ruta.read_bytes(), previo)

    def test_flujo_real_iso_cruza_anio_filtra_y_nombra_por_anio_iso(self):
        entrada = Path(self.temp.name) / "semana_1_2026"
        entrada.mkdir()
        for tienda in ("id1", "id2", "id3"):
            wb = Workbook()
            wb.active.append(COLUMNAS)
            for i, cuando in enumerate(["2025-12-28", "2025-12-29", "2026-01-01", "2026-01-04", "2026-01-05"]):
                wb.active.append(fila(tienda, ticket=f"T{i}", cuando=cuando))
            wb.save(entrada / f"Ventas semana 1 tienda {tienda}.xlsx")
            wb.close()
        salida = Path(self.temp.name) / "salida"
        proceso = subprocess.run([
            sys.executable, str(Path(__file__).resolve().parents[1] / "ejecutar_flujo.py"),
            "--entrada", str(entrada), "--anio", "2026", "--semana", "1", "--salida", str(salida),
        ], capture_output=True, text=True, timeout=60)
        self.assertEqual(proceso.returncode, 0, proceso.stderr)
        r = json.loads((salida / "resultados_ventas_2026_semana_01.json").read_text())
        self.assertEqual(r["periodo"], {
            "anio": 2026, "semana": 1, "inicio": "2025-12-29", "fin": "2026-01-04",
            "zona_horaria": "America/Bogota", "convencion": "ISO 8601; lunes-domingo; año ISO",
        })
        self.assertEqual(r["consolidado"]["resumen"]["ventas_cop"], "180")
        self.assertEqual(r["consolidado"]["resumen"]["transacciones"], 9)
        self.assertEqual([f["fuera_periodo"] for f in r["calidad"]["fuentes"]], [2, 2, 2])
        self.assertEqual([d["fecha"] for d in r["consolidado"]["por_dia"]],
                         ["2025-12-29", "2025-12-30", "2025-12-31", "2026-01-01", "2026-01-02", "2026-01-03", "2026-01-04"])
        html = (salida / "reporte_ventas_2026_semana_01.html").read_text()
        self.assertIn("Semana ISO 1", html)
        self.assertIn("Domingo 04/01/2026 vs. Lunes 29/12/2025", html)
        self.assertIn("Filas excluidas por fechas ajenas al periodo: 6", html)


if __name__ == "__main__":
    unittest.main()
