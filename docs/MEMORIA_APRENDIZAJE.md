# Memoria de aprendizaje observacional

El auditor guarda observaciones compartidas en `pipeline_estado`, bajo la clave
`auditor_memoria_aprendizaje_v1`. No requiere crear tablas ni modificar el
esquema existente.

## Qué registra

- Dominio de origen (host, sin ruta, query string ni credenciales).
- Campo observado: marca, cat1 o cat2.
- Valor de origen y valor producido por el pipeline.
- Cantidad de apariciones, primera/última observación y hasta tres ejemplos.
- Estado explícito `observado_no_verificado`.

Las firmas se deduplican por dominio, campo, valor de origen y resultado. La
memoria se limita a 5.000 firmas y no guarda EAN, nombre de producto ni URL
completa. El JSON local `auditor_memoria_aprendizaje.json` es un respaldo del
runner; Supabase es el almacenamiento compartido.

## Interpretación y gobernanza

Una observación **no demuestra que la normalización sea correcta**. El pipeline
actual no expone evidencia/calibración suficiente para atribuir confianza por
decisión, por lo que el módulo no inventa scores ni convierte resultados en
reglas maestras. Tampoco modifica scrapers, `mapeo_marcas`,
`mapeo_categorias` ni código remoto.

La promoción futura de una observación a regla debe requerir evaluación contra
casos etiquetados o revisión humana. Las propuestas y las reglas aprobadas
deben permanecer separadas.

## Configuración

- `AUDITOR_ENABLE_LEARNING=true`: habilita el registro observacional.
- `AUDITOR_DRY_RUN=true` o `AUDITOR_ALLOW_WRITES=false`: bloquea todas las
  escrituras, incluida la memoria.
- La ejecución necesita los Secrets existentes
  `SUPABASE_SCRAPERS_URL` y `SUPABASE_SCRAPERS_KEY`, con permiso de upsert
  sobre `pipeline_estado`.

El workflow operativo habilita el registro observacional en las corridas reales.
El modo dry-run no persiste nada. Si Supabase no confirma el upsert, se emite
una advertencia y se conserva un respaldo local dentro del runner; ese respaldo
no es compartido ni debe confundirse con persistencia cloud.

## Concurrencia y límites

El workflow serializa las ejecuciones del auditor para reducir pérdidas por
lectura-modificación-escritura concurrente sobre el JSON almacenado en
`pipeline_estado`. Esto no sustituye una operación SQL atómica si otros
sistemas escriben simultáneamente la misma clave. La memoria es acotada y
agregada; no constituye un registro transaccional por producto.

## Informe de calidad (solo lectura)

Para inspeccionar recurrencia y contradicciones sin modificar datos:

```bash
python -m auditor.reporte_memoria
python -m auditor.reporte_memoria --min-apariciones 10
python -m auditor.reporte_memoria --formato json --salida memoria-reporte.json
```

El informe resume eventos por dominio y campo, cuenta apariciones, detecta
orígenes asociados a más de un resultado y separa candidatos para revisión
humana de observaciones que requieren revisión. El umbral predeterminado es
cinco apariciones. No consulta el catálogo maestro, no escribe en Supabase y
no promueve reglas. Si no puede leer la clave compartida, falla explícitamente
en lugar de presentar el respaldo local como si fuera la memoria cloud.

Un candidato es únicamente una observación recurrente sin conflicto mecánico
detectado; **no equivale a una normalización validada ni a una regla aprobada**.
