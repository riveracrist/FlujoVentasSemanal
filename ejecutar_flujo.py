"""Ejecuta los dos comandos locales existentes: procesamiento y reporte HTML."""

import argparse
import sys
from pathlib import Path

import generar_reporte
import procesar_ventas


def main(argv=None):
    parser = argparse.ArgumentParser(description="Procesa los Excel y genera el JSON y el HTML semanal.")
    parser.add_argument("--entrada", required=True, help="Directorio con los tres Excel.")
    parser.add_argument("--anio", required=True, type=int, help="Año ISO, no necesariamente el año calendario de cada venta.")
    parser.add_argument("--semana", required=True, type=int, help="Semana ISO de lunes a domingo; semana 1 contiene el primer jueves del año.")
    parser.add_argument("--salida", default="reportes", help="Directorio de JSON y HTML.")
    args = parser.parse_args(argv)
    codigo = procesar_ventas.main([
        "--entrada", args.entrada, "--anio", str(args.anio),
        "--semana", str(args.semana), "--salida", args.salida,
    ])
    if codigo:
        return codigo
    resultado = Path(args.salida) / f"resultados_ventas_{args.anio}_semana_{args.semana:02d}.json"
    return generar_reporte.main(["--resultado", str(resultado), "--salida", args.salida])


if __name__ == "__main__":
    sys.exit(main())
