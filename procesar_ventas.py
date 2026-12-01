"""Entrada local: python procesar_ventas.py --help (Python 3.11 o posterior)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from ventas_semanales.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
