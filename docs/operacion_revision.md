# Operación de la cola de revisión

El worker no promociona automáticamente nuevas reglas generadas por Gemini al maestro. Las propuestas se almacenan en la tabla ya utilizada por el proyecto, `pipeline_estado`, mediante su columna JSON `payload`.

## Claves de estado

| Clave | Contenido | Comportamiento |
|---|---|---|
| `propuestas_normalizacion` | Sugerencias de marca/categoría, origen, destino, confianza, evidencia y motivo. | Hasta 2.000 elementos; deduplica por tipo + origen + destino. |
| `propuestas_scraper` | Código Python sugerido por Gemini, tienda, archivo y diagnóstico. | Hasta 20 elementos. No se escribe en `scrapers_codigo`. |
| `propuestas_autoreparacion` | Archivo identificado, diagnóstico, modelo, traceback y código completo propuesto. | Hasta 20 elementos. No modifica el archivo en ejecución. |

## Revisión de marca/categoría

1. Abrir Supabase del proyecto Scrapers y consultar `pipeline_estado`.
2. Filtrar por `clave = propuestas_normalizacion`.
3. Revisar cada elemento junto con el producto original y la evidencia. La confianza es auto-reportada por Gemini y **no está calibrada** hasta evaluar un dataset etiquetado.
4. Aprobar solo decisiones correctas. Las marcas aprobadas deben incorporarse a `mapeo_marcas` con `accion = VALIDA`; las categorías deben incorporarse a `mapeo_categorias` con `estado = mapeado`, respetando la restricción única de los tres niveles crudos.
5. Mantener las propuestas rechazadas como rechazadas o archivarlas según el proceso operativo acordado. No copiar el lote completo al maestro.

El worker no realiza este paso de aprobación. Se deja deliberadamente fuera de la ruta automática para evitar que el modelo se convierta en juez de sus propias propuestas.

## Revisión de código

Para `propuestas_scraper` y `propuestas_autoreparacion`:

1. Descargar el código propuesto y compararlo con la versión actualmente desplegada.
2. Revisar manualmente seguridad, selectores, paginación, tratamiento de errores y contrato de salida.
3. Ejecutar pruebas unitarias y de integración en un entorno aislado, sin secretos productivos.
4. Crear un Pull Request con el cambio y obtener aprobación.
5. Desplegar solo después de pasar CI y pruebas de integración.

No ejecutar directamente código almacenado en `pipeline_estado`.

## Limitaciones que requieren trabajo sobre el esquema real

El repositorio no contiene la definición SQL de `productos`, índices, RLS ni la función `aplicar_auditoria_lote`. Por eso esta rama implementa serialización de ejecuciones de GitHub Actions y evita procesar EAN duplicados dentro del lote actual, pero **no puede garantizar exclusión mutua frente a otros workers o procesos externos**.

Para esa garantía falta implementar y desplegar un claim/lease atómico en Supabase sobre la clave primaria real de `productos`, y modificar la RPC para actualizar por esa clave primaria (no solo por EAN). No se agregó una migración especulativa porque el tipo/nombre de la PK y el SQL actual no están versionados en este repositorio.
