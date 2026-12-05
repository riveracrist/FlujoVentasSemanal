"""Contenido exacto, casos vacíos, escapado y protección del reporte."""
import hashlib
import json
import tempfile
import unittest
from datetime import date
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from decimal import Decimal
from test_procesamiento import PERIODO
from ventas_semanales.modelo import CONVENCION, Periodo, Venta, fecha
from ventas_semanales.metricas import calcular
from ventas_semanales.reporte import guardar_html, numero, renderizar


class Documento(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.ids, self.enlaces, self.externos = [], [], []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if 'id' in attrs:
            self.ids.append(attrs['id'])
        if tag == 'a':
            self.enlaces.append(attrs['href'])
        if tag in ('iframe', 'link') or 'src' in attrs:
            self.externos.append(tag)


def datos(con_ventas=False, periodo=PERIODO, convencion=CONVENCION):
    ventas = [Venta("T1", t, "C1", "V" + t, fecha(periodo.inicio), '<script>alert("x")</script>',
                    "P1", Decimal(3), Decimal("0.1"), Decimal("0.3"))
              for t in ("id1", "id2", "id3")] if con_ventas else []
    return {'periodo': {'anio': periodo.anio, 'semana': periodo.semana, 'inicio': periodo.inicio.isoformat(), 'fin': periodo.fin.isoformat(), 'zona_horaria': 'America/Bogota', 'convencion': convencion},
            'codigo_sha256': 'a'*64, 'calidad': {'fuentes': [], 'archivos_otras_semanas': []},
            'notas': ['Texto <script>alert(1)</script>'], **calcular(ventas, periodo)}


class Reporte(unittest.TestCase):
    def test_iso_informa_periodo_comparacion_y_limite_de_dias_sin_registros(self):
        html = renderizar(datos(True), "b" * 64)
        self.assertIn("Semana ISO 28", html)
        self.assertIn("Domingo 12/07/2026 vs. Lunes 06/07/2026", html)
        self.assertIn("esto no acredita que la entrega esté completa", html)
        self.assertNotIn("sábado vs. domingo", html)

    def test_json_historico_conserva_convencion_y_comparacion_de_sus_fechas(self):
        historico = datos(True, Periodo(2026, 28, date(2026, 7, 5), date(2026, 7, 11)),
                          "domingo-sabado; semana 1 contiene enero 1")
        for sin_convencion in (False, True):
            if sin_convencion:
                historico["periodo"].pop("convencion")
            html = renderizar(historico, "b" * 64)
            self.assertNotIn("Semana ISO", html)
            self.assertIn("Sábado 11/07/2026 vs. Domingo 05/07/2026", html)

    def test_decimales(self):
        self.assertEqual(numero('162070000'), '162.070.000')
        self.assertEqual(numero('623346.15', 2), '623.346,15')
        self.assertEqual(numero('0.005', 2), '0,01')
        self.assertEqual(numero(None), 'No calculable')

    def test_ventas_decimales_empates_y_escapado(self):
        html = renderizar(datos(True), "b" * 64)
        doc = Documento(html)
        self.assertFalse(doc.externos)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("Tienda1 (id1); Tienda2 (id2); Tienda3 (id3)", html)
        self.assertIn("0,9", html)
        self.assertIn("0,30", html)
        for dia in range(6, 13):
            self.assertIn(f"{dia:02d}/07/2026", html)

    def test_vacio_escapado_enlaces_y_autonomia(self):
        html = renderizar(datos(), 'b'*64)
        doc = Documento(html)
        self.assertFalse(doc.externos)
        self.assertEqual(len(doc.ids), len(set(doc.ids)))
        self.assertTrue(all(h[1:] in doc.ids for h in doc.enlaces))
        self.assertIn('No calculable', html)
        self.assertIn('Sin ventas registradas', html)
        self.assertNotIn('NaN', html)
        for dia in range(6, 13):
            self.assertIn(f'{dia:02d}/07/2026', html)

    def test_repetible_y_preserva_previo_ante_fallos(self):
        with tempfile.TemporaryDirectory() as carpeta:
            fuente = Path(carpeta)/'metricas.json'
            fuente.write_text(json.dumps(datos()), encoding='utf-8')
            destino = guardar_html(fuente, carpeta)
            previo = destino.read_bytes()
            self.assertEqual(destino.name, 'reporte_ventas_2026_semana_28.html')
            self.assertIn(hashlib.sha256(fuente.read_bytes()).hexdigest().encode(), previo)
            guardar_html(fuente, carpeta)
            self.assertEqual(previo, destino.read_bytes())
            with patch('ventas_semanales.reporte.os.replace', side_effect=OSError('fallo controlado')):
                with self.assertRaises(OSError):
                    guardar_html(fuente, carpeta)
            self.assertEqual(previo, destino.read_bytes())
            self.assertFalse(list(Path(carpeta).glob('*.tmp')))
            fuente.write_text('{}', encoding='utf-8')
            with self.assertRaises(KeyError):
                guardar_html(fuente, carpeta)
            self.assertEqual(previo, destino.read_bytes())


class Dashboard(unittest.TestCase):
    def test_cuatro_vistas_y_calidad_fuera_de_navegacion(self):
        import re
        html = renderizar(datos(True), 'b'*64)
        self.assertEqual(re.findall(r'data-vista="([^"]+)"', html), ['consolidado','id1','id2','id3'])
        self.assertNotIn('Calidad', html.split('<nav',1)[1].split('</nav>',1)[0])
        self.assertNotIn('Calidad y fuentes', html)
        self.assertNotIn('<details class="fuentes">', html)
        self.assertIn('No hay datos de semanas anteriores', html)
        self.assertIn('<main id="contenido">', html)

    def test_svg_usa_siete_dias_y_tres_metricas_con_valores_exactos(self):
        import re
        from xml.etree import ElementTree as ET
        r = datos(True)
        html = renderizar(r, 'b'*64)
        graficos = [ET.fromstring(s) for s in re.findall(r'<svg\b.*?</svg>',html,re.S)]
        self.assertEqual(len(graficos), 44)  # 36 diarios y 8 donas (tiendas y vendedores)
        for campo in ('ventas_cop','unidades','transacciones'):
            diarios = [g for g in graficos if g.attrib.get('data-campo')==campo]
            self.assertEqual(len(diarios), 12)
            for indice, grafico in enumerate(diarios):
                puntos = grafico.findall('g')
                self.assertEqual(len(puntos), [28,21,21,7,7,7,7,7,7,7,7,7][indice])
                self.assertTrue(all('data-tip' in p.attrib for p in puntos))
                self.assertTrue(all(p.find('title').text==p.attrib['aria-label'] for p in puntos))
        ventas = next(g for g in graficos if g.attrib.get('data-campo')=='ventas_cop')
        self.assertIn('0,9 COP', ventas.find('g/title').text)
        for punto in ventas.findall('g')[1:7]:
            self.assertIn('0 COP', punto.find('title').text)
        self.assertEqual(r, datos(True))

    def test_dona_usa_arcos_proporcionales_y_base_cero(self):
        from xml.etree import ElementTree as ET
        from ventas_semanales.reporte import dona
        import re
        for con_ventas in (True, False):
            html = dona(datos(con_ventas), 'consolidado')
            svg = ET.fromstring(re.search(r'<svg.*?</svg>',html,re.S).group())
            segmentos = svg.findall('g/circle')
            self.assertEqual(len(segmentos), 3)
            for segmento in segmentos:
                self.assertEqual(segmento.attrib['pathLength'], '100')
                valor = Decimal(segmento.attrib['stroke-dasharray'].split()[0])
                self.assertAlmostEqual(valor, Decimal(100)/3 if con_ventas else Decimal(0), places=2)

    def test_variaciones_base_cero_y_signos(self):
        from ventas_semanales.reporte import variacion
        self.assertEqual(variacion('150','100'), (Decimal(50), '+50 COP', '+50,00 %'))
        self.assertEqual(variacion('50','100'), (Decimal(-50), '-50 COP', '-50,00 %'))
        self.assertEqual(variacion('10','0'), (Decimal(10), '+10 COP', 'No calculable'))
        self.assertEqual(variacion('0','0'), (Decimal(0), '0 COP', 'No calculable'))

    def test_graficos_cero_sin_valores_invalidos(self):
        import re
        from xml.etree import ElementTree as ET
        html = renderizar(datos(), 'b'*64)
        for svg in re.findall(r'<svg\b.*?</svg>',html,re.S):
            ET.fromstring(svg)
            self.assertNotIn('Infinity', svg)
            self.assertNotIn('NaN', svg)
            self.assertNotIn('stroke-dasharray="-', svg)

    def test_lineas_consolidado_y_barras_horizontales(self):
        import re
        from xml.etree import ElementTree as ET
        html = renderizar(datos(True), 'b'*64)
        svg = [ET.fromstring(s) for s in re.findall(r'<svg\b.*?</svg>',html,re.S)]
        for campo in ('ventas_cop','unidades','transacciones'):
            lineas = next(g for g in svg if g.attrib.get('data-campo')==campo)
            self.assertEqual(len(lineas.findall('polyline')),4)
            self.assertEqual(len({p.attrib['stroke'] for p in lineas.findall('polyline')}),4)
        barras = [g for g in svg if g.attrib.get('data-tipo')=='barras']
        self.assertTrue(all(g.attrib['data-orientacion']=='horizontal' for g in barras))
        for grafico in barras:
            self.assertTrue(all(g.find('rect').attrib['x']=='95' for g in grafico.findall('g')))

    def test_vendedores_distintos_por_tienda(self):
        from ventas_semanales.reporte import vendedores_tarjetas
        r = datos(True)
        r['tiendas']['id1']['por_vendedor'] *= 2
        html = vendedores_tarjetas(r['tiendas'])
        self.assertEqual(html.count('data-vendedores="1"'),3)
        self.assertIn('vendedores con ventas registradas',html)
        self.assertEqual(vendedores_tarjetas(datos()['tiendas']).count('data-vendedores="0"'),3)


class VendedoresYTops(unittest.TestCase):
    def test_serie_diaria_reconcilia_y_no_duplica_tickets(self):
        ventas = [Venta("T1", "id1", "C1", "V1", fecha("2026-07-06"), "A", "P1", Decimal(1), Decimal(10), Decimal(10)),
                  Venta("T1", "id1", "C1", "V1", fecha("2026-07-06"), "B", "P2", Decimal(2), Decimal(5), Decimal(10)),
                  Venta("T2", "id1", "C2", "V1", fecha("2026-07-08"), "A", "P1", Decimal(1), Decimal(10), Decimal(10))]
        r = calcular(ventas, PERIODO)
        vendedor = r['consolidado']['por_vendedor'][0]
        self.assertEqual(vendedor['por_dia'], r['tiendas']['id1']['por_vendedor'][0]['por_dia'])
        self.assertEqual(len(vendedor['por_dia']),7)
        self.assertEqual(vendedor['por_dia'][0]['transacciones'],1)
        self.assertEqual(vendedor['por_dia'][1]['ventas_cop'],'0')
        self.assertIsNone(vendedor['por_dia'][1]['ticket_promedio_cop'])
        for campo in ('ventas_cop','unidades','transacciones','lineas'):
            self.assertEqual(sum(Decimal(str(d[campo])) for d in vendedor['por_dia']),Decimal(str(vendedor[campo])))

    def test_top_tres_y_empates(self):
        from ventas_semanales.reporte import mejores_tres
        filas = [{'producto_id':str(i),'unidades':str(n)} for i,n in enumerate([7,10,7,9,1])]
        self.assertEqual([v['unidades'] for v in mejores_tres(filas,'unidades')],['10','9','7','7'])
        self.assertEqual(mejores_tres([], 'unidades'),[])
        self.assertEqual(len(mejores_tres(filas[:2], 'unidades')),2)

    def test_ranking_en_cada_vista_y_controles_de_series(self):
        html=renderizar(datos(True),'b'*64)
        self.assertEqual(html.count('data-top="productos"'),4)
        self.assertEqual(html.count('data-top="vendedores"'),4)
        self.assertEqual(html.count('<h3>Evolución de ventas por vendedor</h3>'),4)
        self.assertEqual(html.count('<article class="panel" data-grafico="lineas"'),8)
        self.assertIn('data-trazo="0"',html)
        self.assertIn('data-serie="0" checked',html)
        self.assertEqual(html.count('<h3>Participación de ventas por vendedor</h3>'),4)

    def test_json_anterior_no_inventa_series(self):
        r=datos(True)
        for d in [r['consolidado'], *r['tiendas'].values()]:
            for v in d['por_vendedor']:
                del v['por_dia']
        html=renderizar(r,'b'*64)
        self.assertIn('Regenera el JSON',html)
