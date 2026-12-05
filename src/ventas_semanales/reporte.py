"""Presentación HTML autónoma de las métricas validadas, sin recalcular ventas."""

import hashlib
import json
import os
import tempfile
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
from html import escape
from pathlib import Path


def texto(valor):
    return escape(str(valor), quote=True)


def numero(valor, decimales=None):
    if valor is None:
        return "No calculable"
    with localcontext() as contexto:
        contexto.prec = 80
        valor = Decimal(str(valor))
        if decimales is not None:
            valor = valor.quantize(Decimal(1).scaleb(-decimales), rounding=ROUND_HALF_UP)
        cadena = format(valor, ",f")
    return cadena.replace(",", "_").replace(".", ",").replace("_", ".")


def dia(valor):
    fecha = date.fromisoformat(valor)
    nombres = ("Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo")
    return f"{nombres[fecha.weekday()]} {fecha:%d/%m/%Y}"


def tabla(titulo, columnas, filas):
    encabezado = "".join(f'<th scope="col">{texto(c)}</th>' for c in columnas)
    cuerpo = "".join("<tr>" + "".join(f"<td>{texto(c)}</td>" for c in fila) + "</tr>" for fila in filas)
    if not cuerpo:
        cuerpo = f'<tr><td colspan="{len(columnas)}">Sin ventas registradas en el periodo.</td></tr>'
    return (f'<div class="tabla" tabindex="0" role="region" aria-label="{texto(titulo)}">'
            f'<table><caption>{texto(titulo)}</caption><thead><tr>{encabezado}</tr></thead>'
            f'<tbody>{cuerpo}</tbody></table></div>')


def indicadores(resumen):
    campos = (("Ventas · COP", "ventas_cop", None), ("Unidades", "unidades", None),
              ("Transacciones", "transacciones", None), ("Ticket promedio · COP", "ticket_promedio_cop", 2))
    return '<div class="indicadores">' + "".join(
        f'<div class="indicador"><span>{etiqueta}</span><strong>{numero(resumen[clave], dec)}</strong></div>'
        for etiqueta, clave, dec in campos) + "</div>"


def barras(titulo, filas, etiqueta, campo, unidad):
    maximo = max((Decimal(str(f[campo])) for f in filas), default=Decimal(0))
    contenido = []
    for fila in filas:
        valor = Decimal(str(fila[campo]))
        with localcontext() as contexto:
            contexto.prec = 80
            ancho = format(valor / maximo * 100 if maximo else Decimal(0), ".4f")
        contenido.append(f'<div class="barra"><div class="barra-titulo"><span>{texto(etiqueta(fila))}</span>'
                         f'<strong>{numero(valor)} {texto(unidad)}</strong></div>'
                         f'<div class="pista" aria-hidden="true"><div style="width:{ancho}%"></div></div></div>')
    return f'<figure><figcaption>{texto(titulo)}</figcaption>' + "".join(contenido) + "</figure>"


def detalle(datos, titulo):
    productos = {p["producto_id"]: p for p in datos["por_producto"]}
    columnas = ["Producto", "ID", "Tiendas", "Unidades", "Ventas COP", "Participación %"]

    def productos_tabla(nombre, orden):
        return tabla(nombre, columnas, [
            [p["nombre"], p["producto_id"], ", ".join(p["tiendas"]), numero(p["unidades"]),
             numero(p["ventas_cop"]), numero(p["participacion_ventas_pct"], 4)]
            for p in (productos[k] for k in orden)])

    diarios = tabla(f"{titulo} · comportamiento diario",
                    ["Fecha", "Ventas COP", "Unidades", "Transacciones", "Ticket promedio COP"],
                    [[dia(d["fecha"]), numero(d["ventas_cop"]), numero(d["unidades"]),
                      numero(d["transacciones"]), numero(d["ticket_promedio_cop"], 2)] for d in datos["por_dia"]])
    vendedores = tabla(f"{titulo} · vendedores por ventas",
                       ["Vendedor", "Tienda", "Ventas COP", "Unidades", "Transacciones", "Ticket promedio COP", "Participación %"],
                       [[v["vendedor_id"], v["tienda_id"], numero(v["ventas_cop"]), numero(v["unidades"]),
                         numero(v["transacciones"]), numero(v["ticket_promedio_cop"], 2),
                         numero(v["participacion_ventas_pct"], 4)]
                        for v in sorted(datos["por_vendedor"], key=lambda v: (-Decimal(v["ventas_cop"]), v["vendedor_id"]))])
    return (diarios + productos_tabla(f"{titulo} · productos de mayor a menor volumen", datos["ranking_productos_por_unidades"])
            + '<details><summary>Productos de menor a mayor volumen registrado</summary>'
            + productos_tabla(f"{titulo} · menor volumen", datos["productos_menor_volumen"]) + '</details>'
            + '<p class="nota">Los rankings incluyen todos los productos con ventas registradas. No representan un catálogo '
              'de productos sin ventas. La participación se calcula sobre las ventas de esta sección.</p>' + vendedores)


# Estilos e interacción se incluyen en el HTML; no se requieren CDN ni servicios.
ESTILO = Path(__file__).with_name("dashboard.css").read_text(encoding="utf-8")
SCRIPT = Path(__file__).with_name("dashboard.js").read_text(encoding="utf-8")
COLORES = ("#147d70", "#7771d7", "#e9a04a")
METRICAS = {"ventas_cop": ("Ventas", "COP"), "unidades": ("Unidades", "unidades"),
            "transacciones": ("Transacciones", "transacciones")}


def coordenada(valor):
    """Solo geometría SVG: las cifras mostradas conservan Decimal."""
    return format(float(valor), ".3f")


def abreviado(valor):
    valor = Decimal(str(valor))
    if valor >= 1000000:
        return numero(valor / Decimal(1000000), 1) + " M"
    if valor >= 1000:
        return numero(valor / Decimal(1000), 1) + " mil"
    return numero(valor, 0)


def marca(tip, contenido):
    return (f'<g class="dato" tabindex="0" role="img" aria-label="{texto(tip)}" '
            f'data-tip="{texto(tip)}"><title>{texto(tip)}</title>{contenido}</g>')


def barras_diarias_horizontales(series, campo):
    maximo = max((Decimal(str(d[campo])) for _, datos, _ in series for d in datos["por_dia"]), default=Decimal(0))
    techo = maximo * Decimal("1.1") if maximo else Decimal(1)
    salida = [f'<svg class="grafico" viewBox="0 0 730 450" data-campo="{campo}" data-tipo="barras" data-orientacion="horizontal" role="group" aria-label="{texto(METRICAS[campo][0])} por día · barras horizontales">']
    for i in range(5):
        x = 95 + 550 * i / 4
        salida.append(f'<line class="rejilla" x1="{x}" x2="{x}" y1="20" y2="405"/>'
                      f'<text class="eje" x="{x}" y="430" text-anchor="middle">{abreviado(techo * i / 4)}</text>')
    for i, d in enumerate(series[0][1]["por_dia"]):
        y = 28 + i * 54
        etiqueta = dia(d["fecha"]).split()[0][:3] + ' ' + d["fecha"][8:10]
        salida.append(f'<text class="eje" x="82" y="{y+16}" text-anchor="end">{texto(etiqueta)}</text>')
    for indice, (nombre, datos, color) in enumerate(series):
        alto = min(22, 36 / len(series))
        for i, d in enumerate(datos["por_dia"]):
            y = 28 + i * 54 + indice * alto
            ancho = float(Decimal(str(d[campo])) / techo) * 550
            tip = f'{nombre} · {dia(d["fecha"])} · {numero(d[campo])} {METRICAS[campo][1]}'
            forma = f'<rect x="95" y="{coordenada(y)}" width="{coordenada(ancho)}" height="{coordenada(alto-2)}" rx="3" fill="{color}"/>'
            forma += f'<rect x="95" y="{coordenada(y)}" width="{coordenada(max(5,ancho))}" height="{coordenada(alto-2)}" fill="transparent"/>'
            salida.append(marca(tip, forma))
    return ''.join(salida) + '</svg>'


def vendedores_tarjetas(tiendas):
    contenido = []
    for clave, tienda in tiendas.items():
        cantidad = len({v["vendedor_id"] for v in tienda["por_vendedor"]})
        contenido.append(f'<div class="vendedores-tarjeta" data-tienda="{texto(clave)}" data-vendedores="{cantidad}">'
                         f'<span>{texto(tienda["nombre"])}</span><strong>{cantidad}</strong><small>vendedores con ventas registradas</small></div>')
    return '<div class="vendedores-resumen" aria-label="Vendedores por tienda">' + ''.join(contenido) + '</div>'


def grafico_diario(series, campo, agrupado=False):
    """Renderiza puntos/barras desde las series diarias existentes, sin reagrupar ventas."""
    if agrupado:
        return barras_diarias_horizontales(series, campo)
    fechas = series[0][1]["por_dia"]
    maximo = max((Decimal(str(d[campo])) for _, datos, _ in series for d in datos["por_dia"]), default=Decimal(0))
    techo = maximo * Decimal("1.2") if maximo else Decimal(1)
    x0, y0, ancho, alto = 70, 28, 620, 218
    tipo = "barras" if agrupado else "lineas"
    salida = [f'<svg class="grafico" viewBox="0 0 730 295" data-campo="{campo}" data-tipo="{tipo}" role="group" aria-label="{texto(METRICAS[campo][0])} por día">']
    for i in range(5):
        y = y0 + alto * i / 4
        valor = techo * Decimal(4-i) / 4
        salida.append(f'<line class="rejilla" x1="{x0}" x2="700" y1="{y}" y2="{y}"/>'
                      f'<text class="eje" x="58" y="{y+4}" text-anchor="end">{abreviado(valor)}</text>')
    for i, d in enumerate(fechas):
        x = x0 + ancho * (i + .5) / 7
        etiqueta = dia(d["fecha"]).split()[0][:3]
        salida.append(f'<text class="eje" x="{x}" y="270" text-anchor="middle">{etiqueta}</text>'
                      f'<text class="eje fecha" x="{x}" y="287" text-anchor="middle">{texto(d["fecha"][8:10])}</text>')
    for indice, (nombre, datos, color) in enumerate(series):
        puntos = []
        for i, d in enumerate(datos["por_dia"]):
            valor = Decimal(str(d[campo]))
            x = x0 + ancho * (i + .5) / 7
            y = y0 + alto - float(valor / techo) * alto
            puntos.append((x, y, d))
        if not agrupado:
            puntos_svg = " ".join(f"{coordenada(x)},{coordenada(y)}" for x, y, _ in puntos)
            if len(series) == 1:
                salida.append(f'<polygon data-trazo="{indice}" points="{puntos[0][0]},246 {puntos_svg} {puntos[-1][0]},246" fill="{color}" opacity=".08"/>')
            salida.append(f'<polyline data-trazo="{indice}" points="{puntos_svg}" fill="none" stroke="{color}" stroke-width="1.7" stroke-linejoin="round"/>')
        for x, y, d in puntos:
            tip = f'{nombre} · {dia(d["fecha"])} · {numero(d[campo])} {METRICAS[campo][1]}'
            if agrupado:
                bar_ancho = 54 / len(series)
                bx = x - 27 + indice * bar_ancho
                forma = f'<rect x="{bx}" y="{coordenada(y)}" width="{bar_ancho-3}" height="{coordenada(246-y)}" rx="3" fill="{color}"/>'
                # Punto accesible incluso cuando el valor es cero.
                forma += f'<rect x="{bx}" y="{coordenada(min(y,241))}" width="{bar_ancho-3}" height="{coordenada(max(5,246-y))}" fill="transparent"/>'
            else:
                forma = f'<circle cx="{x}" cy="{coordenada(y)}" r="3.5" fill="white" stroke="{color}" stroke-width="1.7"/>'
            salida.append(marca(tip, forma).replace('<g ', f'<g data-trazo="{indice}" ', 1))
    salida.append('</svg>')
    return "".join(salida)


def leyenda(series, interactiva=False):
    if interactiva:
        elementos = []
        for i, (nombre, _, color) in enumerate(series):
            elementos.append(f'<label class="serie-opcion"><input type="checkbox" data-serie="{i}" checked><i style="--serie-color:{color}"></i><span>{texto(nombre)}</span></label>')
        return '<details class="selector-series"><summary>Vendedores visibles <span data-series-contador></span></summary><div class="selector-series-lista">' + ''.join(elementos) + '</div></details>'
    elementos = []
    for i, (nombre, _, color) in enumerate(series):
        etiqueta = f'<i style="background:{color}"></i>{texto(nombre)}'
        elementos.append(f'<button type="button" data-serie="{i}" aria-pressed="true">{etiqueta}</button>'
                         if interactiva else f'<span>{etiqueta}</span>')
    return '<div class="leyenda">' + ''.join(elementos) + '</div>'


def panel_grafico(titulo, subtitulo, series, agrupado=False, controles_series=True):
    return ('<article class="panel"' + (' data-grafico="lineas"' if not agrupado else '')
            + '><div class="panel-cabecera"><div><h3>' + texto(titulo) + '</h3><p>'
            + texto(subtitulo) + '</p></div><span class="insignia">7 días</span></div>' + leyenda(series, not agrupado)
            + ('<div class="controles-series"><button type="button" data-series-accion="mostrar">Mostrar todos</button>'
               '<button type="button" data-series-accion="ocultar">Ocultar todos</button></div>' if not agrupado and controles_series else '')
            + ('<p class="nota" data-sin-series hidden>Activa una línea desde la leyenda para comparar.</p>' if not agrupado else '')
            + ''.join(f'<div data-metrica="{campo}">' + grafico_diario(series, campo, agrupado) + '</div>'
                      for campo in METRICAS) + '</article>')


def mejores_tres(filas, campo):
    orden = sorted(filas, key=lambda f: (-Decimal(str(f[campo])), str(f.get("producto_id", f.get("vendedor_id", "")))))
    if len(orden) <= 3:
        return orden
    limite = Decimal(str(orden[2][campo]))
    return [f for f in orden if Decimal(str(f[campo])) >= limite]


def tops(datos):
    partes = ['<div class="grid-igual tops">']
    for tipo, titulo, filas, campo, unidad in (
            ('productos', 'Top 3 productos', datos['por_producto'], 'unidades', 'unidades'),
            ('vendedores', 'Top 3 vendedores', datos['por_vendedor'], 'ventas_cop', 'COP')):
        partes.append(f'<article class="panel" data-top="{tipo}"><h3>{titulo}</h3><p class="nota">'
                      f'{"Por unidades vendidas" if tipo == "productos" else "Por ventas en COP"} · Incluye empates en el tercer puesto</p><ol class="ranking-top">')
        seleccion = mejores_tres(filas, campo)
        anterior, puesto = None, 0
        for i, f in enumerate(seleccion):
            valor = Decimal(str(f[campo]))
            if valor != anterior:
                puesto = i+1
            anterior = valor
            nombre = f['nombre'] if tipo == 'productos' else f['vendedor_id']
            detalle = f['producto_id'] if tipo == 'productos' else f['tienda_id']
            partes.append(f'<li data-ranking-id="{texto(detalle if tipo == "productos" else f["vendedor_id"])}" data-valor="{texto(f[campo])}">'
                          f'<span class="puesto">{puesto:02d}</span><div><strong>{texto(nombre)}</strong><small>{texto(detalle)}</small></div>'
                          f'<span class="ranking-valor">{numero(f[campo])}<small>{unidad}</small></span></li>')
        if not seleccion:
            partes.append('<li>Sin ventas registradas en el periodo.</li>')
        partes.append('</ol></article>')
    return ''.join(partes) + '</div>'


def evolucion_vendedores(datos, colores):
    vendedores = sorted(datos['por_vendedor'], key=lambda v: (-Decimal(v['ventas_cop']), v['vendedor_id']))
    if not vendedores:
        return '<article class="panel"><h3>Evolución de ventas por vendedor</h3><p>Sin vendedores con ventas registradas.</p></article>'
    if any('por_dia' not in v for v in vendedores):
        return '<article class="panel"><h3>Evolución de ventas por vendedor</h3><p>El resultado no contiene series diarias por vendedor. Regenera el JSON con el procesamiento actualizado.</p></article>'
    series = [(v['vendedor_id'] + ' · ' + v['tienda_id'], v, colores[v['vendedor_id']]) for v in vendedores]
    return panel_grafico('Evolución de ventas por vendedor', 'Selecciona los vendedores que quieres comparar. Ventas en COP, unidades o transacciones según el selector.', series)


def participacion_vendedores(datos, colores):
    vendedores = sorted(datos['por_vendedor'], key=lambda v: (-Decimal(v['ventas_cop']), v['vendedor_id']))
    total = sum((Decimal(v['ventas_cop']) for v in vendedores), Decimal(0))
    partes = ['<article class="panel"><div class="panel-cabecera"><div><h3>Participación de ventas por vendedor</h3><p>Porcentaje de las ventas semanales de esta vista · COP</p></div></div>']
    if not vendedores or not total:
        return ''.join(partes) + '<p class="nota">Sin ventas registradas para calcular participaciones.</p></article>'
    # Distribuir las centésimas restantes evita que el redondeo visible sume 99,99 o 100,01.
    porcentajes = [Decimal(v['ventas_cop']) / total * 100 for v in vendedores]
    centesimas = [int(p * 100) for p in porcentajes]
    restantes = 10000 - sum(centesimas)
    orden = sorted(range(len(vendedores)), key=lambda i: -(porcentajes[i] * 100 - centesimas[i]))
    for i in orden[:restantes]:
        centesimas[i] += 1
    partes.append('<div class="participacion-circular"><div class="dona-wrap"><svg viewBox="0 0 240 240" class="dona" data-tipo="participacion-vendedores" role="group" aria-label="Participación de ventas por vendedor">')
    offset = Decimal(0)
    leyendas = []
    for i, v in enumerate(vendedores):
        ventas = Decimal(v['ventas_cop'])
        pct = porcentajes[i]
        visible = Decimal(centesimas[i]) / 100
        color = colores.get(v['vendedor_id'], '#147d70')
        nombre = v['vendedor_id'] + ' · ' + v['tienda_id']
        tip = f'{nombre} · {numero(visible, 2)} % · {numero(ventas)} COP'
        partes.append(marca(tip, f'<circle cx="120" cy="120" r="88" pathLength="100" fill="none" stroke="{color}" stroke-width="28" stroke-dasharray="{coordenada(pct)} {coordenada(100-pct)}" stroke-dashoffset="{coordenada(-offset)}" transform="rotate(-90 120 120)"/>'))
        offset += pct
        leyendas.append(f'<div><span><i style="background:{color}"></i>{texto(nombre)}</span><strong>{numero(visible, 2)} %</strong><small>{numero(ventas)} COP</small></div>')
    partes.append('<text x="120" y="118" text-anchor="middle" class="dona-numero">100 %</text><text x="120" y="142" text-anchor="middle" class="eje">de esta vista</text></svg></div><div class="distribucion">' + ''.join(leyendas) + '</div></div><p class="nota">Porcentajes redondeados a dos decimales y ajustados en centésimas para sumar 100 %.</p></article>')
    return ''.join(partes)


def dona(resultado, seleccion):
    tiendas = resultado["tiendas"]
    total = Decimal(resultado["consolidado"]["resumen"]["ventas_cop"])
    offset = Decimal(0)
    partes = ['<div class="dona-wrap"><svg viewBox="0 0 240 240" class="dona" role="group" aria-label="Distribución de ventas por tienda">',
              '<circle cx="120" cy="120" r="88" fill="none" stroke="#edf0f3" stroke-width="28"/>']
    for i, (clave, t) in enumerate(tiendas.items()):
        porcentaje = Decimal(t["resumen"]["ventas_cop"]) / total * 100 if total else Decimal(0)
        tip = f'{t["nombre"]} · {numero(t["resumen"]["ventas_cop"])} COP · {numero(t["participacion_ventas_pct"], 4)} %'
        partes.append(marca(tip, f'<circle cx="120" cy="120" r="88" pathLength="100" fill="none" stroke="{COLORES[i]}" '
                           f'stroke-width="28" stroke-dasharray="{coordenada(porcentaje)} {coordenada(100-porcentaje)}" '
                           f'stroke-dashoffset="{coordenada(-offset)}" transform="rotate(-90 120 120)" '
                           f'opacity="{1 if seleccion in ("consolidado",clave) else .25}"/>'))
        offset += porcentaje
    centro = "100 %" if total and seleccion == "consolidado" else (
        numero(tiendas[seleccion]["participacion_ventas_pct"], 2) + " %" if seleccion != "consolidado" and total else "—")
    partes.append(f'<text x="120" y="118" text-anchor="middle" class="dona-numero">{centro}</text>'
                  '<text x="120" y="142" text-anchor="middle" class="eje">del consolidado</text></svg></div>')
    partes.append('<div class="distribucion">')
    for i, (clave, t) in enumerate(tiendas.items()):
        partes.append(f'<div><span><i style="background:{COLORES[i]}"></i>{texto(t["nombre"])}</span>'
                      f'<strong>{numero(t["participacion_ventas_pct"], 2)} %</strong>'
                      f'<small>{numero(t["resumen"]["ventas_cop"])} COP</small></div>')
    return ('<article class="panel"><div class="panel-cabecera"><div><h3>Participación en ventas</h3>'
            '<p>Distribución del total semanal · COP</p></div></div>' + ''.join(partes) + '</div></article>')


def variacion(actual, anterior):
    """Comparación descriptiva de agregados existentes; no altera métricas fuente."""
    with localcontext() as contexto:
        contexto.prec = 80
        diferencia = Decimal(str(actual)) - Decimal(str(anterior))
        porcentaje = diferencia / Decimal(str(anterior)) * 100 if Decimal(str(anterior)) else None
    signo = "+" if diferencia > 0 else ""
    pct = ("+" if porcentaje is not None and porcentaje > 0 else "") + numero(porcentaje, 2)
    return diferencia, f'{signo}{numero(diferencia)} COP', pct + (' %' if porcentaje is not None else '')


def pulso(datos):
    dias = datos["por_dia"]
    if not datos["resumen"]["lineas"]:
        return '<div class="vacio">Sin ventas registradas en el periodo.</div>'
    maximo = max(Decimal(d["ventas_cop"]) for d in dias)
    minimo = min(Decimal(d["ventas_cop"]) for d in dias)
    mayor = [dia(d["fecha"]) for d in dias if Decimal(d["ventas_cop"]) == maximo]
    menor = [dia(d["fecha"]) for d in dias if Decimal(d["ventas_cop"]) == minimo]
    diff, absoluto, pct = variacion(dias[-1]["ventas_cop"], dias[0]["ventas_cop"])
    comparacion = dia(dias[-1]["fecha"]) + " vs. " + dia(dias[0]["fecha"])
    return ('<div class="pulso"><article><span class="mini-etiqueta">Pico de ventas</span>'
            f'<strong>{numero(maximo)} <small>COP</small></strong><p>{texto(" · ".join(mayor))}</p></article>'
            '<article><span class="mini-etiqueta">Menor actividad</span>'
            f'<strong>{numero(minimo)} <small>COP</small></strong><p>{texto(" · ".join(menor))}</p></article>'
            '<article><span class="mini-etiqueta">Cierre frente al inicio</span>'
            f'<strong class="{"positivo" if diff >= 0 else "negativo"}">{pct}</strong><p>{absoluto} · {texto(comparacion)}</p></article></div>')


def ranking_diario(datos):
    filas = sorted(datos["por_dia"], key=lambda d: (-Decimal(d["ventas_cop"]), d["fecha"]))
    return ('<article class="panel"><div class="panel-cabecera"><div><h3>De mayor a menor venta</h3>'
            '<p>Compara el peso de cada día · COP</p></div></div>'
            + barras("Ventas diarias ordenadas", filas, lambda d: dia(d["fecha"]), "ventas_cop", "COP") + '</article>')


def comparaciones(resultado, seleccion):
    filas = []
    tiendas = list(resultado["tiendas"].items())
    for i, (a, tienda) in enumerate(tiendas):
        for b, otra in tiendas[i+1:]:
            if seleccion != "consolidado" and seleccion not in (a,b):
                continue
            if seleccion == b:
                origen, base = otra, tienda
            else:
                origen, base = tienda, otra
            _, absoluto, porcentaje = variacion(origen["resumen"]["ventas_cop"], base["resumen"]["ventas_cop"])
            filas.append([origen["nombre"] + ' vs. ' + base["nombre"], absoluto, porcentaje])
    return ('<article class="panel"><h3>Diferencias entre tiendas</h3><p class="nota">Mismo periodo. El porcentaje usa la segunda tienda como base.</p>'
            + tabla("Brecha de ventas semanal", ["Comparación", "Diferencia absoluta", "Diferencia %"], filas) + '</article>')


def cambios_diarios(datos, titulo):
    filas = []
    previo = None
    for d in datos["por_dia"]:
        if previo is None:
            absoluto, porcentaje = '—', 'Sin día anterior en el periodo'
        else:
            _, absoluto, porcentaje = variacion(d["ventas_cop"], previo)
        filas.append([dia(d["fecha"]), numero(d["ventas_cop"]), absoluto, porcentaje])
        previo = d["ventas_cop"]
    return tabla(titulo + " · variación diaria", ["Día", "Ventas COP", "Cambio vs. día anterior", "Cambio %"], filas)


def comparativo_tabla(resultado):
    return tabla("Indicadores por tienda",
                 ["Tienda", "Ventas COP", "Participación %", "Unidades", "Transacciones", "Líneas", "Ticket promedio COP"],
                 [[resultado["tiendas"][t["tienda_id"]]["nombre"], numero(t["ventas_cop"]), numero(t["participacion_ventas_pct"],4),
                   numero(t["unidades"]), numero(t["transacciones"]), numero(t["lineas"]), numero(t["ticket_promedio_cop"],2)]
                  for t in resultado["comparativo_tiendas"]])


def hallazgos_detallados(resultado):
    nombres = {k:t["nombre"] for k,t in resultado["tiendas"].items()}
    productos = {v["producto_id"]:v["nombre"] for v in resultado["consolidado"]["por_producto"]}
    etiquetas = {
        "tiendas_mayores_ventas": ("Tiendas líderes en ventas", nombres),
        "tiendas_mas_unidades": ("Tiendas líderes en unidades", nombres),
        "dias_mayores_ventas": ("Días de mayores ventas", None),
        "dias_menores_ventas": ("Días de menores ventas", None),
        "vendedores_mayores_ventas": ("Vendedores con mayores ventas", {}),
        "productos_mayores_ventas": ("Productos con mayores ventas", productos),
        "productos_mas_unidades": ("Productos con más unidades", productos),
        "productos_en_varias_tiendas": ("Productos compartidos entre tiendas", productos),
    }
    filas = []
    for clave,(etiqueta,mapa) in etiquetas.items():
        valores = [dia(v) if mapa is None else f"{mapa[v]} ({v})" if v in mapa else v
                   for v in resultado["hallazgos"][clave]]
        filas.append(f'<li><strong>{etiqueta}:</strong> {texto("; ".join(valores) or "Sin ventas registradas")}.</li>')
    return '<h3>Todos los hallazgos del periodo</h3><ul>' + ''.join(filas) + '</ul>'


def renderizar(resultado, json_sha256):
    p = resultado["periodo"]
    anio, semana = int(p["anio"]), int(p["semana"])
    # Un JSON histórico conserva sus fechas y no se reetiqueta como ISO.
    etiqueta = f'Semana {"ISO " if p.get("convencion", "").startswith("ISO 8601;") else ""}{semana}'
    tiendas = resultado["tiendas"]
    nombres = {k: t["nombre"] for k, t in tiendas.items()}
    colores_vendedores = {v['vendedor_id']: f'hsl({i*137.508 % 360:.1f} 58% 40%)'
                         for i,v in enumerate(sorted(resultado['consolidado']['por_vendedor'], key=lambda v:v['vendedor_id']))}
    serie_tiendas = [(t["nombre"], t, COLORES[i]) for i, t in enumerate(tiendas.values())]
    vistas = [("consolidado", "Consolidado", resultado["consolidado"], "#147d70")]
    vistas += [(k, f'Tienda {i+1}', t, COLORES[i]) for i, (k,t) in enumerate(tiendas.items())]
    partes = [f'<!doctype html><html lang="es"><head><meta charset="utf-8">'
              f'<meta name="viewport" content="width=device-width,initial-scale=1">'
              f'<title>Dashboard de ventas · {anio} · {etiqueta}</title><style>{ESTILO}</style></head><body>',
              '<a class="saltar" href="#contenido">Saltar al dashboard</a>',
              '<aside class="sidebar" id="sidebar"><div class="marca"><span class="marca-icono">▥</span><div>VENTAS<span>Inteligencia comercial</span></div></div>'
              '<p class="nav-titulo">ESPACIO DE ANÁLISIS</p><nav aria-label="Vistas del dashboard">']
    for i, (clave, titulo, _, color) in enumerate(vistas):
        partes.append(f'<a class="nav-item" href="#{texto(clave)}" data-vista="{texto(clave)}"'
                      f'{" aria-current=page" if not i else ""}><span class="nav-icono" style="color:{color}">{"◈" if not i else "▥"}</span>{titulo}'
                      f'<span class="nav-flecha">›</span></a>')
    partes += ['</nav><div class="sidebar-pie"><span class="estado-punto"></span> Datos del periodo'
               f'<strong>{etiqueta} · {anio}</strong><small>3 tiendas · Pesos colombianos</small></div></aside>',
               '<div class="velo" id="velo"></div><main id="contenido"><header class="topbar">'
               '<button class="menu" type="button" aria-controls="sidebar" aria-expanded="false" aria-label="Abrir navegación">☰</button>'
               '<div class="breadcrumb">Análisis comercial <span>/</span> <strong id="vista-actual">Consolidado</strong></div>'
               f'<div class="periodo">◷ &nbsp; {texto(p["inicio"])} — {texto(p["fin"])}</div></header>',
               '<noscript><p class="vacio">JavaScript está desactivado: se muestran todas las vistas. La navegación lleva a cada sección.</p></noscript>']
    for clave, titulo, datos, color in vistas:
        consolidado = clave == "consolidado"
        series = [(titulo, datos, "#294957" if consolidado else color)]
        comparativo = serie_tiendas if consolidado else series
        evolucion = series + serie_tiendas if consolidado else series
        partes += [f'<section class="vista" id="{texto(clave)}" aria-labelledby="titulo-{texto(clave)}" style="--acento:{color}">',
                   '<div class="vista-cabecera"><div><p class="eyebrow">TU NEGOCIO, EN PERSPECTIVA</p>'
                   f'<h1 id="titulo-{texto(clave)}" tabindex="-1">{titulo}<span class="semana">{etiqueta}</span></h1>'
                   f'<p>{"Una visión conjunta de las tres tiendas." if consolidado else "El pulso de tu tienda, día a día."} '
                   f'{texto(dia(p["inicio"]))} — {texto(dia(p["fin"]))}.</p></div>'
                   '<div class="selector"><label>Evolución y comparación diaria<select aria-label="Métrica de gráficos diarios">'
                   '<option value="ventas_cop">Ventas · COP</option><option value="unidades">Unidades</option>'
                   '<option value="transacciones">Transacciones</option></select></label></div></div>',
                   indicadores(datos["resumen"]), vendedores_tarjetas(tiendas if consolidado else {clave: datos}), pulso(datos),
                   '<div class="grid-principal">', panel_grafico("Evolución de la semana", "Activa o desactiva líneas desde la leyenda. Consulta los valores con cursor o teclado.", evolucion, controles_series=consolidado),
                   dona(resultado, clave), '</div>', tops(datos), evolucion_vendedores(datos, colores_vendedores), participacion_vendedores(datos, colores_vendedores), '<div class="grid-igual">',
                   panel_grafico("Tiendas, día a día" if consolidado else "Comparación de días", "Comparación diaria en la métrica seleccionada", comparativo, True),
                   ranking_diario(datos), '</div><div class="grid-igual">',
                   comparaciones(resultado, clave), '<article class="panel lectura"><span class="eyebrow">LECTURA DEL PERIODO</span><h3>Del dato a la decisión</h3>']
        productos = {v["producto_id"]: v["nombre"] for v in datos["por_producto"]}
        orden = datos["ranking_productos_por_unidades"]
        if orden:
            maximo = max(Decimal(v["unidades"]) for v in datos["por_producto"])
            lideres = [f'{v["nombre"]} ({v["producto_id"]})' for v in datos["por_producto"] if Decimal(v["unidades"]) == maximo]
            partes.append(f'<p><strong>Productos líderes por unidades:</strong> {texto("; ".join(lideres))} · {numero(maximo)} unidades cada uno.</p>')
        if consolidado:
            lideres = [nombres[k] + f' ({k})' for k in resultado["hallazgos"]["tiendas_mayores_ventas"]]
            partes.append(f'<p><strong>Mayor venta semanal:</strong> {texto("; ".join(lideres) or "Sin ventas registradas")}.</p>')
            compartidos = resultado["hallazgos"]["productos_en_varias_tiendas"]
            partes.append(f'<p><strong>Productos presentes en varias tiendas:</strong> {texto("; ".join(productos[k]+" ("+k+")" for k in compartidos) or "Ninguno con ventas registradas")}.</p>')
        else:
            partes.append(f'<p><strong>Peso de la tienda:</strong> {numero(datos["participacion_ventas_pct"],4)} % de las ventas consolidadas.</p>')
        partes += ['<p class="nota">Las variaciones describen días de esta semana. No hay datos de semanas anteriores para comparar periodos semanales ni inferir una tendencia histórica. Se conservan los empates.</p></article></div>',
                   '<details class="panel consulta"><summary>Explorar datos detallados <span>Productos, vendedores y variaciones diarias ↗</span></summary>',
                   comparativo_tabla(resultado) + hallazgos_detallados(resultado) if consolidado else '',
                   cambios_diarios(datos, titulo), detalle(datos, "Consolidado" if consolidado else datos["nombre"]), '</details></section>']
    huella = hashlib.sha256()
    for ruta in (Path(__file__), Path(__file__).with_name("dashboard.css"), Path(__file__).with_name("dashboard.js")):
        huella.update(ruta.name.encode()); huella.update(ruta.read_bytes())
    # Trazabilidad técnica sin incluirla en el contenido comercial visible.
    partes[0] = partes[0].replace('</head>',
        f'<meta name="ventas-json-sha256" content="{texto(json_sha256)}">'
        f'<meta name="ventas-procesamiento-sha256" content="{texto(resultado["codigo_sha256"])}">'
        f'<meta name="ventas-generador-sha256" content="{huella.hexdigest()}"></head>')
    excluidas = sum(f.get("fuera_periodo", 0) for f in resultado.get("calidad", {}).get("fuentes", []))
    partes += ['<footer><p class="nota">Los días sin registros se representan con ceros; esto no acredita que la entrega esté completa.</p>',
               f'<p class="nota">Filas excluidas por fechas ajenas al periodo: {excluidas}.</p>',
               '<p class="pie">VENTAS / Informe semanal &nbsp; · &nbsp; COP &nbsp; · &nbsp; Disponible sin conexión</p></footer></main>',
               '<div id="tooltip" class="tooltip" role="tooltip" hidden></div>', f'<script>{SCRIPT}</script></body></html>']
    return "\n".join(partes) + "\n"


def guardar_html(ruta_json, directorio):
    """Publica el HTML completo con reemplazo atómico; conserva el anterior al fallar."""
    contenido = Path(ruta_json).read_bytes()
    resultado = json.loads(contenido)
    html = renderizar(resultado, hashlib.sha256(contenido).hexdigest())
    p = resultado["periodo"]
    nombre = f'reporte_ventas_{int(p["anio"])}_semana_{int(p["semana"]):02d}.html'
    directorio = Path(directorio)
    directorio.mkdir(parents=True, exist_ok=True)
    temporal = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directorio,
                                         prefix=".reporte-", suffix=".tmp", delete=False) as archivo:
            temporal = Path(archivo.name)
            archivo.write(html)
            archivo.flush()
            os.fsync(archivo.fileno())
        destino = directorio / nombre
        os.replace(temporal, destino)
        return destino
    finally:
        if temporal is not None:
            temporal.unlink(missing_ok=True)
