FROM python:3.14-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --no-cache-dir -r requirements.txt \
    && mkdir -p /datos /salida \
    && chown 10001:10001 /salida

COPY procesar_ventas.py generar_reporte.py ejecutar_flujo.py ./
COPY src/ventas_semanales/ ./src/ventas_semanales/

USER 10001:10001
ENTRYPOINT ["python", "/app/ejecutar_flujo.py"]
