import json
import re
from collections import defaultdict
from typing import Any, Dict, List, Tuple

from pydantic import BaseModel, Field

from auditor.extractor_unidad import slug_texto
from core.config import MARCAS_BASURA_OBVIAS
from core.gemini_client import consultar_gemini
from core.supabase_dual import guardar_reglas_marcas_maestro


class VeredictoGrupoMarca(BaseModel):
    id: int
    accion: str = Field(description="'VALIDA' si es una marca real, o 'EXTRAER_DE_NOMBRE' si es ruido/tipo de producto")
    marca_canonica: str = Field(default="", description="Si accion='VALIDA', nombre limpio oficial de la marca (ej. 'Coca-Cola', 'La Serenísima')")


class PlanGruposMarcas(BaseModel):
    veredictos: List[VeredictoGrupoMarca]


class MarcaExtraidaProducto(BaseModel):
    ean: str
    marca_real: str = Field(description="Marca comercial real extraída del nombre/URL, o 'SIN MARCA' si no figura")


class PlanMarcasIndividuales(BaseModel):
    resultados: List[MarcaExtraidaProducto]


def _es_marca_ruido_obvio(raw_marca: str) -> bool:
    m = slug_texto(raw_marca)
    if m in MARCAS_BASURA_OBVIAS or len(m) <= 1:
        return True
    if re.fullmatch(r"[\d.,/\-xX\s]+", m):
        return True
    return False


def auditar_y_normalizar_marcas(
    filas: List[Dict[str, Any]],
    dicc_marcas_maestro: Dict[str, str],
    marcas_canonicas: List[str],
) -> Tuple[Dict[str, str], Dict[str, Dict[str, int]], Dict[str, int]]:
    """
    Devuelve:
      - mapa_ean_a_marca_limpia: {ean: marca_norm}
      - stats_por_tienda: {tienda: {"total": N, "sucias": K}}
      - resumen: {"0_tokens": X, "gemini_grupos": Y, "rescatadas_nombre": Z, "reglas_nuevas": W}
    """
    mapa_ean_marca: Dict[str, str] = {}
    stats_tienda: Dict[str, Dict[str, int]] = defaultdict(lambda: {"total": 0, "sucias": 0})
    resumen = {"0_tokens": 0, "gemini_grupos": 0, "rescatadas_nombre": 0, "reglas_nuevas": 0}

    grupos: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for f in filas:
        ean = str(f.get("ean") or "").strip()
        tienda = str(f.get("tienda") or "").strip()
        raw_m = str(f.get("marca") or "").strip()
        stats_tienda[tienda]["total"] += 1
        grupos[raw_m].append(f)

    pendientes_evaluar_grupo: List[Tuple[str, List[Dict[str, Any]]]] = []
    filas_para_extraer_de_nombre: List[Dict[str, Any]] = []
    reglas_nuevas_maestro: List[Dict[str, str]] = []

    for raw_m, items in grupos.items():
        clave_low = raw_m.strip().lower()
        if clave_low in dicc_marcas_maestro:
            canon = dicc_marcas_maestro[clave_low]
            for it in items:
                mapa_ean_marca[it["ean"]] = canon
                resumen["0_tokens"] += 1
        elif _es_marca_ruido_obvio(raw_m):
            for it in items:
                stats_tienda[str(it.get("tienda") or "")]["sucias"] += 1
                filas_para_extraer_de_nombre.append(it)
        else:
            pendientes_evaluar_grupo.append((raw_m, items))

    # 1) Evaluar en lote los grupos de marcas desconocidas (ahorro masivo de tokens)
    for i in range(0, len(pendientes_evaluar_grupo), 60):
        lote_g = pendientes_evaluar_grupo[i : i + 60]
        payload = []
        for idx, (raw_m, items) in enumerate(lote_g):
            payload.append(
                {
                    "id": idx,
                    "marca_cruda": raw_m,
                    "cantidad": len(items),
                    "ejemplos_nombres": [str(x.get("nombre") or "")[:90] for x in items[:3]],
                }
            )

        prompt = (
            "Eres un auditor de catálogos de supermercados y farmacias de Argentina.\n"
            "Muchos scrapers extrajeron por error la primera palabra del título como `marca_cruda` "
            "(ej: 'Gaseosa', 'Pack', 'Combo', 'Oferta', 'Galletitas', '2x1', 'Sin', 'La').\n"
            "Para cada grupo evaluado:\n"
            "- Si `marca_cruda` ES una marca comercial real (aunque esté en mayúsculas o sin tildes), devolvé `accion='VALIDA'` y su `marca_canonica` limpia (ej. 'COCA COLA' -> 'Coca-Cola', 'LA SERENISIMA' -> 'La Serenísima').\n"
            "- Si `marca_cruda` NO es una marca (es tipo de producto, promo, adjetivo o palabra suelta), devolvé `accion='EXTRAER_DE_NOMBRE'`.\n\n"
            f"MARCAS_CONOCIDAS_REFERENCIA: {', '.join(marcas_canonicas[:180])}\n\n"
            f"GRUPOS:\n{json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}"
        )

        raw_json, _ = consultar_gemini(prompt, schema_cls=PlanGruposMarcas)
        plan = PlanGruposMarcas.model_validate_json(raw_json)

        vistos = set()
        for v in plan.veredictos:
            if v.id < 0 or v.id >= len(lote_g) or v.id in vistos:
                continue
            vistos.add(v.id)
            raw_m, items = lote_g[v.id]

            if v.accion == "VALIDA" and v.marca_canonica.strip():
                canon = v.marca_canonica.strip()
                dicc_marcas_maestro[raw_m.lower()] = canon
                reglas_nuevas_maestro.append({"raw_marca": raw_m, "norm_marca": canon})
                for it in items:
                    mapa_ean_marca[it["ean"]] = canon
                    resumen["gemini_grupos"] += 1
            elif v.accion == "EXTRAER_DE_NOMBRE":
                for it in items:
                    stats_tienda[str(it.get("tienda") or "")]["sucias"] += 1
                    filas_para_extraer_de_nombre.append(it)
            # Un veredicto ausente o inválido no se convierte en una marca inventada.

        # Los grupos sin respuesta completa quedan pendientes; no se usa la marca cruda
        # como si hubiera sido validada.

    # 2) Para los productos cuya marca cruda era ruido, extraer la marca real desde el nombre
    for j in range(0, len(filas_para_extraer_de_nombre), 55):
        sub = filas_para_extraer_de_nombre[j : j + 55]
        items_p = [
            {
                "ean": it["ean"],
                "nombre": str(it.get("nombre") or "")[:140],
                "marca_erronea": str(it.get("marca") or ""),
                "url": str(it.get("url") or "")[:140],
            }
            for it in sub
        ]

        prompt_ind = (
            "Extraé la `marca_real` comercial de cada producto argentino a partir de su `nombre` y `url`.\n"
            "Ignorá el campo `marca_erronea` porque el scraper capturó ruido.\n"
            "Normalizá la marca en formato limpio (ej. 'Coca-Cola', 'Arcor', 'Marolio', 'Bagley', 'Unilever').\n"
            "Si el nombre realmente no contiene ninguna marca comercial identificable, devolvé exactamente 'SIN MARCA'.\n\n"
            f"PRODUCTOS:\n{json.dumps(items_p, ensure_ascii=False, separators=(',', ':'))}"
        )

        raw_ind, _ = consultar_gemini(prompt_ind, schema_cls=PlanMarcasIndividuales)
        plan_ind = PlanMarcasIndividuales.model_validate_json(raw_ind)
        por_ean = {r.ean: r.marca_real.strip() for r in plan_ind.resultados if r.ean}

        for it in sub:
            ean = it["ean"]
            m_real = por_ean.get(ean, "").strip()
            if not m_real:
                # Respuesta incompleta: dejar el producto sin decisión para que siga pendiente.
                continue
            if slug_texto(m_real) in MARCAS_BASURA_OBVIAS:
                m_real = "SIN MARCA"
            mapa_ean_marca[ean] = m_real
            resumen["rescatadas_nombre"] += 1

    if reglas_nuevas_maestro:
        resumen["reglas_nuevas"] = guardar_reglas_marcas_maestro(reglas_nuevas_maestro)

    return mapa_ean_marca, stats_tienda, resumen