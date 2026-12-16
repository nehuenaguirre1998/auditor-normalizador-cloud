"""Memoria observacional del auditor.

Registra decisiones producidas por el pipeline como observaciones, nunca como
verdades verificadas. No modifica scrapers ni promueve reglas al maestro.
"""
import hashlib
import json
import os
import tempfile
from datetime import datetime, timezone
from typing import Any, Dict, Iterable
from urllib.parse import urlparse

from core.config import AUDITOR_DRY_RUN, MEMORIA_PATRONES_FILE
from core.supabase_dual import cargar_estado_scrapers, guardar_estado_scrapers

CLAVE_MEMORIA = "auditor_memoria_aprendizaje_v1"
MAX_EVENTOS = 5000
MAX_EJEMPLOS = 3
CAMPOS = ("marca", "cat1", "cat2")


def _ahora() -> str:
    return datetime.now(timezone.utc).isoformat()


def _dominio(url: Any) -> str:
    try:
        host = (urlparse(str(url or "")).hostname or "").lower().strip(".")
        return host[4:] if host.startswith("www.") else host
    except (TypeError, ValueError):
        return ""


def _firma(dominio: str, campo: str, original: str, normalizado: str) -> str:
    base = "\\x1f".join((dominio, campo, original.casefold(), normalizado.casefold()))
    return hashlib.sha256(base.encode("utf-8")).hexdigest()


def construir_observaciones(
    filas: Iterable[Dict[str, Any]],
    mapa_marcas: Dict[str, str],
    mapa_categorias: Dict[str, Any],
) -> Dict[str, Dict[str, Any]]:
    """Agrupa decisiones del pipeline sin almacenar EAN, nombre ni URL completa."""
    eventos: Dict[str, Dict[str, Any]] = {}
    for fila in filas:
        ean = str(fila.get("ean") or "").strip()
        dominio = _dominio(fila.get("url"))
        if not ean or not dominio:
            continue
        marca = str(mapa_marcas.get(ean) or "").strip()
        categoria = mapa_categorias.get(ean)
        valores = {
            "marca": (str(fila.get("marca") or "").strip(), marca),
            "cat1": (str(fila.get("cat1") or "").strip(), str(categoria[0] or "").strip() if categoria else ""),
            "cat2": (str(fila.get("cat2") or "").strip(), str(categoria[1] or "").strip() if categoria else ""),
        }
        for campo in CAMPOS:
            original, normalizado = valores[campo]
            if not normalizado:
                continue
            firma = _firma(dominio, campo, original, normalizado)
            evento = eventos.setdefault(
                firma,
                {
                    "firma": firma,
                    "dominio": dominio,
                    "campo": campo,
                    "valor_origen": original[:160],
                    "valor_resultado": normalizado[:160],
                    "estado": "observado_no_verificado",
                    "origen_decision": "pipeline_auditor",
                    "apariciones": 0,
                    "primera_vez": _ahora(),
                    "ultima_vez": "",
                    "ejemplos": [],
                },
            )
            evento["apariciones"] += 1
            evento["ultima_vez"] = _ahora()
            if original and original not in evento["ejemplos"] and len(evento["ejemplos"]) < MAX_EJEMPLOS:
                evento["ejemplos"].append(original[:160])
    return eventos


def fusionar_memoria(memoria: Any, observaciones: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    base = memoria if isinstance(memoria, dict) else {}
    eventos = base.get("eventos", {})
    if not isinstance(eventos, dict):
        eventos = {}
    eventos = dict(eventos)
    for firma, nuevo in observaciones.items():
        anterior = eventos.get(firma)
        if isinstance(anterior, dict):
            combinado = dict(anterior)
            combinado["apariciones"] = int(anterior.get("apariciones") or 0) + int(nuevo["apariciones"])
            combinado["ultima_vez"] = nuevo["ultima_vez"]
            ejemplos = list(anterior.get("ejemplos") or [])
            for ejemplo in nuevo["ejemplos"]:
                if ejemplo not in ejemplos and len(ejemplos) < MAX_EJEMPLOS:
                    ejemplos.append(ejemplo)
            combinado["ejemplos"] = ejemplos
            eventos[firma] = combinado
        else:
            eventos[firma] = nuevo
    if len(eventos) > MAX_EVENTOS:
        eventos = dict(sorted(
            eventos.items(),
            key=lambda item: str(item[1].get("ultima_vez") or ""),
            reverse=True,
        )[:MAX_EVENTOS])
    return {
        "version": 1,
        "actualizado_en": _ahora(),
        "total_eventos": len(eventos),
        "eventos": eventos,
        "nota": "Observaciones del pipeline; no representan validaciones de exactitud.",
    }


def _cargar_local() -> Dict[str, Any]:
    ruta = os.path.join(os.path.dirname(MEMORIA_PATRONES_FILE), "auditor_memoria_aprendizaje.json")
    try:
        with open(ruta, "r", encoding="utf-8") as archivo:
            data = json.load(archivo)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _guardar_local(memoria: Dict[str, Any]) -> None:
    ruta = os.path.join(os.path.dirname(MEMORIA_PATRONES_FILE), "auditor_memoria_aprendizaje.json")
    directorio = os.path.dirname(ruta)
    os.makedirs(directorio, exist_ok=True)
    fd, temporal = tempfile.mkstemp(prefix=".memoria-", suffix=".json", dir=directorio)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as archivo:
            json.dump(memoria, archivo, ensure_ascii=False, indent=2)
            archivo.flush()
            os.fsync(archivo.fileno())
        os.replace(temporal, ruta)
    finally:
        if os.path.exists(temporal):
            os.unlink(temporal)


def registrar_observaciones_aprendizaje(
    filas: Iterable[Dict[str, Any]],
    mapa_marcas: Dict[str, str],
    mapa_categorias: Dict[str, Any],
) -> int:
    if AUDITOR_DRY_RUN:
        print("[MEMORIA] Dry-run: no se guardan observaciones.", flush=True)
        return 0
    observaciones = construir_observaciones(filas, mapa_marcas, mapa_categorias)
    if not observaciones:
        return 0

    cloud = cargar_estado_scrapers(CLAVE_MEMORIA)
    memoria_actual = cloud if isinstance(cloud, dict) and isinstance(cloud.get("eventos"), dict) and cloud.get("eventos") else _cargar_local()
    memoria_nueva = fusionar_memoria(memoria_actual, observaciones)

    # Supabase es la fuente compartida; el JSON local queda como respaldo operativo.
    guardado_cloud = guardar_estado_scrapers(CLAVE_MEMORIA, memoria_nueva)
    try:
        _guardar_local(memoria_nueva)
    except OSError as exc:
        print(f"[MEMORIA AVISO] No se pudo actualizar el respaldo local: {exc}", flush=True)

    if guardado_cloud:
        print(
            f"[MEMORIA] {len(observaciones)} patrones observados; "
            f"{memoria_nueva['total_eventos']} firmas acumuladas en Supabase.",
            flush=True,
        )
    else:
        print("[MEMORIA AVISO] Supabase no confirmó la escritura; el respaldo local contiene la última memoria disponible.", flush=True)
    return len(observaciones)
