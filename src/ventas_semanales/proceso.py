"""Orquestación local y escritura atómica; no genera HTML ni usa Drive."""

import hashlib
import json
import os
import tempfile
from decimal import localcontext
from pathlib import Path

from .lectura import leer_ventas
from .metricas import calcular
from .modelo import CONVENCION


def procesar(entrada, periodo):
    ventas, calidad = leer_ventas(Path(entrada), periodo)
    with localcontext() as contexto:
        contexto.prec = 80
        resultados = calcular(ventas, periodo)
    huella = hashlib.sha256()
    for ruta in sorted(Path(__file__).parent.glob("*.py")):
        huella.update(ruta.name.encode())
        huella.update(ruta.read_bytes())
    return {"version_esquema": 1, "codigo_sha256": huella.hexdigest(),
            "periodo": {"anio": periodo.anio, "semana": periodo.semana,
                        "inicio": periodo.inicio.isoformat(), "fin": periodo.fin.isoformat(),
                        "zona_horaria": "America/Bogota", "convencion": CONVENCION},
            "moneda": "COP", "calidad": calidad,
            "notas": ["Importes y unidades son cadenas decimales exactas; promedios a 2 decimales y porcentajes a 4.",
                      "Sin denominador, ticket promedio y participación son null.",
                      "Se validan todas las filas no vacías antes de excluir fechas ajenas al periodo.",
                      "Los días sin registros se representan con ceros; esto no acredita que la entrega esté completa.",
                      "Las fórmulas se leen de sus resultados guardados; no se evalúan ni corrigen.",
                      "Sin categorías; el menor volumen comprende solo productos con ventas registradas.",
                      "No se infieren causas comerciales a partir de una sola semana."],
            **resultados}


def guardar(resultado, directorio):
    directorio = Path(directorio)
    periodo = resultado["periodo"]
    nombre = f"resultados_ventas_{periodo['anio']}_semana_{periodo['semana']:02d}.json"
    contenido = json.dumps(resultado, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    directorio.mkdir(parents=True, exist_ok=True)
    temporal = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=directorio,
                                         prefix=".ventas-", suffix=".tmp", delete=False) as archivo:
            temporal = Path(archivo.name)
            archivo.write(contenido)
            archivo.flush()
            os.fsync(archivo.fileno())
        destino = directorio / nombre
        os.replace(temporal, destino)
        return destino
    finally:
        if temporal is not None:
            temporal.unlink(missing_ok=True)
