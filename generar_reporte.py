"""Genera el reporte HTML local desde el JSON producido por procesar_ventas.py."""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from ventas_semanales.reporte import guardar_html


def main(argv=None):
    parser = argparse.ArgumentParser(description="Genera un HTML autónomo desde las métricas JSON validadas.")
    parser.add_argument("--resultado", required=True, help="JSON semanal generado por procesar_ventas.py.")
    parser.add_argument("--salida", default="reportes", help="Directorio del HTML (por defecto: reportes).")
    args = parser.parse_args(argv)
    try:
        destino = guardar_html(args.resultado, args.salida)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"ERROR: no se pudo generar el reporte: {exc}\nNo se reemplazó el HTML anterior.", file=sys.stderr)
        return 2
    print(f"Reporte: {destino}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
