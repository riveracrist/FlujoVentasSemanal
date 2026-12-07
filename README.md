# FlujoVentasSemanal

> Convierte las ventas semanales de tres tiendas en un reporte HTML claro y consultable.

## Problema que resuelve

Reunir y revisar manualmente las ventas de varias tiendas toma tiempo y dificulta comparar sus resultados. Este flujo automatiza la validación y el análisis de los archivos para producir un informe semanal consistente.

## Qué hace

Recibe tres archivos Excel (`.xlsx`) desde Google Drive, procesa sus datos y genera un reporte HTML con resultados consolidados y un desglose por tienda. El flujo puede ejecutarse automáticamente cada semana o iniciarse manualmente para un periodo específico.

**Entrada:** tres archivos `.xlsx` semanales en Google Drive.

**Salida:** un reporte HTML guardado en la carpeta semanal correspondiente de Drive.

## Tecnologías

`Python` · `Docker` · `GitHub Actions` · `Google Drive`

## Arquitectura

```mermaid
flowchart LR
    DriveIn["Google Drive<br/>Tres archivos .xlsx"] --> Actions["GitHub Actions<br/>Ejecución semanal o manual"]
    Actions --> Runner["Runner temporal"]
    Runner --> Docker["Docker"]
    Docker --> Python["Python<br/>Validación y análisis"]
    Python --> HTML["Reporte HTML<br/>Consolidado y por tienda"]
    HTML --> DriveOut["Google Drive<br/>Carpeta de la semana"]
```

GitHub Actions coordina la ejecución y Docker contiene el entorno de procesamiento. El reporte final queda junto a los archivos de su periodo en Google Drive.
