import hashlib
import html
import json
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from supabase import Client, create_client

from core.config import (
    AUDIT_LEASE_SECONDS,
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
        print(f"[TELEGRAM AVISO] {type(e).__name__}", flush=True)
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
    """Reclama filas atómicamente; requiere la migración auditoria_queue_v2."""
    if limite < 1:
        return []
    token = str(uuid.uuid4())
    try:
        resp = sb_scrapers().rpc(
            "claim_productos_auditoria",
            {
                "p_limit": min(limite, 2000),
                "p_claim_token": token,
                "p_lease_seconds": AUDIT_LEASE_SECONDS,
            },
        ).execute()
    except Exception as exc:
        raise RuntimeError(
            "No se pudo reclamar la cola de auditoría. Aplique "
            "supabase/migrations/20261215_auditoria_queue_v2.sql en Supabase Scrapers "
            "y verifique que la clave del worker tenga permisos service_role."
        ) from exc
    data = resp.data
    if not isinstance(data, dict) or not isinstance(data.get("rows"), list):
        raise RuntimeError("claim_productos_auditoria debe devolver un objeto JSON con la lista 'rows'.")
    filas = data["rows"]
    for fila in filas:
        if fila.get("id") is None or str(fila.get("id")).strip() == "":
            # No procesar filas que no tengan identidad estable.
            liberar_productos_auditoria(
                [{"id": str(item.get("id") or ""), "_audit_claim_token": token} for item in filas]
            )
            raise RuntimeError("La RPC claim_productos_auditoria devolvió una fila sin id estable.")
        fila["_audit_claim_token"] = token
    return filas


def actualizar_productos_auditados(filas_actualizadas: List[Dict[str, Any]]) -> int:
    if not filas_actualizadas:
        return 0
    sb = sb_scrapers()
    total = 0
    for i in range(0, len(filas_actualizadas), 300):
        chunk = filas_actualizadas[i : i + 300]
        resp = sb.rpc("aplicar_auditoria_lote_v2", {"p_items": chunk}).execute()
        if not isinstance(resp.data, int):
            raise RuntimeError(
                "aplicar_auditoria_lote_v2 debe devolver un entero con la cantidad de filas actualizadas."
            )
        if resp.data != len(chunk):
            raise RuntimeError(
                f"Conflicto de lease o filas no actualizadas: solicitadas={len(chunk)}, actualizadas={resp.data}."
            )
        total += resp.data
    return total


def marcar_productos_revision(filas: List[Dict[str, Any]]) -> int:
    if not filas:
        return 0
    total = 0
    for i in range(0, len(filas), 300):
        chunk = filas[i : i + 300]
        resp = sb_scrapers().rpc("marcar_productos_revision", {"p_items": chunk}).execute()
        if not isinstance(resp.data, int):
            raise RuntimeError("marcar_productos_revision debe devolver un entero.")
        if resp.data != len(chunk):
            raise RuntimeError(
                f"No se pudieron poner todas las filas en revisión: solicitadas={len(chunk)}, actualizadas={resp.data}."
            )
        total += resp.data
    return total


def guardar_propuesta_scraper(
    archivo: str, tienda: str, codigo: str, diagnostico: str, regla: str
) -> bool:
    codigo_hash = hashlib.sha256(codigo.encode("utf-8")).hexdigest()
    identity = {"archivo": archivo, "tienda": tienda, "codigo_sha256": codigo_hash}
    digest = hashlib.sha256(
        json.dumps(identity, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()
    clave = f"propuesta_scraper_{digest}"
    payload = {
        **identity,
        "codigo_propuesto": codigo,
        "diagnostico": diagnostico[:1000],
        "regla_anti_patron": regla[:500],
        "estado": "pendiente_revision",
        "actualizado_en": datetime.now(timezone.utc).isoformat(),
    }
    tabla = sb_scrapers().table("pipeline_estado")
    existente = tabla.select("payload").eq("clave", clave).limit(1).execute()
    if existente.data:
        estado = (existente.data[0].get("payload") or {}).get("estado")
        if estado in {"aprobada", "rechazada"}:
            return False
    tabla.upsert(
        {
            "clave": clave,
            "payload": payload,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        },
        on_conflict="clave",
        returning="minimal",
    ).execute()
    return True


def liberar_productos_auditoria(filas: List[Dict[str, Any]]) -> int:
    if not filas:
        return 0
    total = 0
    for i in range(0, len(filas), 300):
        chunk = filas[i : i + 300]
        resp = sb_scrapers().rpc("release_productos_auditoria", {"p_items": chunk}).execute()
        if not isinstance(resp.data, int):
            raise RuntimeError("release_productos_auditoria debe devolver un entero.")
        total += resp.data
    return total


def guardar_propuestas_normalizacion(propuestas: List[Dict[str, Any]]) -> int:
    """Persiste sugerencias IA como pendientes; nunca las activa como reglas maestras."""
    if not propuestas:
        return 0
    tabla = sb_scrapers().table("pipeline_estado")
    guardadas = 0
    campos_identidad = (
        "tipo", "raw_cat1", "raw_cat2", "raw_cat3", "raw_marca",
        "norm_cat1", "norm_cat2", "norm_marca",
    )
    for propuesta in propuestas:
        identidad = {key: propuesta.get(key) for key in campos_identidad if key in propuesta}
        identidad["tipo"] = propuesta.get("tipo", "desconocido")
        digest = hashlib.sha256(
            json.dumps(identidad, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        clave = f"propuesta_normalizacion_{digest}"
        existente = tabla.select("payload").eq("clave", clave).limit(1).execute()
        if existente.data:
            payload_existente = existente.data[0].get("payload") or {}
            # Nunca bajar una decisión humana aprobada/rechazada a pendiente.
            if payload_existente.get("estado") in {"aprobada", "rechazada"}:
                continue
        payload = {
            **propuesta,
            "estado": "pendiente_revision",
            "actualizado_en": datetime.now(timezone.utc).isoformat(),
        }
        tabla.upsert(
            {
                "clave": clave,
                "payload": payload,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            },
            on_conflict="clave",
            returning="minimal",
        ).execute()
        guardadas += 1
    return guardadas


def cargar_estado_scrapers(clave: str) -> Optional[Dict[str, Any]]:
    try:
        resp = sb_scrapers().table("pipeline_estado").select("payload").eq("clave", clave).limit(1).execute()
        if resp.data and isinstance(resp.data[0].get("payload"), dict):
            return resp.data[0]["payload"]
    except Exception as e:
        print(f"[SCRAPERS ESTADO AVISO ({clave})] {e}", flush=True)
    return None


def guardar_estado_scrapers(clave: str, payload: Dict[str, Any]) -> None:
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
    except Exception as e:
        print(f"[SCRAPERS GUARDAR ESTADO AVISO ({clave})] {e}", flush=True)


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