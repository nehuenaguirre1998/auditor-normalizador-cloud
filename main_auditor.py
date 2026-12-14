import time
from datetime import datetime, timezone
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
)


def ejecutar_auditoria_cloud() -> None:
    inicio = time.monotonic()
    limite_seg = MAX_MINUTOS_CORRIDA * 60

    print("==================================================================", flush=True)
    print(f"AUDITOR Y NORMALIZADOR CLOUD INICIADO | Tope: {MAX_MINUTOS_CORRIDA}m", flush=True)
    print("==================================================================", flush=True)

    reglas_cat_maestro = cargar_plantillas_categorias_maestro()
    dicc_marcas, marcas_canonicas = cargar_diccionario_marcas_maestro()
    print(
        f"[MAESTRO] Plantillas cargadas: {len(reglas_cat_maestro)} categorías | "
        f"{len(dicc_marcas)} marcas en diccionario.",
        flush=True,
    )

    total_auditadas = 0
    total_marcas_0tok = 0
    total_marcas_rescatadas = 0
    total_cats_0tok = 0
    total_cats_gemini = 0
    nuevas_reglas_cat = 0
    nuevas_reglas_marca = 0
    scrapers_parcheados: List[str] = []
    ronda = 0

    while (time.monotonic() - inicio) < (limite_seg - 60):
        ronda += 1
        pendientes = leer_productos_pendientes_auditoria(limite=FILAS_POR_RONDA)
        if not pendientes:
            print("[OK] No quedan productos pendientes de auditoría en Supabase Scrapers.", flush=True)
            break

        print(f"\n[RONDA #{ronda}] Procesando {len(pendientes)} productos sin auditar...", flush=True)

        # 1) Auditar y sanear marcas
        mapa_marcas, stats_m_tienda, res_m = auditar_y_normalizar_marcas(
            pendientes, dicc_marcas, marcas_canonicas
        )
        total_marcas_0tok += res_m["0_tokens"]
        total_marcas_rescatadas += res_m["rescatadas_nombre"]
        nuevas_reglas_marca += res_m["reglas_nuevas"]

        # 2) Normalizar cat1 y cat2 usando plantillas de Supabase Maestro + Gemini + URL
        mapa_cats, stats_c_tienda, res_c = normalizar_categorias_lote(
            pendientes, mapa_marcas, reglas_cat_maestro
        )
        total_cats_0tok += res_c["0_tokens"]
        total_cats_gemini += res_c["gemini_bloques"] + res_c["gemini_url_fila"]
        nuevas_reglas_cat += res_c["reglas_guardadas"]

        # 3) Armar lote limpio con presentación/unidad y guardar en Supabase Scrapers
        ahora_iso = datetime.now(timezone.utc).isoformat()
        payload_update: List[Dict[str, Any]] = []
        for it in pendientes:
            ean = it["ean"]
            nombre = str(it.get("nombre") or "").strip()
            pres, unid = extraer_presentacion_unidad(nombre)
            nc1, nc2 = mapa_cats.get(ean, ("Almacén", "Varios"))
            m_norm = mapa_marcas.get(ean, str(it.get("marca") or "").strip() or "SIN MARCA")

            payload_update.append(
                {
                    "ean": ean,
                    "nombre": nombre,
                    "marca": it.get("marca"),
                    "marca_norm": m_norm,
                    "cat1": it.get("cat1"),
                    "cat2": it.get("cat2"),
                    "norm_cat1": nc1,
                    "norm_cat2": nc2,
                    "presentacion": pres,
                    "unidad": unid,
                    "precio": it.get("precio"),
                    "url": it.get("url"),
                    "tienda": it.get("tienda"),
                    "scraped_at": it.get("scraped_at"),
                    "auditado": True,
                    "auditado_at": ahora_iso,
                }
            )

        guardados = actualizar_productos_auditados(payload_update)
        total_auditadas += guardados

        # 4) Evolucionar memoria_patrones y parchear scrapers con alta tasa de error
        parches = registrar_aprendizaje_y_parchear_scrapers(stats_m_tienda, stats_c_tienda)
        scrapers_parcheados.extend(parches)

        # Recargar plantillas recién aprendidas para la siguiente ronda
        if res_c["reglas_guardadas"] > 0:
            reglas_cat_maestro = cargar_plantillas_categorias_maestro()

        print(
            f"  -> Guardados: {guardados} | Marcas (0-tok: {res_m['0_tokens']}, rescatadas: {res_m['rescatadas_nombre']}) | "
            f"Cats (0-tok: {res_c['0_tokens']}, Gemini: {res_c['gemini_bloques'] + res_c['gemini_url_fila']})",
            flush=True,
        )

    duracion_min = round((time.monotonic() - inicio) / 60.0, 1)
    st_gem = estadisticas_gemini()

    if total_auditadas > 0 or scrapers_parcheados:
        parches_txt = (
            f"\n🧬 <b>Scrapers parcheados en nube:</b> {esc_html(', '.join(dict.fromkeys(scrapers_parcheados)))}"
            if scrapers_parcheados
            else ""
        )
        enviar_telegram(
            f"🧹 <b>Auditoría y Normalización Cloud Completada</b>\n"
            f"⏱️ <b>Duración:</b> {duracion_min} min | <b>Filas auditadas:</b> {total_auditadas:,}\n"
            f"🏷️ <b>Marcas:</b> {total_marcas_0tok:,} por diccionario | {total_marcas_rescatadas:,} rescatadas del nombre (+{nuevas_reglas_marca} reglas)\n"
            f"🗂️ <b>Categorías:</b> {total_cats_0tok:,} por plantilla (0 tokens) | {total_cats_gemini:,} por Gemini (+{nuevas_reglas_cat} reglas)\n"
            f"🧠 <b>Gemini:</b> {st_gem['llamadas']} llamadas | In: {st_gem['tokens_in']:,} / Out: {st_gem['tokens_out']:,} tokens"
            f"{parches_txt}"
        )


if __name__ == "__main__":
    for intento in range(2):
        try:
            ejecutar_auditoria_cloud()
            break
        except Exception as exc:
            print(f"[ERROR CRÍTICO INTENTO {intento + 1}/2] {exc}", flush=True)
            if intento == 0:
                ok, detalle = intentar_autoreparacion(exc)
                print(f"[AUTOREPAIR] {detalle}", flush=True)
                if ok:
                    continue
            raise