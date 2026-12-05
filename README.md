# FlujoVentasSemanal

Proyecto educativo para automatizar el procesamiento semanal de ventas de tres tiendas y generar un reporte HTML con resultados individuales y consolidados, utilizando Python, Google Drive, Docker y GitHub Actions.

Para ejecutar el flujo completo en local:

```bash
.venv/bin/python ejecutar_flujo.py --entrada ../ventas --anio 2026 --semana 28 --salida reportes
```

Para construir y ejecutar con Docker desde esta carpeta (Linux, con Docker activo y acceso al motor):

```bash
docker build -t flujo-ventas:local .
mkdir -p reportes-docker
docker run --rm --read-only --network none --user "$(id -u):$(id -g)" \
  --mount "type=bind,src=$(realpath ../ventas),dst=/datos,readonly" \
  --mount "type=bind,src=$(realpath reportes-docker),dst=/salida" \
  flujo-ventas:local --entrada /datos --anio 2026 --semana 28 --salida /salida
```

El contenedor deja un JSON y un HTML en la carpeta de salida. No incorpora ventas ni credenciales a la imagen. Cambia el año, la semana y las rutas para otro periodo. Si ocurre un error al generar el HTML, el JSON puede haberse actualizado; el HTML anterior se conserva y el comando termina con error.

Para comparar ambos resultados en carpetas temporales sin reemplazar el reporte existente:

```bash
bash scripts/validar_docker.sh ../ventas 2026 28
```
