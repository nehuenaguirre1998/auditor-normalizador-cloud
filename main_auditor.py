import time
from typing import Any, Dict, List, Set

from auditor.memoria_aprendizaje import registrar_observaciones_aprendizaje
from auditor.extractor_unidad import extraer_presentacion_unidad
from auditor.normalizador_categorias import normalizar_categorias_lote
from auditor.saneador_marcas import auditar_y_normalizar_marcas
from core.config import (
    AUDITOR_DRY_RUN,
    AUDITOR_ENABLE_LEARNING,
    AUDITOR_MAX_RONDAS,
    AUDITOR_PERSISTIR_REGLAS,
    FILAS_POR_RONDA,
    MAX_MINUTOS_CORRIDA,
)
from core.gemini_client import GeminiCooldownError, estadisticas_gemini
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
    if AUDITOR_MAX_RONDAS:
        print(f"[LIMITE] Máximo de rondas configurado: {AUDITOR_MAX_RONDAS}.", flush=True)
    print("==================================================================", flush=True)
    if AUDITOR_DRY_RUN:
        print("[DRY-RUN] Modo seguro: lectura y normalización habilitadas; todas las escrituras están bloqueadas.", flush=True)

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
    eans_omitidos_corrida: Set[str] = set()
    ronda = 0

    while (time.monotonic() - inicio) < (limite_seg - 65):
        # Limitar el tamaño del set de exclusión para evitar bloqueos de memoria y omisiones excesivas
        if len(eans_omitidos_corrida) > 500:
            eans_omitidos_corrida.clear()
        pendientes = leer_productos_pendientes_auditoria(
            limite=FILAS_POR_RONDA,
            excluir_eans=eans_omitidos_corrida,
        )

        if not pendientes:
            if AUDITOR_DRY_RUN:
                print("[DRY-RUN] No hay productos pendientes. Fin de la prueba.", flush=True)
                break
            restante = int((limite_seg - 65) - (time.monotonic() - inicio))
            if restante <= 50:
                print("[CIERRE] Ventana completada sin más pendientes.", flush=True)
                break
            print(f"[ESPERA ACTIVA] 0 pendientes. Escuchando nuevos productos en 45s (quedan {restante}s)...", flush=True)
            time.sleep(45)
            continue

        ronda += 1
        print(f"\n[RONDA #{ronda}] Procesando {len(pendientes)} productos sin auditar...", flush=True)

        mapa_marcas, stats_m_tienda, res_m = auditar_y_normalizar_marcas(
            pendientes, dicc_marcas, marcas_canonicas
        )
        total_marcas_0tok += res_m["0_tokens"]
        total_marcas_rescatadas += res_m["rescatadas_nombre"]
        nuevas_reglas_marca += res_m["reglas_nuevas"]

        mapa_cats, stats_c_tienda, res_c = normalizar_categorias_lote(
            pendientes, mapa_marcas, reglas_cat_maestro
        )
        total_cats_0tok += res_c["0_tokens"]
        total_cats_gemini += res_c["gemini_bloques"] + res_c["gemini_url_fila"]
        nuevas_reglas_cat += res_c["reglas_guardadas"]
        if res_c.get("rechazadas_semantica", 0):
            print(
                f"[VALIDACIÓN SEMÁNTICA] {res_c['rechazadas_semantica']} clasificaciones rechazadas; "
                "los productos permanecen pendientes y no se escriben.",
                flush=True,
            )

        payload_update: List[Dict[str, Any]] = []
        sin_decision = 0
        for it in pendientes:
            ean = str(it.get("ean") or "").strip()
            if not ean or ean not in mapa_marcas or ean not in mapa_cats:
                sin_decision += 1
                if ean:
                    eans_omitidos_corrida.add(ean)
                continue

            m_norm = str(mapa_marcas[ean] or "").strip()
            nc1, nc2 = mapa_cats[ean]
            nc1 = str(nc1 or "").strip()
            nc2 = str(nc2 or "").strip()
            if not m_norm or not nc1 or not nc2:
                sin_decision += 1
                eans_omitidos_corrida.add(ean)
                continue

            nombre = str(it.get("nombre") or "").strip()
            pres, unid = extraer_presentacion_unidad(nombre)
            payload_update.append(
                {
                    "ean": ean,
                    "marca_norm": m_norm,
                    "norm_cat1": nc1,
                    "norm_cat2": nc2,
                    "presentacion": pres,
                    "unidad": unid,
                }
            )

        if sin_decision:
            print(
                f"[PENDIENTES CONSERVADOS] {sin_decision} productos sin decisión completa "
                "de marca/categoría; permanecen sin auditar y se saltan en esta corrida.",
                flush=True,
            )
        guardados = actualizar_productos_auditados(payload_update) if payload_update else 0
        total_auditadas += guardados

        if not AUDITOR_DRY_RUN and AUDITOR_ENABLE_LEARNING:
            eans_con_decision_completa = {str(item["ean"]) for item in payload_update}
            filas_con_decision = [
                item for item in pendientes
                if str(item.get("ean") or "").strip() in eans_con_decision_completa
            ]
            registrar_observaciones_aprendizaje(filas_con_decision, mapa_marcas, mapa_cats)
        elif not AUDITOR_DRY_RUN:
            print("[MEMORIA] Aprendizaje observacional deshabilitado por configuración.", flush=True)

        if res_c["reglas_guardadas"] > 0 and AUDITOR_PERSISTIR_REGLAS:
            reglas_cat_maestro = cargar_plantillas_categorias_maestro()

        if AUDITOR_DRY_RUN:
            print(f"[DRY-RUN] Productos que habrían quedado listos para actualizar: {len(payload_update)}. No se escribió ninguno.", flush=True)
            break

        print(
            f"  -> Guardados: {guardados} | Marcas (0-tok: {res_m['0_tokens']}, rescatadas: {res_m['rescatadas_nombre']}) | "
            f"Cats (0-tok: {res_c['0_tokens']}, Gemini: {res_c['gemini_bloques'] + res_c['gemini_url_fila']})",
            flush=True,
        )

        if AUDITOR_MAX_RONDAS > 0 and ronda >= AUDITOR_MAX_RONDAS:
            print(f"[LIMITE] Se alcanzó el máximo de {AUDITOR_MAX_RONDAS} ronda(s). Fin de ejecución controlada.", flush=True)
            break

    duracion_min = round((time.monotonic() - inicio) / 60.0, 1)
    st_gem = estadisticas_gemini()

    if not AUDITOR_DRY_RUN and (total_auditadas > 0 or scrapers_parcheados):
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
        except GeminiCooldownError as exc:
            print(f"[COOLDOWN GEMINI] {exc}", flush=True)
            if AUDITOR_MAX_RONDAS > 0:
                raise
            if intento == 0:
                espera = exc.retry_after + 1
                print(
                    f"[REINTENTO] Esperando {int(espera)}s para que venza el cooldown antes de repetir.",
                    flush=True,
                )
                time.sleep(espera)
                continue
            raise
        except Exception as exc:
            print(f"[ERROR CRÍTICO INTENTO {intento + 1}/2] {exc}", flush=True)
            if AUDITOR_MAX_RONDAS > 0:
                raise
            if intento == 0:
                print(
                    "[REINTENTO] Se reintentará una vez sin parchear archivos en caliente.",
                    flush=True,
                )
                continue
            raise
