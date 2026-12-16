import html
import json
import urllib.request
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from supabase import Client, create_client

from core.config import (
    MAESTRO_TABLA_CATALOGO,
    SUPABASE_MAESTRO_KEY,
    SUPABASE_MAESTRO_URL,
    SUPABASE_SCRAPERS_KEY,
    SUPABASE_SCRAPERS_URL,
    TELEGRAM_CHAT_ID,
    TELEGRAM_TOKEN,
)

_SB_SCRAPERS: Optional[Client] = None
_SB_MAESTRO: Optional[Client] = None


def sb_scrapers() -> Client:
    global _SB_SCRAPERS
    if not SUPABASE_SCRAPERS_URL or not SUPABASE_SCRAPERS_KEY:
        raise RuntimeError("Faltan SUPABASE_SCRAPERS_URL o SUPABASE_SCRAPERS_KEY.")
    if _SB_SCRAPERS is None:
        _SB_SCRAPERS = create_client(SUPABASE_SCRAPERS_URL, SUPABASE_SCRAPERS_KEY)
    return _SB_SCRAPERS


def sb_maestro() -> Client:
    global _SB_MAESTRO
    if not SUPABASE_MAESTRO_URL or not SUPABASE_MAESTRO_KEY:
        raise RuntimeError("Faltan SUPABASE_MAESTRO_URL o SUPABASE_MAESTRO_KEY.")
    if _SB_MAESTRO is None:
        _SB_MAESTRO = create_client(SUPABASE_MAESTRO_URL, SUPABASE_MAESTRO_KEY)
    return _SB_MAESTRO


def enviar_telegram(mensaje_html: str) -> bool:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return False
    texto = str(mensaje_html or "").strip()
    if len(texto) > 4000:
        texto = texto[:3980] + "\n...<i>(truncado)</i>"
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    body = json.dumps(
        {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": texto,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore") or "{}")
            return bool(data.get("ok"))
    except Exception as e:
        # No imprimir la excepción completa: algunos clientes incluyen la URL
        # autenticada del bot en el mensaje de error.
        print(f"[TELEGRAM AVISO] Falló el envío ({type(e).__name__}).", flush=True)
        return False


def esc_html(txt: Any) -> str:
    return html.escape(str(txt or ""))


# ==============================================================================
# SUPABASE MAESTRO (PLANTILLAS LIMPIAS)
# ==============================================================================
def cargar_plantillas_categorias_maestro() -> List[Dict[str, Any]]:
    sb = sb_maestro()
    reglas: List[Dict[str, Any]] = []
    offset = 0
    while True:
        resp = (
            sb.table("mapeo_categorias")
            .select("raw_cat1,raw_cat2,raw_cat3,norm_cat1,norm_cat2,estado")
            .eq("estado", "mapeado")
            .range(offset, offset + 999)
            .execute()
        )
        filas = resp.data or []
        reglas.extend(filas)
        if len(filas) < 1000:
            break
        offset += 1000
    return reglas


def guardar_reglas_categorias_maestro(reglas: List[Dict[str, str]]) -> int:
    if not reglas:
        return 0
    dedup: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    for r in reglas:
        rc1 = str(r.get("raw_cat1") or "").strip()
        rc2 = str(r.get("raw_cat2") or "").strip()
        rc3 = str(r.get("raw_cat3") or "").strip()
        nc1 = str(r.get("norm_cat1") or "").strip()
        nc2 = str(r.get("norm_cat2") or "").strip()
        if not nc1 or not nc2:
            continue
        dedup[(rc1, rc2, rc3)] = {
            "raw_cat1": rc1,
            "raw_cat2": rc2,
            "raw_cat3": rc3,
            "norm_cat1": nc1,
            "norm_cat2": nc2,
            "estado": "mapeado",
        }
    lote = list(dedup.values())
    if not lote:
        return 0
    sb = sb_maestro()
    for i in range(0, len(lote), 250):
        sb.table("mapeo_categorias").upsert(
            lote[i : i + 250],
            on_conflict="raw_cat1,raw_cat2,raw_cat3",
            returning="minimal",
        ).execute()
    return len(lote)


def cargar_diccionario_marcas_maestro() -> Tuple[Dict[str, str], List[str]]:
    sb = sb_maestro()
    dicc_validas: Dict[str, str] = {}
    marcas_canonicas: set = set()

    try:
        offset = 0
        while True:
            resp = sb.table("mapeo_marcas").select("raw_marca,norm_marca,accion").range(offset, offset + 999).execute()
            filas = resp.data or []
            for r in filas:
                rm = str(r.get("raw_marca") or "").strip()
                nm = str(r.get("norm_marca") or "").strip()
                acc = str(r.get("accion") or "VALIDA").strip()
                if rm and nm and acc == "VALIDA":
                    dicc_validas[rm.lower()] = nm
                    marcas_canonicas.add(nm)
            if len(filas) < 1000:
                break
            offset += 1000
    except Exception as e:
        print(f"[MAESTRO AVISO mapeo_marcas] {e}", flush=True)

    if MAESTRO_TABLA_CATALOGO:
        try:
            resp_cat = sb.table(MAESTRO_TABLA_CATALOGO).select("marca").limit(5000).execute()
            for r in resp_cat.data or []:
                m = str(r.get("marca") or "").strip()
                if len(m) >= 2 and m.upper() not in ("SIN MARCA", "N/A", "GENERICA", "GENÉRICA"):
                    marcas_canonicas.add(m)
                    dicc_validas.setdefault(m.lower(), m)
        except Exception as e:
            print(f"[MAESTRO AVISO catalogo marcas] {e}", flush=True)

    return dicc_validas, sorted(marcas_canonicas)


def guardar_reglas_marcas_maestro(reglas: List[Dict[str, str]]) -> int:
    if not reglas:
        return 0
    dedup: Dict[str, Dict[str, Any]] = {}
    ahora = datetime.now(timezone.utc).isoformat()
    for r in reglas:
        rm = str(r.get("raw_marca") or "").strip()
        nm = str(r.get("norm_marca") or "").strip()
        if rm and nm:
            dedup[rm.lower()] = {
                "raw_marca": rm,
                "norm_marca": nm,
                "accion": "VALIDA",
                "updated_at": ahora,
            }
    lote = list(dedup.values())
    if not lote:
        return 0
    try:
        sb = sb_maestro()
        for i in range(0, len(lote), 250):
            sb.table("mapeo_marcas").upsert(
                lote[i : i + 250],
                on_conflict="raw_marca",
                returning="minimal",
            ).execute()
    except Exception as e:
        print(f"[MAESTRO AVISO guardando mapeo_marcas] {e}", flush=True)
        return 0
    return len(lote)


# ==============================================================================
# SUPABASE SCRAPERS (LECTURA CRUDOS + RPC ATÓMICO + PIPELINE_ESTADO)
# ==============================================================================
def leer_productos_pendientes_auditoria(limite: int = 1200) -> List[Dict[str, Any]]:
    sb = sb_scrapers()
    filas: List[Dict[str, Any]] = []
    offset = 0
    while len(filas) < limite:
        pedir = min(1000, limite - len(filas))
        resp = (
            sb.table("productos")
            .select("ean,nombre,marca,cat1,cat2,url,tienda")
            .eq("auditado", False)
            .range(offset, offset + pedir - 1)
            .execute()
        )
        chunk = resp.data or []
        filas.extend(chunk)
        if len(chunk) < pedir:
            break
        offset += len(chunk)
    return filas


def actualizar_productos_auditados(filas_actualizadas: List[Dict[str, Any]]) -> int:
    if not filas_actualizadas:
        return 0
    sb = sb_scrapers()
    total = 0
    for i in range(0, len(filas_actualizadas), 300):
        chunk = filas_actualizadas[i : i + 300]
        resp = sb.rpc("aplicar_auditoria_lote", {"p_items": chunk}).execute()
        if isinstance(resp.data, int):
            total += resp.data
        elif isinstance(resp.data, list):
            total += len(resp.data)
        else:
            # No asumir que se actualizaron todas las filas cuando la RPC no
            # devuelve un conteo explícito.
            print(
                "[AUDITORÍA AVISO] La RPC no devolvió un conteo verificable "
                f"para un lote de {len(chunk)} filas.",
                flush=True,
            )
    return total


def guardar_propuestas_normalizacion(propuestas: List[Dict[str, Any]]) -> int:
    """Guarda sugerencias de IA para revisión; nunca las promociona al maestro."""
    if not propuestas:
        return 0

    clave = "propuestas_normalizacion"
    estado = _cargar_estado_scrapers_para_modificar(clave)
    # No reemplazar el JSON existente por una cola vacía si la lectura falló
    # o si el payload almacenado está corrupto/no tiene el formato esperado.
    if estado is None:
        return 0
    pendientes = estado.get("items", [])
    if not isinstance(pendientes, list):
        print(
            f"[SCRAPERS ESTADO AVISO ({clave})] La lista de propuestas no es válida; se omite la escritura.",
            flush=True,
        )
        return 0

    existentes = {
        (
            str(p.get("tipo") or ""),
            str(p.get("valor_origen") or ""),
            str(p.get("normalizado") or ""),
        )
        for p in pendientes
        if isinstance(p, dict)
    }
    nuevos = []
    ahora = datetime.now(timezone.utc).isoformat()
    for propuesta in propuestas:
        if not isinstance(propuesta, dict):
            continue
        item = dict(propuesta)
        item.setdefault("estado", "pendiente_revision")
        item.setdefault("created_at", ahora)
        clave_item = (
            str(item.get("tipo") or ""),
            str(item.get("valor_origen") or ""),
            str(item.get("normalizado") or ""),
        )
        if clave_item not in existentes:
            existentes.add(clave_item)
            nuevos.append(item)

    if nuevos:
        estado = {
            "version": 1,
            "items": (pendientes + nuevos)[-2000:],
            "updated_at": ahora,
        }
        if not guardar_estado_scrapers(clave, estado):
            return 0
    return len(nuevos)


def _cargar_estado_scrapers_para_modificar(clave: str) -> Optional[Dict[str, Any]]:
    """Distingue una clave inexistente de un error/corrupción de lectura."""
    try:
        resp = sb_scrapers().table("pipeline_estado").select("payload").eq("clave", clave).limit(1).execute()
    except Exception as e:
        print(
            f"[SCRAPERS ESTADO AVISO ({clave})] No se pudo leer ({type(e).__name__}); se omite la escritura.",
            flush=True,
        )
        return None

    if not resp.data:
        return {}
    payload = resp.data[0].get("payload")
    if not isinstance(payload, dict):
        print(
            f"[SCRAPERS ESTADO AVISO ({clave})] El payload no es un objeto JSON; se omite la escritura.",
            flush=True,
        )
        return None
    return payload

def cargar_estado_scrapers(clave: str) -> Optional[Dict[str, Any]]:
    try:
        resp = sb_scrapers().table("pipeline_estado").select("payload").eq("clave", clave).limit(1).execute()
        if resp.data and isinstance(resp.data[0].get("payload"), dict):
            return resp.data[0]["payload"]
    except Exception as e:
        print(f"[SCRAPERS ESTADO AVISO ({clave})] {e}", flush=True)
    return None


def guardar_estado_scrapers(clave: str, payload: Dict[str, Any]) -> bool:
    try:
        sb_scrapers().table("pipeline_estado").upsert(
            {
                "clave": clave,
                "payload": payload,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            on_conflict="clave",
            returning="minimal",
        ).execute()
        return True
    except Exception as e:
        print(
            f"[SCRAPERS GUARDAR ESTADO AVISO ({clave})] {type(e).__name__}",
            flush=True,
        )
        return False


def obtener_codigo_scraper_cloud(archivo_py: str) -> Optional[str]:
    try:
        resp = sb_scrapers().table("scrapers_codigo").select("codigo").eq("archivo", archivo_py).limit(1).execute()
        if resp.data and resp.data[0].get("codigo"):
            return str(resp.data[0]["codigo"])
    except Exception:
        pass
    return None


def guardar_codigo_scraper_cloud(archivo_py: str, codigo: str) -> bool:
    try:
        sb_scrapers().table("scrapers_codigo").upsert(
            {
                "archivo": archivo_py,
                "codigo": codigo,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            on_conflict="archivo",
            returning="minimal",
        ).execute()
        return True
    except Exception as e:
        print(f"[SCRAPERS PATCH CLOUD ERROR ({archivo_py})] {e}", flush=True)
        return False