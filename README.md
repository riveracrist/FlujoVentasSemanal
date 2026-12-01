# FlujoVentasSemanal

Repositorio flujo de reporte de ventas semanales, Google Drive, GitHub Actions, Docker.

Proyecto educativo para transformar los archivos semanales de tres tiendas en un reporte HTML con análisis individual y consolidado.

## Estado

El contrato inicial de datos está acordado. La etapa 01, preparación del repositorio, está en curso. Todavía no están implementados el procesamiento Python, el reporte analítico, Docker ni los workflows.

## Documentación

- [Arquitectura del flujo](arquitectura_flujo_ventas.html).
- [Roadmap de construcción y criterios de avance](roadmap_construccion_flujo_ventas.html).

Los documentos HTML se pueden abrir directamente en el navegador. El contrato de datos y la bitácora de trabajo se mantienen en el espacio de trabajo mientras se confirma qué información puede publicarse.

## Arquitectura

Google Drive conserva las entradas y el reporte final. GitHub Actions descargará las entradas, construirá y ejecutará Docker en un runner hospedado y cargará el HTML en la carpeta del periodo. Python realizará la validación, el análisis y la generación del reporte. La imagen se construirá y ejecutará en el mismo runner temporal.

Las entradas locales son Excel; las fuentes remotas indicadas son Google Sheets. La exportación desde Drive se resolverá durante la integración, después de validar el procesamiento local.

## Estructura de desarrollo prevista

| Ruta | Responsabilidad | Estado |
|---|---|---|
| `src/ventas_semanales/` | Lectura, validación, transformación y métricas | Pendiente: etapa 02 |
| `tests/` | Validaciones del procesamiento y reconciliación | Pendiente: etapa 02 |
| `templates/` | Presentación HTML | Pendiente: etapa 03 |
| `Dockerfile` | Entorno reproducible | Pendiente: etapa 04 |
| `.github/workflows/` | CI y ejecución del lote | Pendiente: etapas 06–08 |
| `ventas/` | Entradas locales | Excluida de Git |
| `reportes/` | Salidas locales | Excluida de Git |

## Trabajo con Git

La rama principal existente es `main`. Los cambios se prepararán en ramas de trabajo y se revisarán mediante pull requests antes de integrarlos. Las validaciones automáticas se incorporarán en la etapa 06; aún no existen checks ni protección de ramas configurados por este proyecto.

No versionar archivos de ventas, reportes con datos ni credenciales. `.gitignore` excluye entradas, salidas, archivos de entorno, credenciales conocidas, cachés y temporales. Revisar los archivos seleccionados antes de cada commit: las exclusiones no afectan archivos que ya estén versionados.

Cada etapa debe cumplir su criterio de salida antes de comenzar la siguiente. No existe todavía un comando para ejecutar el pipeline.
