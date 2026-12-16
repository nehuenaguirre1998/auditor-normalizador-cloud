import os
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
load_dotenv(os.path.join(BASE_DIR, ".env"))

# Supabase #1: donde caen los productos crudos de los scrapers
SUPABASE_SCRAPERS_URL = os.getenv("SUPABASE_SCRAPERS_URL", "").strip().rstrip("/")
SUPABASE_SCRAPERS_KEY = os.getenv("SUPABASE_SCRAPERS_KEY", "").strip()

# Supabase #2: base maestra con mapeo_categorias y catálogo normalizado
SUPABASE_MAESTRO_URL = os.getenv("SUPABASE_MAESTRO_URL", "").strip().rstrip("/")
SUPABASE_MAESTRO_KEY = os.getenv("SUPABASE_MAESTRO_KEY", "").strip()
MAESTRO_TABLA_CATALOGO = os.getenv("MAESTRO_TABLA_CATALOGO", "").strip()

# Telegram
TELEGRAM_TOKEN = (os.getenv("TELEGRAM_TOKEN", "") or os.getenv("TELEGRAM_BOT_TOKEN", "")).strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

# Modelos Gemini (2da cuenta)
MODELOS_OPERATIVOS = [
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
]
TIMEOUT_GEMINI_SEG = 55

# Tiempos y tamaños de lote
MAX_MINUTOS_CORRIDA = int(os.getenv("MAX_MINUTOS_CORRIDA", "13"))
FILAS_POR_RONDA = int(os.getenv("FILAS_POR_RONDA", "1200"))
AUDITOR_MAX_RONDAS = max(0, int(os.getenv("AUDITOR_MAX_RONDAS", "0")))

# Las escrituras requieren dos señales explícitas. Por defecto, el proceso es de solo lectura.
AUDITOR_DRY_RUN_SOLICITADO = os.getenv("AUDITOR_DRY_RUN", "true").strip().lower() in {"1", "true", "yes", "on"}
AUDITOR_ALLOW_WRITES = os.getenv("AUDITOR_ALLOW_WRITES", "false").strip().lower() in {"1", "true", "yes", "on"}
AUDITOR_DRY_RUN = AUDITOR_DRY_RUN_SOLICITADO or not AUDITOR_ALLOW_WRITES

# Efectos secundarios opcionales: por defecto conservan el comportamiento histórico.
AUDITOR_PERSISTIR_REGLAS = os.getenv("AUDITOR_PERSISTIR_REGLAS", "true").strip().lower() in {"1", "true", "yes", "on"}
AUDITOR_ENABLE_LEARNING = os.getenv("AUDITOR_ENABLE_LEARNING", "true").strip().lower() in {"1", "true", "yes", "on"}

# Archivos locales de memoria evolutiva
MEMORIA_PATRONES_FILE = os.path.join(BASE_DIR, "memoria_patrones.json")
SENSORES_RADIOGRAFIA_FILE = os.path.join(BASE_DIR, "sensores_radiografia.json")
BACKUP_DIR = os.path.join(BASE_DIR, ".backups_autorepair")

RUBROS_MAESTROS = [
    "Almacén",
    "Bebidas",
    "Frescos y Lácteos",
    "Carnicería y Pescadería",
    "Frutas y Verduras",
    "Panadería y Repostería",
    "Congelados",
    "Limpieza",
    "Perfumería y Cuidado Personal",
    "Farmacia y Salud",
    "Bebés y Maternidad",
    "Mascotas",
    "Hogar y Bazar",
    "Textil y Blanco",
    "Ferretería y Construcción",
    "Electro y Tecnología",
    "Librería y Papelería",
    "Juguetería y Tiempo Libre",
    "Automotor",
]

CATEGORIAS_BASURA = {
    "", "inicio", "home", "tienda", "shop", "store", "productos", "producto",
    "catalogo", "catálogo", "categorias", "categorías", "menu", "menú",
    "ver todo", "todos", "all", "general", "generales", "generica", "genérica",
    "sin categoria", "sin categoría", "sin subcategoria", "sin definir",
    "variedades", "n/a", "otros", "otro", "varios", "default", "principal",
}

MARCAS_BASURA_OBVIAS = {
    "", "generica", "genérica", "generico", "genérico", "sin marca", "sinmarca",
    "n/a", "na", "none", "null", "undefined", "otros", "otro", "varios",
    "default", "s/m", "sm", "no aplica", "desconocida", "oferta", "promo",
    "promocion", "promoción", "pack", "combo", "unidad", "nuevo", "nueva",
    "gaseosa", "gaseosas", "galletitas", "yerba", "aceite", "leche", "cerveza",
    "vino", "agua", "jugo", "fideos", "arroz", "azucar", "azúcar", "harina",
    "detergente", "lavandina", "jabon", "jabón", "shampoo", "pañales",
}
