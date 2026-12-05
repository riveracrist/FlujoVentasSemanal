"""Indicadores deterministas; dinero y razones se serializan como decimales."""

from collections import defaultdict
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext

from .modelo import TIENDAS


def decimal_texto(valor):
    texto = format(valor, "f")
    return texto.rstrip("0").rstrip(".") if "." in texto else texto


def razon(numerador, denominador, porcentaje=False):
    if not denominador:
        return None
    with localcontext() as contexto:
        contexto.prec = 80
        valor = numerador / denominador * (100 if porcentaje else 1)
        return format(valor.quantize(Decimal("0.0001") if porcentaje else Decimal("0.01"),
                                    rounding=ROUND_HALF_UP), "f")


def resumen(ventas):
    with localcontext() as contexto:
        contexto.prec = 80
        total = sum((v.total for v in ventas), Decimal(0))
        unidades = sum((v.cantidad for v in ventas), Decimal(0))
    transacciones = len({v.transaccion for v in ventas})
    return {"ventas_cop": decimal_texto(total), "unidades": decimal_texto(unidades),
            "transacciones": transacciones, "lineas": len(ventas),
            "ticket_promedio_cop": razon(total, Decimal(transacciones))}


def detalle(ventas, periodo):
    total = Decimal(resumen(ventas)["ventas_cop"])
    diarios = defaultdict(list)
    productos, vendedores = defaultdict(list), defaultdict(list)
    for v in ventas:
        diarios[v.fecha.date()].append(v)
        productos[v.producto_id].append(v)
        vendedores[v.vendedor].append(v)
    por_producto = []
    for clave, filas in sorted(productos.items()):
        valores = resumen(filas)
        por_producto.append({"producto_id": clave, "nombre": filas[0].producto, **valores,
                             "participacion_ventas_pct": razon(Decimal(valores["ventas_cop"]), total, True),
                             "tiendas": sorted({v.tienda for v in filas})})
    por_vendedor = []
    for clave, filas in sorted(vendedores.items()):
        valores = resumen(filas)
        por_vendedor.append({"vendedor_id": clave, "tienda_id": filas[0].tienda, **valores,
                             "participacion_ventas_pct": razon(Decimal(valores["ventas_cop"]), total, True),
                             "por_dia": [{"fecha": (periodo.inicio + timedelta(days=i)).isoformat(),
                                          **resumen([v for v in filas if v.fecha.date() == periodo.inicio + timedelta(days=i)])}
                                         for i in range(7)]})
    ranking = sorted(por_producto, key=lambda p: (-Decimal(p["unidades"]), -Decimal(p["ventas_cop"]), p["producto_id"]))
    menor = sorted(por_producto, key=lambda p: (Decimal(p["unidades"]), Decimal(p["ventas_cop"]), p["producto_id"]))
    return {"resumen": resumen(ventas),
            "por_dia": [{"fecha": (periodo.inicio + timedelta(days=i)).isoformat(),
                         **resumen(diarios[periodo.inicio + timedelta(days=i)])} for i in range(7)],
            "por_producto": por_producto, "por_vendedor": por_vendedor,
            "ranking_productos_por_unidades": [p["producto_id"] for p in ranking],
            "productos_menor_volumen": [p["producto_id"] for p in menor]}


def calcular(ventas, periodo):
    consolidado = detalle(ventas, periodo)
    total = Decimal(consolidado["resumen"]["ventas_cop"])
    tiendas = {}
    for clave, nombre in TIENDAS.items():
        valores = detalle([v for v in ventas if v.tienda == clave], periodo)
        tiendas[clave] = {"nombre": nombre, **valores,
                          "participacion_ventas_pct": razon(Decimal(valores["resumen"]["ventas_cop"]), total, True)}
    # Se preservan todos los empates; los días sin ventas también participan.
    def extremos(filas, campo, maximo=True):
        if not filas:
            return []
        objetivo = (max if maximo else min)(Decimal(f[campo]) for f in filas)
        return [f for f in filas if Decimal(f[campo]) == objetivo]

    comparativo = [{"tienda_id": k, **t["resumen"], "participacion_ventas_pct": t["participacion_ventas_pct"]}
                   for k, t in tiendas.items()]
    hallazgos = {
        "tiendas_mayores_ventas": [t["tienda_id"] for t in extremos(comparativo, "ventas_cop")],
        "tiendas_mas_unidades": [t["tienda_id"] for t in extremos(comparativo, "unidades")],
        "dias_mayores_ventas": [d["fecha"] for d in extremos(consolidado["por_dia"], "ventas_cop")],
        "dias_menores_ventas": [d["fecha"] for d in extremos(consolidado["por_dia"], "ventas_cop", False)],
        "vendedores_mayores_ventas": [v["vendedor_id"] for v in extremos(consolidado["por_vendedor"], "ventas_cop")],
        "productos_mayores_ventas": [p["producto_id"] for p in extremos(consolidado["por_producto"], "ventas_cop")],
        "productos_mas_unidades": [p["producto_id"] for p in extremos(consolidado["por_producto"], "unidades")],
        "productos_en_varias_tiendas": [p["producto_id"] for p in consolidado["por_producto"] if len(p["tiendas"]) > 1],
    }
    if not ventas:
        hallazgos = {clave: [] for clave in hallazgos}
    return {"consolidado": consolidado, "tiendas": tiendas, "comparativo_tiendas": comparativo,
            "hallazgos": hallazgos}
