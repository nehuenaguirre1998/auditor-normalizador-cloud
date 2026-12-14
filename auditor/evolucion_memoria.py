import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List

from pydantic import BaseModel, Field

from core.config import MEMORIA_PATRONES_FILE, SENSORES_RADIOGRAFIA_FILE
from core.gemini_client import consultar_gemini
from core.supabase_dual import (
    cargar_estado_scrapers,
    guardar_codigo_scraper_cloud,
    guardar_estado_scrapers,
    obtener_codigo_scraper_cloud,
)

DEFAULT_MEMORIA: Dict[str, Any] = {
    "version": 2,
    "total_exitos": 0,
    "plataformas": {},
    "patrones_globales": [],
    "anti_patrones": {},
    "reglas_evolutivas_globales": [],
}


class ParcheScraperPreventivo(BaseModel):
    requiere_parche: bool
    regla_anti_patron: str = Field(description="Regla concreta de 1 línea para memoria_patrones.json")
    codigo_completo_corregido: str = Field(default="", description="Código Python completo del scraper corregido")


def _slug_dominio(dominio: str) -> str:
    limpio = dominio.strip().lower()
    if limpio.startswith("www."):
        limpio = limpio[4:]
    return re.sub(r"[^a-z0-9]+", "_", limpio).strip("_")


def _cargar_json_o_cloud(ruta_local: str, clave_cloud: str, default_val: Dict[str, Any]) -> Dict[str, Any]:
    cloud_data = cargar_estado_scrapers(clave_cloud)
    if isinstance(cloud_data, dict):
        with open(ruta_local, "w", encoding="utf-8") as f:
            json.dump(cloud_data, f, ensure_ascii=False, indent=2)
        return cloud_data
    if os.path.exists(ruta_local):
        try:
            with open(ruta_local, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return dict(default_val)


def registrar_aprendizaje_y_parchear_scrapers(
    stats_marcas_tienda: Dict[str, Dict[str, int]],
    stats_cats_tienda: Dict[str, Dict[str, int]],
) -> List[str]:
    """
    1) Actualiza memoria_patrones.json y sensores_radiografia.json tanto en disco como en Supabase Scrapers.
    2) Si alguna tienda tuvo >30% de marcas sucias o categorías basura, parchea su scraper en scrapers_codigo.
    """
    memoria = _cargar_json_o_cloud(MEMORIA_PATRONES_FILE, "memoria_patrones", DEFAULT_MEMORIA)
    sensores = _cargar_json_o_cloud(SENSORES_RADIOGRAFIA_FILE, "sensores_radiografia", {})

    reglas_glob = memoria.setdefault("reglas_evolutivas_globales", [])
    reglas_base = [
        "PROHIBIDO extraer 'marca' tomando la primera palabra del título/nombre (ej. 'Gaseosa', 'Pack', 'Oferta'); usar solo JSON-LD, meta tags o atributos reales de marca.",
        "PROHIBIDO guardar nodos raíz de navegación ('Tienda', 'Inicio', 'Home', 'Productos', 'General') en cat1 o cat2.",
    ]
    hubo_cambio_mem = False
    for rb in reglas_base:
        if rb not in reglas_glob:
            reglas_glob.append(rb)
            hubo_cambio_mem = True

    tiendas_problematicas: List[Dict[str, Any]] = []
    todas_tiendas = set(stats_marcas_tienda.keys()) | set(stats_cats_tienda.keys())

    for tienda in sorted(todas_tiendas):
        if not tienda:
            continue
        tot_m = stats_marcas_tienda.get(tienda, {}).get("total", 0)
        suc_m = stats_marcas_tienda.get(tienda, {}).get("sucias", 0)
        tot_c = stats_cats_tienda.get(tienda, {}).get("total", 0)
        suc_c = stats_cats_tienda.get(tienda, {}).get("basura_cat", 0)

        ratio_m = (suc_m / tot_m) if tot_m >= 5 else 0.0
        ratio_c = (suc_c / tot_c) if tot_c >= 5 else 0.0

        if ratio_m >= 0.30 or ratio_c >= 0.30:
            tiendas_problematicas.append(
                {
                    "tienda": tienda,
                    "marcas_sucias": f"{suc_m}/{tot_m}",
                    "cats_basura": f"{suc_c}/{tot_c}",
                }
            )

    acciones_realizadas: List[str] = []
    anti_gen = memoria.setdefault("anti_patrones", {}).setdefault("GENERAL", [])

    for info in tiendas_problematicas[:4]:
        tienda = info["tienda"]
        slug = _slug_dominio(tienda)
        archivo_py = f"scraper_{slug}.py"
        codigo_py = obtener_codigo_scraper_cloud(archivo_py)
        if not codigo_py:
            continue

        prompt = (
            "Eres un ingeniero senior de Web Scraping en Python.\n"
            f"El auditor detectó alta tasa de datos sucios en `{archivo_py}` ({tienda}): "
            f"marcas erróneas={info['marcas_sucias']}, categorías basura={info['cats_basura']}.\n\n"
            "TAREA:\n"
            "1. Revisá `extraer_producto(url, html)` en el código actual.\n"
            "2. Corregilo para que:\n"
            "   - NO saque `marca` de `nombre.split()[0]` ni palabras genéricas ('Gaseosa', 'Pack', 'Oferta'); si no hay marca real en JSON-LD/meta/atributos, devolver `None`.\n"
            "   - Excluya 'Tienda', 'Inicio', 'Home', 'Productos', 'General' de `cat1`/`cat2` y repita `cat1` en `cat2` si solo hay 1 nivel real.\n"
            "   - Conserve `def extraer_producto`, `--db`, `--max-productos` y `appendleft(` / `append(`.\n\n"
            f"CÓDIGO ACTUAL:\n{codigo_py[:22000]}"
        )

        try:
            raw_j, _ = consultar_gemini(prompt, schema_cls=ParcheScraperPreventivo)
            parche = ParcheScraperPreventivo.model_validate_json(raw_j)
            if parche.regla_anti_patron.strip() and parche.regla_anti_patron not in anti_gen:
                anti_gen.append(parche.regla_anti_patron.strip()[:260])
                memoria["anti_patrones"]["GENERAL"] = anti_gen[-15:]
                hubo_cambio_mem = True

            if parche.requiere_parche and parche.codigo_completo_corregido.strip():
                nuevo_cod = parche.codigo_completo_corregido.strip() + "\n"
                compile(nuevo_cod, archivo_py, "exec")
                if "def extraer_producto" in nuevo_cod and "--db" in nuevo_cod:
                    if guardar_codigo_scraper_cloud(archivo_py, nuevo_cod):
                        acciones_realizadas.append(f"{tienda} ({archivo_py} parcheado)")
        except Exception as e:
            print(f"[EVOLUCION AVISO ({tienda})] {e}", flush=True)

    if hubo_cambio_mem or acciones_realizadas:
        memoria["ultima_auditoria_cloud"] = datetime.now(timezone.utc).isoformat()
        with open(MEMORIA_PATRONES_FILE, "w", encoding="utf-8") as f:
            json.dump(memoria, f, ensure_ascii=False, indent=2)
        with open(SENSORES_RADIOGRAFIA_FILE, "w", encoding="utf-8") as f:
            json.dump(sensores, f, ensure_ascii=False, indent=2)

        guardar_estado_scrapers("memoria_patrones", memoria)
        guardar_estado_scrapers("sensores_radiografia", sensores)

    return acciones_realizadas