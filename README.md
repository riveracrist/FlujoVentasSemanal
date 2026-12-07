# FlujoVentasSemanal

Automatiza el procesamiento semanal de ventas de tres tiendas. A partir de archivos Excel (`.xlsx`) almacenados en Google Drive, valida y analiza los datos, y publica en Drive un reporte HTML con resultados consolidados y por tienda.

## Arquitectura

```mermaid
flowchart LR
    DriveIn["Google Drive<br/>Tres archivos .xlsx"] --> Actions["GitHub Actions<br/>Ejecución semanal o manual"]
    Actions --> Docker["Docker en runner temporal"]
    Docker --> Python["Python<br/>Validación y análisis"]
    Python --> HTML["Reporte HTML<br/>Consolidado y por tienda"]
    HTML --> DriveOut["Google Drive<br/>Carpeta de la semana"]
```

GitHub Actions coordina el flujo y Docker proporciona un entorno reproducible para el procesamiento. El reporte se guarda en la carpeta semanal correspondiente de Drive.
