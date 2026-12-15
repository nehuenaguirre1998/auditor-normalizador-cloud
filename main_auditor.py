import time
from typing import Any, Dict, List

from auditor.evolucion_memoria import registrar_aprendizaje_y_parchear_scrapers
from auditor.extractor_unidad import extraer_presentacion_unidad
from auditor.normalizador_categorias import normalizar_categorias_lote
from auditor.saneador_marcas import auditar_y_normalizar_marcas
from core.autoreparador import intentar_autoreparacion
from core.config import FILAS_POR_RONDA, MAX_MINUTOS_CORRIDA
from core.gemini_client import estadisticas_gemini
from core.supabase_dual import (
    actualizar_productos_auditados,
    cargar_diccionario_marcas_maestro,
    cargar_plantillas_categorias_maestro,
    enviar_telegram,
    esc_html,
    leer_productos_pendientes_auditoria,
    marcar_productos_revision,
)


def ejecutar_auditoria_cloud() -> None:
    inicio = time.monotonic()
    limite_seg = MAX_MINUTOS_CORRIDA * 60

    print("=" * 66, flush=True)
    print(f"AUDITOR Y NORMALIZADOR CLOUD INICIADO | Tope: {MAX_MINUTOS_CORRIDA}m", flush=True)
    print("=" * 66, flush=True)

    reglas_cat_maestro = cargar_plantillas_categorias_maestro()
    dicc_marcas, marcas_canonicas = cargar_diccionario_marcas_maestro()
    print(
        f"[MAESTRO] Plantillas cargadas: {len(reglas_cat_maestro)} categorías | "
        f"{len(dicc_marcas)} marcas en diccionario.",
        flush=True,
    )

    total_auditadas = 0
    total_revision = 0
    total_marcas_0tok = 0
    total_marcas_gemini = 0
    total_marcas_rescatadas = 0
    total_cats_0tok = 0
    total_cats_gemini = 0
    propuestas_marcas = 0
    propuestas_cats = 0
    scrapers_propuestos: List[str] = []
    ronda = 0

    while (time.monotonic() - inicio) < (limite_seg - 65):
        pendientes = leer_productos_pendientes_auditoria(limite=FILAS_POR_RONDA)

        if not pendientes:
            restante = int((limite_seg - 65) - (time.monotonic() - inicio))
            if restante <= 50:
                print("[CIERRE] Ventana completada sin más pendientes.", flush=True)
                break
            print(
                f"[ESPERA ACTIVA] 0 pendientes reclamables. Reintentando en 45s "
                f"(quedan {restante}s)...",
                flush=True,
            )
            time.sleep(45)
            continue

        ronda += 1
        print(f"\n[RONDA #{ronda}] Procesando {len(pendientes)} productos reclamados...", flush=True)

        mapa_marcas, stats_m_tienda, res_m = auditar_y_normalizar_marcas(
            pendientes, dicc_marcas, marcas_canonicas
        )
        total_marcas_0tok += res_m["0_tokens"]
        total_marcas_gemini += res_m["gemini_grupos"]
        total_marcas_rescatadas += res_m["rescatadas_nombre"]
        propuestas_marcas += res_m["reglas_propuestas"]

        mapa_cats, stats_c_tienda, res_c = normalizar_categorias_lote(
            pendientes, mapa_marcas, reglas_cat_maestro
        )
        total_cats_0tok += res_c["0_tokens"]
        total_cats_gemini += res_c["gemini_bloques"] + res_c["gemini_url_fila"]
        propuestas_cats += res_c["reglas_propuestas"]

        payload_update: List[Dict[str, Any]] = []
        filas_revision: List[Dict[str, Any]] = []
        for item in pendientes:
            product_id = str(item["id"])
            brand = mapa_marcas.get(product_id)
            category = mapa_cats.get(product_id)
            if not brand or not category:
                missing = []
                if not brand:
                    missing.append("marca")
                if not category:
                    missing.append("categoria")
                filas_revision.append({
                    "id": product_id,
                    "_audit_claim_token": item["_audit_claim_token"],
                    "motivo": "Clasificación no aprobada por validadores: " + ", ".join(missing),
                })
                continue

            presentation, unit = extraer_presentacion_unidad(str(item.get("nombre") or "").strip())
            payload_update.append({
                "id": product_id,
                "_audit_claim_token": item["_audit_claim_token"],
                "ean": str(item.get("ean") or ""),
                "marca_norm": brand,
                "norm_cat1": category[0],
                "norm_cat2": category[1],
                "presentacion": presentation,
                "unidad": unit,
            })

        saved = actualizar_productos_auditados(payload_update)
        reviewed = marcar_productos_revision(filas_revision)
        total_auditadas += saved
        total_revision += reviewed

        scraper_suggestions = registrar_aprendizaje_y_parchear_scrapers(stats_m_tienda, stats_c_tienda)
        scrapers_propuestos.extend(scraper_suggestions)

        print(
            f"  -> Auditados: {saved} | En revisión: {reviewed} | "
            f"Marcas (maestro: {res_m['0_tokens']}, Gemini: {res_m['gemini_grupos']}, "
            f"extracción: {res_m['rescatadas_nombre']}) | "
            f"Categorías (maestro: {res_c['0_tokens']}, Gemini: "
            f"{res_c['gemini_bloques'] + res_c['gemini_url_fila']}, "
            f"sin clasificar: {res_c['sin_clasificar']})",
            flush=True,
        )

    duration_min = round((time.monotonic() - inicio) / 60.0, 1)
    gemini_stats = estadisticas_gemini()

    if total_auditadas > 0 or total_revision > 0 or scrapers_propuestos:
        suggestions = (
            f"\n🧬 <b>Scrapers con propuesta pendiente:</b> "
            f"{esc_html(', '.join(dict.fromkeys(scrapers_propuestos)))}"
            if scrapers_propuestos
            else ""
        )
        enviar_telegram(
            "🧹 <b>Auditoría y Normalización Cloud completada</b>\n"
            f"⏱️ <b>Duración:</b> {duration_min} min | "
            f"<b>Auditados:</b> {total_auditadas:,} | <b>En revisión:</b> {total_revision:,}\n"
            f"🏷️ <b>Marcas:</b> {total_marcas_0tok:,} por maestro | "
            f"{total_marcas_gemini:,} validadas por Gemini | "
            f"{total_marcas_rescatadas:,} extraídas con evidencia | "
            f"{propuestas_marcas:,} propuestas\n"
            f"🗂️ <b>Categorías:</b> {total_cats_0tok:,} por maestro | "
            f"{total_cats_gemini:,} validadas por Gemini | {propuestas_cats:,} propuestas\n"
            f"🧠 <b>Gemini:</b> {gemini_stats['llamadas']} llamadas | "
            f"In: {gemini_stats['tokens_in']:,} / Out: {gemini_stats['tokens_out']:,} tokens"
            f"{suggestions}"
        )


if __name__ == "__main__":
    try:
        ejecutar_auditoria_cloud()
    except Exception as exc:
        print(f"[ERROR CRÍTICO] {type(exc).__name__}: {exc}", flush=True)
        if isinstance(exc, RuntimeError) and "Aplique supabase/migrations/20261215_auditoria_queue_v2.sql" in str(exc):
            print("[CONFIGURACIÓN REQUERIDA] La cola atómica todavía no está instalada; no se solicitará un parche de IA.", flush=True)
        else:
            _applied, detail = intentar_autoreparacion(exc)
            print(f"[AUTOREPAIR - PROPUESTA, NO APLICADA] {detail}", flush=True)
        raise
