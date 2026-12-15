# Auditor y Normalizador Cloud

Auditor automático de productos provenientes de scrapers. Lee productos pendientes desde Supabase, normaliza marcas y categorías, extrae presentación/unidad, guarda los resultados y mantiene reglas evolutivas para mejorar los scrapers.

> **Estado:** esta rama contiene cambios de código, pruebas, CI y la migración `supabase/migrations/20261215_auditoria_queue_v2.sql`. La migración todavía debe aplicarse en Supabase Scrapers antes de fusionar o habilitar el worker. Las políticas RLS, la estructura real de producción y los Secrets no se pueden verificar desde el repositorio.

## 1. Qué hace el sistema

El proceso se ejecuta como un worker de GitHub Actions. No expone una API web ni implementa autenticación de usuarios. Su función es procesar una cola de productos con \`auditado = false\` en una base Supabase de scrapers y completar campos normalizados.

Responsabilidades principales:

- Normalizar marcas usando un diccionario maestro y Gemini cuando no hay una regla conocida.
- Normalizar categorías contra un catálogo maestro de rubros y subcategorías.
- Extraer presentación y unidad del nombre del producto mediante expresiones regulares.
- Guardar la auditoría en lote mediante una función RPC de Supabase.
- Guardar propuestas de normalización y de código generadas por IA en estado `pendiente_revision`; no promoverlas automáticamente al catálogo maestro ni a los scrapers activos.
- Enviar un resumen de ejecución a Telegram cuando está configurado.

## 2. Arquitectura y componentes

| Componente | Responsabilidad |
|---|---|
| \`.github/workflows/auditor_cloud.yml\` | Programa la ejecución cada 25 minutos, serializa corridas, inyecta Secrets, ejecuta el worker y persiste memoria; las propuestas de autoreparación se abren como PR solo después de compilación y tests. |
| \`main_auditor.py\` | Orquesta la corrida, carga reglas, procesa lotes, arma el payload final, guarda resultados y envía el resumen. |
| \`core/config.py\` | Lee variables de entorno y, para desarrollo local, carga el archivo \`.env\`. Define modelos Gemini, tamaños de lote y catálogos de valores basura. |
| \`core/supabase_dual.py\` | Mantiene dos clientes Supabase, reclama productos con lease, actualiza por ID + token de claim, pone casos inciertos en revisión y guarda propuestas pendientes en `pipeline_estado`. |
| \`core/gemini_client.py\` | Crea clientes Gemini con API keys, rota claves/modelos, aplica cooldown ante cuotas, cachea respuestas temporalmente y registra uso de tokens. |
| \`auditor/saneador_marcas.py\` | Resuelve marcas aprobadas, evalúa salidas de Gemini con umbral de confianza y extrae evidencia desde JSON-LD/meta cuando existe; los resultados no concluyentes quedan sin clasificar. |
| \`auditor/normalizador_categorias.py\` | Usa claves jerárquicas raw_cat1/raw_cat2/raw_cat3, rechaza colisiones, valida subcategorías contra el árbol aprobado, aplica confianza mínima y descarga breadcrumbs con límites anti-SSRF. |
| \`auditor/extractor_unidad.py\` | Extrae presentación y unidad mediante regex. También contiene un validador GS1/EAN, que actualmente no está conectado al flujo principal. |
| \`auditor/evolucion_memoria.py\` | Analiza métricas por tienda, mantiene reglas preventivas deterministas y guarda propuestas de código/reglas sugeridas por Gemini para revisión humana. |
| \`core/autoreparador.py\` | Genera una propuesta JSON de parche con hashes base/propuesto; no modifica el código que está ejecutándose. Un workflow la aplica en un checkout temporal, ejecuta tests y abre PR si pasan. |

### Recorrido de una corrida

1. GitHub Actions inicia el workflow por cron o por ejecución manual. El job usa Ubuntu, Python 3.11 y las dependencias de \`requirements.txt\`.
2. El worker carga las reglas de categorías desde \`mapeo_categorias\`, las marcas desde \`mapeo_marcas\` y, si está configurada, una tabla de catálogo adicional.
3. Reclama hasta `FILAS_POR_RONDA` filas mediante `claim_productos_auditoria`, con `FOR UPDATE SKIP LOCKED`, token de claim y vencimiento del lease. La clave `id` identifica cada fila.
4. **Marcas:** aplica el diccionario maestro aprobado; solicita veredictos estructurados con confianza; para valores ruidosos extrae evidencia desde JSON-LD/meta/itemprop y combina esa evidencia con el nombre. No usa la URL como si fuera evidencia de marca.
5. **Categorías:** aplica reglas de tres niveles cuando existen; si falta raw_cat3 solo usa raw_cat1/raw_cat2 cuando todas sus variantes tienen el mismo destino. Gemini solo puede proponer subcategorías existentes, con confianza mínima; los resultados ambiguos quedan sin mapear.
6. **Presentación/unidad:** ejecuta la extracción determinista sobre el nombre del producto.
7. Arma un payload por ID de fila y llama a la RPC `aplicar_auditoria_lote_v2` en bloques de 300. La RPC exige que el token de claim coincida y devuelve la cantidad realmente actualizada.
8. Los productos sin marca/categoría validada pasan a `audit_status = review`. Las reglas y parches sugeridos por IA se guardan como propuestas pendientes en `pipeline_estado`; no reemplazan reglas ni código activos.
9. Al terminar, envía un mensaje a Telegram si están configurados el token y el chat.
10. Si cambian los archivos de memoria, el workflow los sincroniza al repositorio. El grupo concurrency evita corridas del mismo worker simultáneas.

### Tamaños y tiempos configurados

- Frecuencia programada: cada 25 minutos.
- Límite del job de GitHub Actions: 30 minutos.
- Duración de procesamiento por defecto: 13 minutos, reservando aproximadamente 65 segundos para el cierre.
- Productos reclamados por ronda: 1.200 por defecto; el RPC limita cada claim a 2.000.
- Actualización Supabase: lotes de 300.
- Gemini: timeout HTTP del SDK de 55 segundos por solicitud; la caché distingue prompt, esquema JSON, modelo y configuración.
- Modelos configurados: \`gemini-3.5-flash-lite\` y \`gemini-3.1-flash-lite\`. Ambos identificadores figuran en la documentación de modelos de Gemini consultada para esta revisión. Ver [Modelos de Gemini](https://ai.google.dev/gemini-api/docs/models).

## 3. Autenticación, credenciales y tokens

### No hay autenticación de usuarios

El repositorio es un worker backend. No se encontraron endpoints de login, contraseñas, sesiones de usuario, middleware JWT, OAuth, refresh tokens ni autorización por usuario. La identidad que actúa es la del proceso automatizado mediante credenciales de servicio.

### GitHub Actions

El workflow declara `contents: write` para sincronizar la memoria evolutiva y crear ramas/PRs de autoreparación; también usa `pull-requests: write`. `actions/checkout` persiste temporalmente las credenciales de `GITHUB_TOKEN` para el commit/push de memoria y la acción las limpia al finalizar. El código Python no lee ni imprime ese token.

No se observa un Personal Access Token hardcodeado en el repositorio. Conviene conservar permisos mínimos y evitar ampliar el permiso del workflow si no es necesario.

### Supabase Scrapers y Supabase Maestro

Se crean dos clientes independientes con \`create_client(URL, KEY)\`:

- \`SUPABASE_SCRAPERS_URL\` + \`SUPABASE_SCRAPERS_KEY\`: productos crudos, estado del pipeline y código de scrapers.
- \`SUPABASE_MAESTRO_URL\` + \`SUPABASE_MAESTRO_KEY\`: mapeos de marcas/categorías y tabla maestra opcional.

Los clientes se cachean en variables globales del proceso. La clave se entrega al SDK de Supabase para autenticar sus operaciones. El repositorio no distingue si estas claves son publicables/anon o secret/service-role: eso depende del valor configurado en GitHub Secrets o en el entorno local. Tampoco implementa intercambio o renovación de tokens de usuario.

**Seguridad:** verificar qué tipo de clave se configuró. Si se usa una clave privilegiada/service-role, debe permanecer exclusivamente en GitHub Secrets o en un backend confiable, nunca en frontend, logs, commits ni artefactos. Aplicar mínimo privilegio, separar credenciales por proyecto y revisar RLS/permisos de las tablas y RPC. No es posible confirmar desde este repositorio si las políticas actuales son correctas.

### Gemini

\`core/gemini_client.py\` busca credenciales en estas variables:

- \`GEMINI_API_KEY\`
- \`GEMINI_API_KEY_2\`, \`GEMINI_API_KEY_3\`, etc.
- \`GEMINI_API_KEYS\`, lista opcional separada por coma, punto y coma o espacios.

Las claves se pasan a \`genai.Client(api_key=...)\`. No hay OAuth ni refresh token: son API keys estáticas provistas por el entorno. El cliente rota entre claves/modelos ante errores, aplica cooldown temporal ante respuestas 429 y cachea respuestas por 30 minutos por defecto. La caché es local al proceso y no es persistente.

### Telegram

\`TELEGRAM_TOKEN\` (o el alias local \`TELEGRAM_BOT_TOKEN\`) y \`TELEGRAM_CHAT_ID\` se usan para enviar el resumen a \`sendMessage\`. El token se inserta en la ruta de la URL de Telegram. No existe login de usuario ni refresh token.

**Control implementado:** los errores de Telegram registran solo el tipo de excepción, no el texto que podría contener la URL autenticada ni el token del bot.

### Dónde se configuran

En GitHub Actions, los valores se inyectan como variables de entorno en el step de ejecución. En desarrollo local, \`core/config.py\` carga un archivo \`.env\` ubicado en la raíz del proyecto mediante python-dotenv. El archivo \`.env\` no debe versionarse.

## 4. Variables de entorno

| Variable | Obligatoria | Uso |
|---|---:|---|
| \`SUPABASE_SCRAPERS_URL\` | Sí | URL del proyecto Supabase de scrapers. |
| \`SUPABASE_SCRAPERS_KEY\` | Sí | Clave del proyecto Supabase de scrapers. |
| \`SUPABASE_MAESTRO_URL\` | Sí | URL del proyecto Supabase maestro. |
| \`SUPABASE_MAESTRO_KEY\` | Sí | Clave del proyecto Supabase maestro. |
| \`MAESTRO_TABLA_CATALOGO\` | No | Tabla adicional del maestro desde la que se leen marcas. Debe tener columna \`marca\`. |
| \`GEMINI_API_KEY\` | Sí, salvo que haya otra clave | API key principal de Gemini. |
| \`GEMINI_API_KEY_2\` | No | Segunda clave de Gemini; el workflow actual la inyecta. |
| \`GEMINI_API_KEY_N\` | No | Claves adicionales numeradas. |
| \`GEMINI_API_KEYS\` | No | Lista alternativa de claves separadas por coma, punto y coma o espacios. |
| \`TELEGRAM_TOKEN\` | No | Token del bot. |
| \`TELEGRAM_CHAT_ID\` | No | Chat de destino. Se requiere junto con el token. |
| \`TELEGRAM_BOT_TOKEN\` | No | Alias alternativo reconocido por el código local; no está declarado en el workflow actual. |
| \`MAX_MINUTOS_CORRIDA\` | No | Duración máxima del worker; default 13. |
| `FILAS_POR_RONDA` | No | Tamaño del claim por ronda; default 1.200. |
| `GEMINI_CONFIANZA_MINIMA` | No | Umbral de confianza declarado por Gemini; default 0.85. No es una probabilidad calibrada. |
| `AUDIT_LEASE_SECONDS` | No | Vencimiento del reclamo de fila; default 2.700 segundos (45 minutos). |

Las variables \`MAX_MINUTOS_CORRIDA\` y \`FILAS_POR_RONDA\` se resuelven en el código con valores por defecto. Los modelos Gemini y el timeout se encuentran definidos como constantes en \`core/config.py\`.

## 5. Contrato esperado con Supabase

El repositorio ahora incluye una migración versionada para la cola de auditoría. Los objetos de negocio heredados siguen dependiendo del esquema existente en Supabase. A partir de las consultas, RPC y escrituras se esperan los siguientes objetos:

| Proyecto | Tabla/objeto | Campos o uso observado |
|---|---|---|
| Scrapers | `productos` | Requiere `id` único; conserva `auditado`, `ean,nombre,marca,cat1,cat2,url,tienda` y campos de salida `marca_norm,norm_cat1,norm_cat2,presentacion,unidad`. La migración agrega `audit_status,audit_claim_token,audit_claimed_at,audit_review_reason`. Si existe `cat3`, se usa como tercer nivel de origen. |
| Scrapers | RPCs de auditoría v2 | `claim_productos_auditoria`, `aplicar_auditoria_lote_v2`, `marcar_productos_revision` y `release_productos_auditoria`; definidas en la migración. Exigen permisos `service_role`. |
| Scrapers | `pipeline_estado` | Guarda `clave,payload,updated_at`; contiene memoria/sensores y propuestas IA `pendiente_revision` de marca, categoría y código de scraper. |
| Scrapers | `scrapers_codigo` | Se usa como fuente de lectura del código actual para analizar scrapers. Esta rama no escribe código generado directamente en esta tabla. |
| Maestro | \`mapeo_categorias\` | Solo lectura en este worker: lee \`raw_cat1,raw_cat2,raw_cat3,norm_cat1,norm_cat2,estado\` y filtra \`estado = mapeado\`. Las propuestas nuevas se guardan aparte. |
| Maestro | \`mapeo_marcas\` | Solo lectura en este worker: lee \`raw_marca,norm_marca,accion\`. Las marcas sugeridas por IA quedan pendientes y no se escriben aquí automáticamente. |
| Maestro | tabla definida por \`MAESTRO_TABLA_CATALOGO\` | Lee hasta 5.000 valores de la columna \`marca\`. |

Las operaciones \`upsert(on_conflict=...)\` requieren restricciones únicas/índices compatibles en la base de datos. La existencia, unicidad, seguridad y comportamiento de la RPC deben verificarse contra el SQL real.

### Despliegue obligatorio de la cola v2

Antes de fusionar esta rama o activar el worker:

1. Confirmá en el proyecto Supabase Scrapers que public.productos.id es clave primaria o tiene un índice único válido y que existen auditado, marca_norm, norm_cat1, norm_cat2, presentacion y unidad. La migración aborta si falta alguno.
2. Revisá y ejecutá supabase/migrations/20261215_auditoria_queue_v2.sql en el proyecto Scrapers, no en el proyecto Maestro. Hacelo primero en staging y tomá un backup.
3. Configurá SUPABASE_SCRAPERS_KEY con una credencial backend que tenga los permisos requeridos por las RPC. La migración concede EXECUTE a service_role; no uses esa clave en frontend ni la publiques.
4. Comprobá permisos de lectura/escritura sobre productos y pipeline_estado. El worker necesita reclamar, actualizar y poner filas en revisión.
5. Verificá que GEMINI_CONFIANZA_MINIMA=0.85 sea un umbral inicial adecuado. El campo de confianza lo declara el modelo y no equivale a una probabilidad calibrada; ajustalo únicamente después de medir precisión con ejemplos etiquetados.
6. Ejecutá CI y una corrida manual controlada antes de habilitar el cron en producción.

La migración añade los estados pending, processing, completed y review. Los claims vencen después de AUDIT_LEASE_SECONDS (2.700 segundos por defecto) y pueden recuperarse en una corrida posterior. Los productos enviados a review no se reclaman automáticamente: después de corregirlos o aprobar su clasificación, el operador debe reponerlos en pending y dejar auditado=false.

### Revisión y aprobación de sugerencias IA

Las propuestas se guardan en pipeline_estado con estado pendiente_revision; no se insertan directamente en mapeo_marcas, mapeo_categorias ni scrapers_codigo. Un responsable debe revisar evidencia, nombre, categoría y confianza. Si aprueba, incorpora la regla al proyecto Maestro en la tabla apropiada y marca la propuesta como aprobada; si la rechaza, conserva el estado rechazada. Las entradas aprobadas/rechazadas no se rebajan automáticamente a pendientes por una corrida posterior.

Los parches Python generados por autoreparación se validan contra el hash del archivo base, se aplican solo en el checkout temporal de GitHub Actions y deben superar compileall y pytest antes de generar un Pull Request. La aprobación y fusión del PR siguen siendo humanas.


## 6. Hallazgos de auditoría

Los hallazgos siguientes describen la versión de main que dio origen a esta intervención; no significan que los mismos defectos sigan presentes en esta rama. El bloque Estado de las correcciones en esta rama resume qué cambios se implementaron y qué requiere validación externa.

### Estado de las correcciones en esta rama

| Área | Cambio aplicado |
|---|---|
| Clasificación incierta | Eliminados los fallbacks inventados; la fila queda en revisión si falta marca/categoría. |
| Categorías | Se comparan tres niveles cuando existen; si falta el tercero, el prefijo solo se reutiliza cuando es inequívoco. Se detecta basura en cat1 o cat2 y se descartan colisiones. |
| Marcas | Las salidas incompletas/duplicadas no aceptan la marca cruda. Se consulta evidencia JSON-LD/meta/itemprop y se requiere umbral de confianza. |
| Gobierno de IA | Marca/categoría/código sugeridos se guardan como propuestas pendientes; no se promueven directamente al maestro o al scraper activo. |
| Seguridad web | URLs se validan contra esquemas, puertos y direcciones no públicas; redirects se revisan y las respuestas tienen límite de tamaño. La protección de red/egress sigue siendo recomendable frente a DNS rebinding. |
| Gemini | La caché diferencia el esquema de salida y la configuración; se eliminó el executor que podía esperar al hilo después del timeout. |
| Cola | Claims atómicos con SKIP LOCKED, lease, ID estable y token de claim. Guardados por lote verifican el número exacto actualizado. |
| Autoreparación | No altera el proceso en ejecución; genera propuestas con hashes y solo abre PR si compila y pasan los tests. |
| CI e higiene | Se agregaron tests, workflow CI, .gitignore, .env.example y se quitaron archivos .pyc versionados. |

Los siguientes hallazgos son del código original, no una afirmación sobre el estado de los datos ya almacenados.

### Alta prioridad

#### AUD-01 — El fallback de categorías puede contaminar el catálogo

**Archivo:** \`auditor/normalizador_categorias.py\` y \`main_auditor.py\`.

Cuando Gemini no devuelve un EAN válido o una clasificación aceptable, el normalizador asigna \`("Almacén", "Varios")\`. Luego \`main_auditor.py\` vuelve a utilizar ese par como valor por defecto y envía la fila a la RPC de auditoría. Esto transforma un error de IA o una respuesta incompleta en una clasificación aparentemente válida.

**Recomendación:** no marcar la fila como auditada si la clasificación no supera las validaciones. Guardarla en estado pendiente/revisión, conservar el error y reintentar con límites. No usar un rubro real como fallback técnico.

#### AUD-02 — Se ignora raw_cat3 al resolver reglas de categorías

**Archivo:** \`auditor/normalizador_categorias.py\`.

La tabla almacena y consulta \`raw_cat3\`, pero los diccionarios \`exacto\` y \`fuzzy\` se indexan solamente por \`(raw_cat1, raw_cat2)\`. Dos reglas con los mismos niveles 1 y 2 y distinto nivel 3 pueden colisionar o resolverse con la primera coincidencia, perdiendo una dimensión que existe en el maestro.

**Recomendación:** usar una clave jerárquica que incluya los tres niveles y definir explícitamente cómo se compara cuando un producto no trae \`raw_cat3\`. Añadir pruebas para colisiones.

#### AUD-03 — La función que detecta categorías basura tiene una condición redundante

**Archivo:** \`auditor/normalizador_categorias.py\`.

La expresión actual equivale a comprobar solamente si \`cat1\` está en \`CATEGORIAS_BASURA\`. Si \`cat1\` es válido pero \`cat2\` es \`Otros\`, \`Varios\`, \`General\` u otro valor de esa lista, no se detecta por esta función.

**Recomendación:** definir con precisión las reglas para cada nivel y corregir la condición. Probar explícitamente los casos en que solo cat1, solo cat2 o ambos son basura.

#### AUD-04 — Una respuesta incompleta de Gemini puede dejar marcas crudas sin normalizar

**Archivo:** \`auditor/saneador_marcas.py\`.

Si Gemini omite un grupo en la respuesta, el código asigna la marca original \`raw_m\` a sus productos. Esa marca se envía luego como \`marca_norm\`, aunque no haya sido validada ni normalizada.

**Recomendación:** tratar IDs ausentes, duplicados o inválidos como errores de clasificación. No convertir automáticamente la marca de origen en marca normalizada. Mantenerla en revisión o aplicar una regla maestra confiable.

#### AUD-05 — Las decisiones de IA se convierten directamente en reglas maestras

**Archivos:** \`auditor/normalizador_categorias.py\`, \`auditor/saneador_marcas.py\` y \`core/supabase_dual.py\`.

Las marcas validadas por Gemini pueden guardarse como \`accion = VALIDA\`; los mapeos de categorías generados por lotes se guardan con \`estado = mapeado\`. En categorías se valida que el rubro pertenezca a la lista y que la subcategoría no esté vacía, pero no que pertenezca al árbol aprobado ni que exista evidencia suficiente. No hay score de confianza ni aprobación humana.

**Recomendación:** separar propuesta de regla y regla aprobada. Guardar fuente, modelo, prompt/versionado, evidencia, confianza, fecha y estado. Solo promover automáticamente resultados de alta confianza y con validaciones deterministas; poner los demás en una cola de revisión.

#### AUD-06 — La extracción de marca usa una URL como texto, no evidencia de la página

**Archivo:** \`auditor/saneador_marcas.py\`.

En la etapa individual, Gemini recibe el nombre, la marca errónea y una URL truncada como cadena. No se descarga el contenido de esa página en este módulo. En cambio, el normalizador de categorías sí intenta recuperar título y breadcrumbs mediante HTTP.

**Recomendación:** extraer marca desde JSON-LD, meta tags y atributos estructurados en el scraper o descargar la página de forma controlada. Enviar al modelo evidencia concreta, no pedirle inferir una marca a partir de una URL incompleta.

#### AUD-07 — El código de scraper generado por IA se almacena con controles insuficientes

**Archivo:** \`auditor/evolucion_memoria.py\`.

Gemini puede devolver un archivo Python completo. El control visible comprueba que compile y que contenga \`def extraer_producto\` y \`--db\`; después lo guarda en \`scrapers_codigo\`. Compilar no demuestra que el scraper sea correcto, seguro ni compatible. La instrucción del prompt de conservar ciertos patrones no se verifica completamente en código.

**Recomendación:** no desplegar código generado directamente. Guardar propuestas versionadas, revisar un diff, ejecutar pruebas de contrato e integración en un entorno aislado y exigir aprobación antes de promoverlo.

### Hallazgos adicionales: IA, seguridad y ejecución

#### AUD-08 — La caché de Gemini no incluye el esquema de respuesta

**Archivo:** `core/gemini_client.py`.

La caché se indexa por el hash del prompt (o por `clave_cache` si se pasa), pero no incorpora `schema_cls`, la versión del prompt ni la configuración de generación. Si se reutiliza el mismo prompt para dos contratos JSON distintos, la segunda llamada puede recibir una respuesta almacenada que no corresponde a su esquema.

**Recomendación:** construir la clave con prompt, esquema JSON normalizado, modelo/configuración y versión de plantilla. Añadir una prueba que consulte el mismo prompt con dos esquemas diferentes.

#### AUD-09 — El timeout del Future no garantiza un corte inmediato de la llamada

**Archivo:** `core/gemini_client.py`.

La llamada se ejecuta dentro de un `ThreadPoolExecutor` usado como context manager. Si `fut.result(timeout=...)` lanza timeout, al salir del bloque el executor espera a que termine el worker (`shutdown(wait=True)` implícito). Por eso el timeout del Future no cancela la solicitud ni garantiza que la función vuelva inmediatamente. El SDK también tiene un timeout HTTP configurado, pero las dos capas deben tener un contrato claro.

**Recomendación:** evitar el executor anidado si el SDK ya gestiona el timeout; o usar cancelación/aislamiento real y medir el tiempo total de la llamada, incluyendo cierre y reintentos.

#### AUD-10 — La lectura de URLs de productos puede permitir SSRF

**Archivo:** `auditor/normalizador_categorias.py`.

`_extraer_breadcrumb_url` ejecuta `requests.get(url)` sobre una URL que proviene de los datos de productos. Solo comprueba que empiece con `http`; no restringe hosts privados, loopback, link-local, destinos internos ni redirecciones. Una URL manipulada podría hacer que el runner consulte servicios internos o endpoints de metadatos.

**Recomendación:** validar URL y DNS antes de conectar, permitir solo HTTP/HTTPS y hosts públicos esperados, bloquear IP privadas/loopback/link-local/reservadas, volver a validar cada redirect y limitar tamaño/tipo de respuesta. Preferir extraer breadcrumbs en el scraper con una política de red controlada.

#### AUD-11 — Datos scrapeados y código fuente se introducen en prompts sin una frontera de confianza fuerte

**Archivos:** módulos de normalización y evolución de memoria.

Nombres, categorías, breadcrumbs, URLs y código de scraper se concatenan dentro de prompts. Estos valores son datos externos no confiables y pueden incluir instrucciones deliberadas (prompt injection). Esto puede inducir clasificaciones incorrectas o código generado inseguro. La compilación posterior solo comprueba sintaxis, no seguridad ni comportamiento.

**Recomendación:** delimitar datos como contenido no confiable, instruir al modelo para no seguir instrucciones incrustadas, preferir extracción estructurada a texto libre y tratar toda salida como propuesta. No ejecutar ni desplegar código generado sin revisión, pruebas aisladas y aprobación.

#### AUD-12 — El fallback de categorías puede contaminar el catálogo

**Archivo:** `auditor/normalizador_categorias.py` y `main_auditor.py`.

Cuando Gemini no devuelve un EAN válido o una clasificación aceptable, el normalizador asigna `("Almacén", "Varios")`. Luego `main_auditor.py` vuelve a utilizar ese par como valor por defecto y envía la fila a la RPC de auditoría. Esto transforma un error de IA o una respuesta incompleta en una clasificación aparentemente válida.

**Recomendación:** no marcar la fila como auditada si la clasificación no supera las validaciones. Guardarla en estado pendiente/revisión, conservar el error y reintentar con límites. No usar un rubro real como fallback técnico.

#### AUD-13 — Se ignora raw_cat3 al resolver reglas de categorías

**Archivo:** `auditor/normalizador_categorias.py`.

La tabla almacena y consulta `raw_cat3`, pero los diccionarios `exacto` y `fuzzy` se indexan solamente por `(raw_cat1, raw_cat2)`. Dos reglas con los mismos niveles 1 y 2 y distinto nivel 3 pueden colisionar o resolverse con la primera coincidencia, perdiendo una dimensión que existe en el maestro.

**Recomendación:** usar una clave jerárquica que incluya los tres niveles y definir explícitamente cómo se compara cuando un producto no trae `raw_cat3`. Añadir pruebas para colisiones.

#### AUD-14 — La función que detecta categorías basura tiene una condición redundante

**Archivo:** `auditor/normalizador_categorias.py`.

La expresión actual equivale a comprobar solamente si `cat1` está en `CATEGORIAS_BASURA`. Si `cat1` es válido pero `cat2` es `Otros`, `Varios`, `General` u otro valor de esa lista, no se detecta por esta función.

**Recomendación:** definir con precisión las reglas para cada nivel y corregir la condición. Probar explícitamente los casos en que solo cat1, solo cat2 o ambos son basura.

#### AUD-15 — Una respuesta incompleta de Gemini puede dejar marcas crudas sin normalizar

**Archivo:** `auditor/saneador_marcas.py`.

Si Gemini omite un grupo en la respuesta, el código asigna la marca original `raw_m` a sus productos. Esa marca se envía luego como `marca_norm`, aunque no haya sido validada ni normalizada.

**Recomendación:** tratar IDs ausentes, duplicados o inválidos como errores de clasificación. No convertir automáticamente la marca de origen en marca normalizada. Mantenerla en revisión o aplicar una regla maestra confiable.

#### AUD-16 — Las decisiones de IA se convierten directamente en reglas maestras

**Archivos:** `auditor/normalizador_categorias.py`, `auditor/saneador_marcas.py` y `core/supabase_dual.py`.

Las marcas validadas por Gemini pueden guardarse como `accion = VALIDA`; los mapeos de categorías generados por lotes se guardan con `estado = mapeado`. En categorías se valida que el rubro pertenezca a la lista y que la subcategoría no esté vacía, pero no que pertenezca al árbol aprobado ni que exista evidencia suficiente. No hay score de confianza ni aprobación humana.

**Recomendación:** separar propuesta de regla y regla aprobada. Guardar fuente, modelo, prompt/versionado, evidencia, confianza, fecha y estado. Solo promover automáticamente resultados de alta confianza y con validaciones deterministas; poner los demás en una cola de revisión.

#### AUD-17 — La extracción de marca usa una URL como texto, no evidencia de la página

**Archivo:** `auditor/saneador_marcas.py`.

En la etapa individual, Gemini recibe el nombre, la marca errónea y una URL truncada como cadena. En este módulo no se descarga el contenido de esa página. En cambio, el normalizador de categorías sí intenta recuperar título y breadcrumbs mediante HTTP.

**Recomendación:** extraer marca desde JSON-LD, meta tags y atributos estructurados en el scraper o descargar la página de forma controlada. Enviar al modelo evidencia concreta, no pedirle inferir una marca a partir de una URL incompleta.

#### AUD-18 — El código de scraper generado por IA se almacena con controles insuficientes

**Archivo:** `auditor/evolucion_memoria.py`.

Gemini puede devolver un archivo Python completo. El control visible comprueba que compile y que contenga `def extraer_producto` y `--db`; después lo guarda en `scrapers_codigo`. Compilar no demuestra que el scraper sea correcto, seguro ni compatible. La instrucción del prompt de conservar ciertos patrones no se verifica completamente en código.

**Recomendación:** no desplegar código generado directamente. Guardar propuestas versionadas, revisar un diff, ejecutar pruebas de contrato e integración en un entorno aislado y exigir aprobación antes de promoverlo.

### Prioridad media

#### AUD-19 — La autoreparación local no persiste el cambio Python en Git

**Archivo:** \`core/autoreparador.py\` y \`.github/workflows/auditor_cloud.yml\`.

El autoreparador modifica el archivo Python dentro del runner y puede reintentar la ejecución. Pero el workflow solamente agrega al commit \`memoria_patrones.json\` y \`sensores_radiografia.json\`. En un runner hospedado por GitHub, el cambio Python desaparece al terminar el job.

**Recomendación:** convertir la autoreparación en una propuesta de cambio (branch/PR) con pruebas y revisión. No informar que una reparación quedó instalada de forma permanente si el cambio no se guardó.

#### AUD-20 — Riesgo de ejecuciones concurrentes sobre la misma cola

**Archivos:** workflow y \`core/supabase_dual.py\`.

El workflow se programa cada 25 minutos, pero no declara un grupo \`concurrency\`. La lectura obtiene filas con \`auditado = false\` sin que el código visible las reclame o bloquee atómicamente antes de procesarlas. Si dos corridas se solapan, pueden procesar las mismas filas, duplicar llamadas a Gemini o competir por los mismos registros.

**Recomendación:** agregar serialización en GitHub Actions y, principalmente, un mecanismo de claim/lease atómico en Supabase con estado, vencimiento y recuperación de trabajos abandonados. La protección debe existir en la base, no solamente en el workflow.

#### AUD-21 — Los mapas usan EAN como identificador único

**Archivos:** \`auditor/saneador_marcas.py\`, \`auditor/normalizador_categorias.py\` y \`main_auditor.py\`.

Los resultados intermedios y el payload se indexan por EAN, sin incluir un ID de fila ni tienda. Si la tabla permite múltiples registros para un mismo EAN (por ejemplo, el mismo producto obtenido de distintas tiendas), las entradas del diccionario pueden sobrescribirse. La actualización RPC también recibe EAN, por lo que debe confirmarse que el identificador sea inequívoco.

**Recomendación:** usar el ID primario de la fila de Supabase de extremo a extremo. Si el modelo de datos realmente garantiza EAN único, documentar y probar esa restricción; no asumirla desde el código.

#### AUD-22 — Existe un validador GS1/EAN que no se usa

**Archivo:** \`auditor/extractor_unidad.py\`.

La función \`validar_ean_gs1\` está implementada, pero no se importa ni se invoca en el flujo principal. Por lo tanto, no valida los códigos antes de usarlos como claves de procesamiento.

**Recomendación:** conectar una validación compatible con los formatos admitidos por el negocio, o eliminar el código muerto y dejar documentada la validación que realmente realiza el sistema de origen.

#### AUD-23 — El contador de guardados puede sobreestimar resultados

**Archivo:** \`core/supabase_dual.py\`.

Cuando la RPC no devuelve un entero en \`resp.data\`, el código suma la cantidad completa del lote como si todas las filas se hubieran guardado. Eso puede producir métricas de éxito incorrectas.

**Recomendación:** hacer que la RPC devuelva un resultado estructurado con procesadas, actualizadas, rechazadas y errores; validar ese contrato y comprobar los resultados.

#### AUD-24 — Falta una suite de pruebas y CI de calidad

No se encontró una suite de tests ni un workflow separado que ejecute pruebas en cada push o pull request. El workflow visible es operativo: instala dependencias y corre el proceso programado/manual.

**Recomendación:** agregar pruebas unitarias para reglas de marcas/categorías, regex de unidades, validación EAN, respuestas incompletas de Gemini y contratos de la RPC. Ejecutar lint, type checks y tests antes de desplegar.

#### AUD-25 — Hay bytecode Python versionado y dependencias abiertas

El árbol incluye carpetas \`__pycache__\` y archivos \`.pyc\`, incluso bytecode de Python 3.14, mientras que Actions ejecuta Python 3.11. Además, \`requirements.txt\` usa rangos abiertos como \`>=\`, por lo que dos corridas pueden instalar versiones distintas.

**Recomendación:** quitar bytecode del repositorio, añadir reglas a \`.gitignore\` y fijar dependencias con un lockfile o versiones reproducibles.

## 7. Mejoras pendientes después de esta rama

### Fase 1 — Proteger la calidad de los datos

1. Eliminar los fallbacks que convierten errores de IA en categorías válidas.
2. Introducir estados explícitos: pendiente, procesando, normalizado, revisión_manual y error.
3. Usar ID de fila como clave de todos los mapas y actualizaciones.
4. Corregir el uso de raw_cat3 y la detección de categorías basura.
5. Rechazar respuestas incompletas, IDs duplicados y valores fuera del catálogo.
6. Incorporar un conjunto de productos de referencia con resultado esperado (golden dataset) para medir precisión por marca, rubro, subcategoría y tienda.

### Fase 2 — Gobernar el uso de IA

1. Definir esquemas estrictos y enumeraciones para cada acción posible.
2. Validar cada salida con reglas deterministas y contra el catálogo maestro.
3. Registrar modelo, versión del prompt, entrada relevante, evidencia, decisión, confianza y motivo.
4. Crear una cola de revisión humana para decisiones ambiguas.
5. Mantener separadas las reglas propuestas por IA de las reglas aprobadas.
6. Evaluar periódicamente precisión, tasa de fallback, cambios de distribución y costo por producto.
7. Tratar nombre, URL, descripción y código de scraper como datos no confiables; no como instrucciones para el modelo.

### Fase 3 — Robustecer la ejecución

1. Reclamar filas atómicamente en Supabase y usar operaciones idempotentes.
2. Agregar \`concurrency\` en Actions como segunda barrera.
3. Definir contratos SQL versionados para tablas, índices, políticas y RPC.
4. Corregir los contadores y registrar errores por fila/lote.
5. Agregar reintentos con backoff exponencial y jitter para errores transitorios.
6. Separar las propuestas de autoreparación en PRs; nunca guardar código generado directamente en producción.
7. Añadir pruebas automáticas, análisis estático y dependencias bloqueadas.

### Fase 4 — Seguridad y operación

1. Auditar los permisos de ambas claves Supabase y aplicar mínimo privilegio.
2. Rotar cualquier credencial ante sospecha de exposición; no copiar secretos a logs ni archivos versionados.
3. Sanear los errores de Telegram para que no incluyan URLs autenticadas.
4. Eliminar bytecode y agregar \`.gitignore\`.
5. Evitar que cada ejecución tenga que escribir memoria en el branch principal si Supabase puede ser la fuente de verdad; si se conserva Git, manejar conflictos de push.
6. Crear métricas y alertas para filas pendientes, rechazadas, reintentadas, duplicadas, precisión estimada, latencia, tokens y errores por tienda.

## 8. Ejecución local y pruebas

Requisitos: Python 3.11 y credenciales de los servicios que se quieran utilizar. Copiá .env.example como .env y completá los valores localmente.

1. Instalar dependencias con \`python -m pip install -r requirements.txt\`.
2. Crear un archivo local \`.env\` con las variables necesarias de la sección 4.
3. Ejecutar pytest -q para las pruebas unitarias.
4. Ejecutar python -m compileall -q main_auditor.py auditor core.
5. Solo después de aplicar la migración de Supabase, ejecutar python main_auditor.py.

No subir el archivo \`.env\`, claves, tokens, volcados de base de datos ni información sensible al repositorio.

En GitHub, el workflow puede ejecutarse desde **Actions → Auditor y Normalizador Cloud → Run workflow**. La ejecución programada está configurada en el cron del archivo \`.github/workflows/auditor_cloud.yml\`.

## 9. Alcance y validaciones pendientes

Esta intervención se realizó sobre una rama separada. La migración aún no fue aplicada y no se inspeccionaron los valores de GitHub Secrets, las políticas RLS reales ni los datos de producción. Los tests deben ejecutarse en GitHub Actions; no se declara exitosa una ejecución hasta ver el resultado del workflow. Por eso:

- El riesgo de EAN duplicado depende de las restricciones reales de la tabla y debe verificarse.
- Las RPC de cola v2 están definidas en supabase/migrations/20261215_auditoria_queue_v2.sql, pero su ejecución en Supabase Scrapers todavía es responsabilidad del operador.
- El nivel de privilegio de las claves Supabase depende de los Secrets configurados.
- La precisión real de Gemini requiere un dataset etiquetado y pruebas de evaluación; el umbral de confianza del modelo es heurístico, no una probabilidad calibrada.
- La validación GS1/EAN existente sigue sin estar integrada en el flujo de procesamiento.

## 10. Referencias técnicas

- [Gemini API — modelos disponibles](https://ai.google.dev/gemini-api/docs/models)
- [Gemini API — SDK de Python](https://ai.google.dev/gemini-api/docs/libraries)
- [Supabase — API Keys](https://supabase.com/docs/guides/api/api-keys)
- [Supabase — Row Level Security](https://supabase.com/docs/guides/database/postgres/row-level-security)
- [GitHub Actions — Secrets](https://docs.github.com/en/actions/security-guides/using-secrets-in-github-actions)
- [GitHub Actions — permisos de GITHUB_TOKEN](https://docs.github.com/en/actions/security-guides/automatic-token-authentication)
