# Auditor y Normalizador Cloud

Auditor automático de productos provenientes de scrapers. Lee productos pendientes desde Supabase, normaliza marcas y categorías, extrae presentación/unidad, guarda los resultados y mantiene reglas evolutivas para mejorar los scrapers.

> **Estado de esta documentación:** revisión estática del repositorio y de su configuración al 15-12-2026. Los hallazgos describen el código visible; las tablas, políticas RLS, funciones SQL/RPC y valores de Secrets de Supabase/GitHub no están versionados aquí y requieren validación en sus respectivos entornos.

## 1. Qué hace el sistema

El proceso se ejecuta como un worker de GitHub Actions. No expone una API web ni implementa autenticación de usuarios. Su función es procesar una cola de productos con \`auditado = false\` en una base Supabase de scrapers y completar campos normalizados.

Responsabilidades principales:

- Normalizar marcas usando un diccionario maestro y Gemini cuando no hay una regla conocida.
- Normalizar categorías contra un catálogo maestro de rubros y subcategorías.
- Extraer presentación y unidad del nombre del producto mediante expresiones regulares.
- Guardar la auditoría en lote mediante una función RPC de Supabase.
- Registrar reglas de aprendizaje y, en ciertos casos, proponer/guardar parches de scrapers generados por Gemini.
- Enviar un resumen de ejecución a Telegram cuando está configurado.

## 2. Arquitectura y componentes

| Componente | Responsabilidad |
|---|---|
| \`.github/workflows/auditor_cloud.yml\` | Programa la ejecución cada 25 minutos y permite ejecución manual. Instala Python 3.11, inyecta Secrets, ejecuta el worker y guarda los JSON de memoria en Git. |
| \`main_auditor.py\` | Orquesta la corrida, carga reglas, procesa lotes, arma el payload final, guarda resultados y envía el resumen. |
| \`core/config.py\` | Lee variables de entorno y, para desarrollo local, carga el archivo \`.env\`. Define modelos Gemini, tamaños de lote y catálogos de valores basura. |
| \`core/supabase_dual.py\` | Mantiene dos clientes Supabase: origen de scrapers y base maestra. Lee pendientes, carga/guarda reglas, llama la RPC de actualización y almacena estado/código de scrapers. |
| \`core/gemini_client.py\` | Crea clientes Gemini con API keys, rota claves/modelos, aplica cooldown ante cuotas, cachea respuestas temporalmente y registra uso de tokens. |
| \`auditor/saneador_marcas.py\` | Resuelve marcas conocidas, agrupa marcas desconocidas, consulta Gemini y extrae marcas desde nombre/URL cuando la marca original parece ruido. |
| \`auditor/normalizador_categorias.py\` | Aplica coincidencias exactas/fuzzy, clasifica grupos nuevos con Gemini y trata individualmente categorías ambiguas. Puede obtener breadcrumbs desde la URL del producto. |
| \`auditor/extractor_unidad.py\` | Extrae presentación y unidad mediante regex. También contiene un validador GS1/EAN, que actualmente no está conectado al flujo principal. |
| \`auditor/evolucion_memoria.py\` | Analiza métricas por tienda, actualiza memoria/anti-patrones y solicita a Gemini código de scraper corregido cuando detecta problemas. |
| \`core/autoreparador.py\` | Ante una excepción crítica, solicita a Gemini un reemplazo localizado de código Python, hace backup temporal y comprueba que compile. |

### Recorrido de una corrida

1. GitHub Actions inicia el workflow por cron o por ejecución manual. El job usa Ubuntu, Python 3.11 y las dependencias de \`requirements.txt\`.
2. El worker carga las reglas de categorías desde \`mapeo_categorias\`, las marcas desde \`mapeo_marcas\` y, si está configurada, una tabla de catálogo adicional.
3. Lee hasta \`FILAS_POR_RONDA\` productos con \`auditado = false\` desde la tabla \`productos\` de Supabase Scrapers.
4. **Marcas:** aplica primero el diccionario maestro; detecta valores evidentemente inválidos; agrupa valores desconocidos para que Gemini los valide; y, si el valor original es ruido, pide extraer una marca desde nombre y URL.
5. **Categorías:** aplica reglas exactas o normalizadas; agrupa categorías nuevas y pide a Gemini mapearlas; y deriva casos ambiguos a clasificación individual, agregando pistas extraídas de la página cuando puede acceder a ella.
6. **Presentación/unidad:** ejecuta la extracción determinista sobre el nombre del producto.
7. Arma un payload con marca, categorías, presentación y unidad, y llama a la RPC \`aplicar_auditoria_lote\` en bloques de 300 elementos.
8. Calcula métricas por tienda. Si detecta una tasa elevada de datos sucios, puede pedir a Gemini un parche para el scraper y guardarlo en Supabase.
9. Al terminar, envía un mensaje a Telegram si están configurados el token y el chat.
10. Si cambiaron los archivos de memoria, el workflow hace commit y push de \`memoria_patrones.json\` y \`sensores_radiografia.json\`.

### Tamaños y tiempos configurados

- Frecuencia programada: cada 25 minutos.
- Límite del job de GitHub Actions: 30 minutos.
- Duración de procesamiento por defecto: 13 minutos, reservando aproximadamente 65 segundos para el cierre.
- Productos leídos por ronda: 1.200 por defecto.
- Actualización Supabase: lotes de 300.
- Gemini: timeout configurado de 55 segundos por solicitud.
- Modelos configurados: \`gemini-3.5-flash-lite\` y \`gemini-3.1-flash-lite\`. Ambos identificadores figuran en la documentación de modelos de Gemini consultada para esta revisión. Ver [Modelos de Gemini](https://ai.google.dev/gemini-api/docs/models).

## 3. Autenticación, credenciales y tokens

### No hay autenticación de usuarios

El repositorio es un worker backend. No se encontraron endpoints de login, contraseñas, sesiones de usuario, middleware JWT, OAuth, refresh tokens ni autorización por usuario. La identidad que actúa es la del proceso automatizado mediante credenciales de servicio.

### GitHub Actions

El workflow declara \`permissions: contents: write\` porque al final puede subir los JSON de memoria al repositorio. \`actions/checkout\` utiliza el token de ejecución de GitHub Actions para el checkout y deja credenciales disponibles para el \`git push\` del job.

El código Python no lee ni administra ese token. No se observa un Personal Access Token hardcodeado en el repositorio. Conviene conservar permisos mínimos y evitar ampliar el permiso del workflow si no es necesario.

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

**Mejora de seguridad:** evitar imprimir excepciones que puedan contener la URL completa y, por tanto, el token del bot. Registrar código HTTP, tipo de error y contexto saneado, nunca la URL autenticada.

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
| \`FILAS_POR_RONDA\` | No | Tamaño de lectura por ronda; default 1.200. |
| \`AUTO_APLICAR_RESULTADOS_IA\` | No | Default `false`: decisiones nuevas de Gemini quedan pendientes de revisión. Habilitar solo tras calibrar precisión y validar PK/RPC en staging. |

Las variables \`MAX_MINUTOS_CORRIDA\` y \`FILAS_POR_RONDA\` se resuelven en el código con valores por defecto. Los modelos Gemini y el timeout se encuentran definidos como constantes en \`core/config.py\`. `AUTO_APLICAR_RESULTADOS_IA` se interpreta como `false` salvo que se establezca explícitamente a `true`, `1`, `yes`, `si`, `sí` u `on`. En GitHub Actions se lee de la variable de repositorio del mismo nombre y su fallback también es `false`.

## 5. Contrato esperado con Supabase

El repositorio no incluye migraciones SQL ni definiciones de tablas. A partir de las consultas y escrituras del código, se esperan los siguientes objetos:

| Proyecto | Tabla/objeto | Campos o uso observado |
|---|---|---|
| Scrapers | \`productos\` | Lectura de \`ean,nombre,marca,cat1,cat2,url,tienda\`; filtro por \`auditado = false\`. La RPC recibe también \`marca_norm,norm_cat1,norm_cat2,presentacion,unidad\`. |
| Scrapers | RPC \`aplicar_auditoria_lote\` | Recibe el parámetro \`p_items\`. Su SQL y la definición exacta de actualización no están en este repositorio. |
| Scrapers | \`pipeline_estado\` | Guarda \`clave,payload,updated_at\`; se usa para memoria y sensores. |
| Scrapers | \`scrapers_codigo\` | Guarda \`archivo,codigo,updated_at\`; se usa para recuperar y guardar código de scrapers. |
| Maestro | \`mapeo_categorias\` | Lee \`raw_cat1,raw_cat2,raw_cat3,norm_cat1,norm_cat2,estado\`; filtra \`estado = mapeado\`. Hace upsert con conflicto en \`raw_cat1,raw_cat2,raw_cat3\`. |
| Maestro | \`mapeo_marcas\` | Lee \`raw_marca,norm_marca,accion\`; escribe con upsert sobre \`raw_marca\`. |
| Maestro | tabla definida por \`MAESTRO_TABLA_CATALOGO\` | Lee hasta 5.000 valores de la columna \`marca\`. |

Las operaciones \`upsert(on_conflict=...)\` requieren restricciones únicas/índices compatibles en la base de datos. La existencia, unicidad, seguridad y comportamiento de la RPC deben verificarse contra el SQL real.

## 6. Hallazgos de auditoría

Los siguientes hallazgos son del código actual, no una afirmación sobre el estado de los datos ya almacenados.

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

## 7. Plan de mejoras recomendado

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

## 8. Ejecución local

Requisitos: Python 3.11 y credenciales de los servicios que se quieran utilizar.

1. Instalar dependencias con \`python -m pip install -r requirements.txt\`.
2. Crear un archivo local \`.env\` con las variables necesarias de la sección 4.
3. Ejecutar \`python main_auditor.py\`.

No subir el archivo \`.env\`, claves, tokens, volcados de base de datos ni información sensible al repositorio.

En GitHub, el workflow puede ejecutarse desde **Actions → Auditor y Normalizador Cloud → Run workflow**. La ejecución programada está configurada en el cron del archivo \`.github/workflows/auditor_cloud.yml\`.

## 9. Alcance y validaciones pendientes

Esta revisión fue estática sobre el contenido versionado. No se inspeccionaron los valores de GitHub Secrets, las políticas RLS reales, las definiciones SQL de las tablas ni el cuerpo de \`aplicar_auditoria_lote\`; tampoco se ejecutó una corrida contra datos productivos. Por eso:

- El riesgo de EAN duplicado depende de las restricciones reales de la tabla y debe verificarse.
- La efectividad de la RPC depende de su SQL, que no está en este repositorio.
- El nivel de privilegio de las claves Supabase depende de los Secrets configurados.
- La precisión real de Gemini requiere un dataset etiquetado y pruebas de evaluación; no puede determinarse leyendo solamente los prompts.

## 10. Referencias técnicas

- [Gemini API — modelos disponibles](https://ai.google.dev/gemini-api/docs/models)
- [Gemini API — SDK de Python](https://ai.google.dev/gemini-api/docs/libraries)
- [Supabase — API Keys](https://supabase.com/docs/guides/api/api-keys)
- [Supabase — Row Level Security](https://supabase.com/docs/guides/database/postgres/row-level-security)
- [GitHub Actions — Secrets](https://docs.github.com/en/actions/security-guides/using-secrets-in-github-actions)
- [GitHub Actions — permisos de GITHUB_TOKEN](https://docs.github.com/en/actions/security-guides/automatic-token-authentication)


## 11. Endurecimiento implementado en la rama `hardening/normalization-safety`

Esta sección describe cambios posteriores a la auditoría estática inicial. Los cambios están en una rama de trabajo y deben pasar CI/revisión antes de integrarse en `main`.

### Calidad y gobierno de IA

- Gemini ahora usa esquemas de acción restringidos y un umbral mínimo auto-reportado de confianza de `0.90`. Si el campo de confianza se omite, se interpreta como `0.0` y la decisión no se aplica.
- Las decisiones de categorías deben elegir una subcategoría ya existente en el árbol maestro. El modelo no puede ampliar ese árbol durante la normalización.
- Las reglas nuevas de marca/categoría se almacenan como propuestas en `pipeline_estado`, clave `propuestas_normalizacion`; no se promocionan directamente a `mapeo_marcas` ni `mapeo_categorias`.
- Las respuestas incompletas, con IDs/EANs duplicados, de baja confianza o con valores no autorizados no se convierten en datos normalizados.
- Si falta marca o categoría aceptada, el producto no se incluye en la RPC de auditoría y permanece pendiente.
- Los EAN duplicados dentro del lote se dejan sin procesar para impedir sobrescrituras en los mapas intermedios.

> La confianza de Gemini es una señal declarada por el propio modelo, no una probabilidad calibrada. El umbral 0.90 reduce aplicaciones automáticas de baja confianza, pero no reemplaza la evaluación con un conjunto de datos etiquetado ni la revisión humana.

### Seguridad y resiliencia

- Las URLs de breadcrumbs ahora requieren HTTP/HTTPS, hostname público, direcciones IP globales, puertos estándar y redirecciones limitadas; se bloquean destinos privados/locales, redirects no validados, contenido no HTML y cuerpos mayores a 1 MB.
- La caché de Gemini incorpora el fingerprint del esquema y los modelos operativos.
- Se quitó el `ThreadPoolExecutor` anidado que podía esperar al hilo al salir del context manager pese al timeout del Future. El timeout se delega al SDK HTTP.
- Los mensajes de error de Telegram ya no imprimen la excepción completa, para evitar filtrar accidentalmente la URL que contiene el bot token.
- El autoreparador y el generador evolutivo de scrapers guardan propuestas para revisión; no modifican archivos ejecutables ni reemplazan código en Supabase de forma automática.
- El workflow operativo usa `concurrency` para que una ejecución no procese en paralelo la misma cola desde ese workflow.
- Se agregó `.gitignore` y se eliminaron archivos `.pyc` versionados.
- Se agregó `.github/workflows/ci.yml` y tests unitarios de categorías, marcas, cache Gemini y presentación/unidad.

### Verificación y limitaciones restantes

La suite está configurada para ejecutarse en GitHub Actions con Python 3.11. No se ejecutó contra las bases productivas desde esta revisión. Antes de integrar:

1. Confirmar que el CI pase.
2. Validar que `pipeline_estado` permita los payloads propuestos y que el tamaño/retención sea adecuado.
3. Verificar el SQL real de `aplicar_auditoria_lote` y el identificador primario de `productos`.
4. Implementar claim/lease atómico en Supabase usando esa PK. La concurrencia de GitHub Actions solo serializa este workflow; no bloquea workers externos.
5. Evaluar la precisión y calibrar el umbral con un dataset de productos revisados.
6. Revisar las políticas RLS y los tipos de claves Supabase en el proyecto.

Ver [Operación de la cola de revisión](docs/operacion_revision.md).
