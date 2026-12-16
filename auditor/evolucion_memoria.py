import json
import os
import re
from datetime import datetime, timezone
from typing import Any, Dict, List

from core.config import AUDITOR_DRY_RUN, MEMORIA_PATRONES_FILE, SENSORES_RADIOGRAFIA_FILE
from core.supabase_dual import (
    cargar_estado_scrapers,
    guardar_estado_scrapers,
)

DEFAULT_MEMORIA: Dict[str, Any] = {
    "version": 2,
    "total_exitos": 0,
    "plataformas": {},
    "patrones_globales": [],
    "anti_patrones": {},
    "reglas_evolutivas_globales": [],
}


def _slug_dominio(dominio: str) -> str:
    limpio = dominio.strip().lower()
    if limpio.startswith("www."):
        limpio = limpio[4:]
    return re.sub(r"[^a-z0-9]+", "_", limpio).strip("_")


def _cargar_json_o_cloud(ruta_local: str, clave_cloud: str, default_val: Dict[str, Any]) -> Dict[str, Any]:
    cloud_data = cargar_estado_scrapers(clave_cloud)
    if isinstance(cloud_data, dict):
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
    if AUDITOR_DRY_RUN:
        print("[DRY-RUN] Se omite el aprendizaje y toda escritura de memoria local/cloud.", flush=True)
        return []

    memoria = _cargar_json_o_cloud(MEMORIA_PATRONES_FILE, "memoria_patrones", DEFAULT_MEMORIA)
    sensores = _cargar_json_o_cloud(SENSORES_RADIOGRAFIA_FILE, "sensores_radiografia", {})

    reglas_nuevas = [
        "PROHIBIDO extraer 'marca' tomando la primera palabra del título/nombre (ej. 'Gaseosa', 'Pack', 'Oferta'); usar solo JSON-LD, meta tags o atributos reales de marca.",
        "PROHIBIDO guardar nodos raíz de navegación ('Tienda', 'Inicio', 'Home', 'Productos', 'General') en cat1 o cat2.",
    ]
    anti_nuevos: List[str] = []

    # El auditor no modifica código de scrapers. Solo registra memoria y métricas.
    acciones_realizadas: List[str] = []

    # Re-leer justo antes de guardar para fusionar sin pisar cambios concurrentes del Supervisor
    mem_fresca = _cargar_json_o_cloud(MEMORIA_PATRONES_FILE, "memoria_patrones", memoria)
    glob_list = mem_fresca.setdefault("reglas_evolutivas_globales", [])
    cambio = False
    for rb in reglas_nuevas:
        if rb not in glob_list:
            glob_list.append(rb)
            cambio = True

    anti_gen = mem_fresca.setdefault("anti_patrones", {}).setdefault("GENERAL", [])
    for ap in anti_nuevos:
        if ap not in anti_gen:
            anti_gen.append(ap)
            mem_fresca["anti_patrones"]["GENERAL"] = anti_gen[-15:]
            cambio = True

    if cambio or acciones_realizadas:
        mem_fresca["ultima_auditoria_cloud"] = datetime.now(timezone.utc).isoformat()
        with open(MEMORIA_PATRONES_FILE, "w", encoding="utf-8") as f:
            json.dump(mem_fresca, f, ensure_ascii=False, indent=2)
        with open(SENSORES_RADIOGRAFIA_FILE, "w", encoding="utf-8") as f:
            json.dump(sensores, f, ensure_ascii=False, indent=2)

        guardar_estado_scrapers("memoria_patrones", mem_fresca)
        guardar_estado_scrapers("sensores_radiografia", sensores)

    return acciones_realizadas