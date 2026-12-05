import argparse
import sys

from .modelo import ErrorDatos, Periodo
from .proceso import guardar, procesar


def main(argv=None):
    parser = argparse.ArgumentParser(description="Valida tres Excel de ventas y genera métricas JSON locales.")
    parser.add_argument("--entrada", required=True, help="Carpeta con Ventas semana N tienda id1.xlsx (también id2, id3).")
    parser.add_argument("--anio", required=True, type=int, help="Año ISO de la semana; puede incluir fechas del año calendario anterior o siguiente.")
    parser.add_argument("--semana", required=True, type=int, help="Semana ISO de lunes a domingo; semana 1 contiene el primer jueves del año.")
    parser.add_argument("--salida", default="reportes", help="Directorio JSON (por defecto: reportes).")
    args = parser.parse_args(argv)
    try:
        periodo = Periodo.crear(args.anio, args.semana)
        resultado = procesar(args.entrada, periodo)
        destino = guardar(resultado, args.salida)
    except (ErrorDatos, OSError) as exc:
        print(f"ERROR: {exc}\nNo se generó ni reemplazó el resultado del periodo.", file=sys.stderr)
        return 2
    print(f"Periodo ISO {periodo.anio}-W{periodo.semana:02d}: {periodo.inicio} a {periodo.fin} · America/Bogota")
    for fuente in resultado["calidad"]["fuentes"]:
        print(f"{fuente['tienda_id']}: {fuente['filas_incluidas']} líneas incluidas; "
              f"{fuente['filas_vacias']} vacías; {fuente['fuera_periodo']} fuera del periodo.")
    for tienda in resultado["tiendas"].values():
        if not tienda["resumen"]["lineas"]:
            print(f"AVISO: {tienda['nombre']} no tiene ventas en el periodo.")
    resumen = resultado["consolidado"]["resumen"]
    print(f"Consolidado: {resumen['transacciones']} transacciones; {resumen['unidades']} unidades; "
          f"{resumen['ventas_cop']} COP.\nResultado: {destino}")
    return 0
