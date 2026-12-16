import json
import re
from collections import defaultdict
from typing import Any, Dict, List, Tuple
from urllib.parse import unquote, urlparse

from pydantic import BaseModel, Field

from auditor.extractor_unidad import singular_basico, slug_texto
from core.config import CATEGORIAS_BASURA, RUBROS_MAESTROS
from core.gemini_client import consultar_gemini
from core.supabase_dual import guardar_reglas_categorias_maestro

_MAPA_RUBROS_SLUG: Dict[str, str] = {slug_texto(r): r for r in RUBROS_MAESTROS}


class VeredictoBucketCat(BaseModel):
    id: int
    accion: str = Field(
        description="'MAPEAR_BLOQUE' si todo el grupo pertenece al mismo rubro/subrubro, o 'AUDITAR_FILA_POR_FILA' si es genérico/mezclado (ej. 'Tienda', 'Inicio', 'General')"
    )
    norm_cat1: str = Field(default="")
    norm_cat2: str = Field(default="")


class PlanBucketsCat(BaseModel):
    veredictos: List[VeredictoBucketCat]


class VeredictoFilaCat(BaseModel):
    ean: str
    norm_cat1: str
    norm_cat2: str


class PlanFilasCat(BaseModel):
    resultados: List[VeredictoFilaCat]


def _resolver_rubro_maestro(valor: str) -> str:
    limpio = str(valor or "").strip()
    if not limpio:
        return ""
    if limpio in RUBROS_MAESTROS:
        return limpio
    s = slug_texto(limpio)
    if s in _MAPA_RUBROS_SLUG:
        return _MAPA_RUBROS_SLUG[s]
    if len(s) >= 5:
        for rubro_slug, rubro_canon in _MAPA_RUBROS_SLUG.items():
            if rubro_slug.startswith(s) or s.startswith(rubro_slug):
                return rubro_canon
    return ""


def construir_diccionarios_categorias(
    reglas_maestro: List[Dict[str, Any]],
) -> Tuple[
    Dict[Tuple[str, str], Tuple[str, str]],
    Dict[Tuple[str, str], Tuple[str, str]],
    Dict[str, List[str]],
]:
    exacto: Dict[Tuple[str, str], Tuple[str, str]] = {}
    fuzzy: Dict[Tuple[str, str], Tuple[str, str]] = {}
    arbol: Dict[str, set] = {r: set() for r in RUBROS_MAESTROS}

    for r in reglas_maestro:
        nc1 = _resolver_rubro_maestro(str(r.get("norm_cat1") or ""))
        nc2 = str(r.get("norm_cat2") or "").strip()
        if not nc1 or not nc2 or _es_categoria_basura_o_ambigua(nc1, nc2):
            continue
        rc1 = str(r.get("raw_cat1") or "").strip()
        rc2 = str(r.get("raw_cat2") or "").strip()
        rc3 = str(r.get("raw_cat3") or "").strip()

        arbol[nc1].add(nc2)
        if not rc3:
            exacto[(rc1, rc2)] = (nc1, rc2)
            fuzzy[(slug_texto(rc1), slug_texto(rc2))] = (nc1, rc2)
        else:
            exacto.setdefault((rc1, rc2), (nc1, rc2))
            fuzzy.setdefault((slug_texto(rc1), slug_texto(rc2)), (nc1, nc2))

    arbol_ordenado = {k: sorted(v, key=lambda x: slug_texto(x)) for k, v in arbol.items()}
    return exacto, fuzzy, arbol_ordenado


def _canonicalizar_subcat(c1: str, c2_raw: str, arbol: Dict[str, List[str]]) -> str:
    limpio = re.sub(r"\s+", " ", (c2_raw or "").strip())
    if not limpio:
        return ""
    existentes = arbol.get(c1, [])
    k_new = slug_texto(limpio)
    s_new = singular_basico(limpio)
    for ex in existentes:
        if slug_texto(ex) == k_new or singular_basico(ex) == s_new:
            return ex
    return limpio[0].upper() + limpio[1:]


def _extraer_breadcrumb_url(url: str) -> str:
    """Extrae pistas semánticas directamente del path/slug de la URL sin bloquear con HTTP."""
    if not url:
        return ""
    try:
        path = unquote(urlparse(url).path or "")
        segmentos = [
            re.sub(r"[-_]+", " ", seg).strip()
            for seg in path.split("/")
            if seg and seg.lower() not in {"producto", "productos", "product", "products", "p", "item", "tienda", "shop", "catalogo"}
            and not seg.isdigit()
        ]
        return " > ".join(segmentos)[:220]
    except Exception:
        return ""


def _es_categoria_basura_o_ambigua(c1: str, c2: str) -> bool:
    s1 = slug_texto(c1)
    s2 = slug_texto(c2)
    return s1 in CATEGORIAS_BASURA or s2 in CATEGORIAS_BASURA


def _motivo_incoherencia_categoria(nombre: str, c1: str, c2: str) -> str:
    """Detecta solo contradicciones producto-subcategoría de alta confianza."""
    producto = slug_texto(nombre)
    rubro = slug_texto(c1)
    subcategoria = slug_texto(c2)
    if "aspiradora" in producto and rubro == slug_texto("Electro y Tecnología") and subcategoria in {
        slug_texto("Electrodomésticos de Cocina"), slug_texto("Electrodomésticos Cocina")
    }:
        return "aspiradora_en_electrodomesticos_de_cocina"
    if (("trapo de piso" in producto or ("trapo" in producto and "piso" in producto))
        and rubro == slug_texto("Limpieza")
        and subcategoria == slug_texto("Limpieza de Baño")):
        return "trapo_de_piso_en_limpieza_de_bano"
    return ""


def normalizar_categorias_lote(
    filas: List[Dict[str, Any]],
    mapa_marcas: Dict[str, str],
    reglas_maestro: List[Dict[str, Any]],
) -> Tuple[Dict[str, Tuple[str, str]], Dict[str, Dict[str, int]], Dict[str, int]]:
    exacto, fuzzy, arbol = construir_diccionarios_categorias(reglas_maestro)
    mapa_ean_cats: Dict[str, Tuple[str, str]] = {}
    stats_tienda: Dict[str, Dict[str, int]] = defaultdict(lambda: {"total": 0, "basura_cat": 0})
    resumen = {"0_tokens": 0, "gemini_bloques": 0, "gemini_url_fila": 0, "reglas_guardadas": 0, "rechazadas_semantica": 0}

    grupos: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for f in filas:
        c1 = str(f.get("cat1") or "").strip()
        c2 = str(f.get("cat2") or "").strip()
        tienda = str(f.get("tienda") or "").strip()
        stats_tienda[tienda]["total"] += 1
        if _es_categoria_basura_o_ambigua(c1, c2) or "/" in c2 or ">" in c2:
            stats_tienda[tienda]["basura_cat"] += 1
        grupos[(c1, c2)].append(f)

    pendientes_buckets: List[Tuple[Tuple[str, str], List[Dict[str, Any]]]] = []
    filas_individuales: List[Dict[str, Any]] = []
    reglas_nuevas_maestro: List[Dict[str, str]] = []

    for (rc1, rc2), items in grupos.items():
        fkey = (slug_texto(rc1), slug_texto(rc2))
        if (rc1, rc2) in exacto:
            par = exacto[(rc1, rc2)]
            for it in items:
                mapa_ean_cats[it["ean"]] = par
                resumen["0_tokens"] += 1
        elif fkey in fuzzy:
            par = fuzzy[fkey]
            if any(_motivo_incoherencia_categoria(str(it.get("nombre") or ""), par[0], par[1]) for it in items):
                filas_individuales.extend(items)
            else:
                reglas_nuevas_maestro.append(
                    {"raw_cat1": rc1, "raw_cat2": rc2, "raw_cat3": "", "norm_cat1": par[0], "norm_cat2": par[1]}
                )
                for it in items:
                    mapa_ean_cats[it["ean"]] = par
                    resumen["0_tokens"] += 1
        elif _es_categoria_basura_o_ambigua(rc1, rc2):
            filas_individuales.extend(items)
        else:
            pendientes_buckets.append(((rc1, rc2), items))

    lineas_arbol = []
    for rubro in RUBROS_MAESTROS:
        subs = arbol.get(rubro, [])
        lineas_arbol.append(f"- {rubro}: {', '.join(subs)}" if subs else f"- {rubro}")
    texto_arbol = "\n".join(lineas_arbol)

    # 1) Clasificar buckets nuevos en bloques de 55
    for i in range(0, len(pendientes_buckets), 55):
        lote_b = pendientes_buckets[i : i + 55]
        payload_b = []
        for idx, ((rc1, rc2), items) in enumerate(lote_b):
            payload_b.append(
                {
                    "id": idx,
                    "cat1": rc1,
                    "cat2": rc2,
                    "cantidad": len(items),
                    "ejemplos": [
                        f"{str(x.get('nombre') or '')[:75]} ({mapa_marcas.get(x['ean'], '')})"
                        for x in items[:3]
                    ],
                }
            )

        prompt_b = (
            "Eres un clasificador maestro de retail/supermercados de Argentina.\n"
            "Mapeá cada grupo `(cat1, cat2)` a `(norm_cat1, norm_cat2)` usando nuestro CATÁLOGO MAESTRO.\n"
            "REGLAS:\n"
            "1. `norm_cat1` DEBE pertenecer estrictamente a la lista de rubros del Catálogo Maestro.\n"
            "2. Reutilizá exactamente las subcategorías `norm_cat2` ya existentes en el Catálogo Maestro cuando apliquen; no crees sinónimos ni singular/plural duplicados.\n"
            "3. Si el grupo mezcla productos de rubros distintos o tiene navegación basura (`Tienda`, `Inicio`, `Todos`, `General`), devolvé `accion='AUDITAR_FILA_POR_FILA'`.\n\n"
            f"CATÁLOGO MAESTRO:\n{texto_arbol}\n\n"
            f"GRUPOS:\n{json.dumps(payload_b, ensure_ascii=False, separators=(',', ':'))}"
        )

        raw_b, _ = consultar_gemini(prompt_b, schema_cls=PlanBucketsCat)
        plan_b = PlanBucketsCat.model_validate_json(raw_b)

        vistos = set()
        for v in plan_b.veredictos:
            if v.id < 0 or v.id >= len(lote_b) or v.id in vistos:
                continue
            vistos.add(v.id)
            (rc1, rc2), items = lote_b[v.id]
            nc1_resuelto = _resolver_rubro_maestro(v.norm_cat1)

            if (
                v.accion == "MAPEAR_BLOQUE"
                and nc1_resuelto
                and v.norm_cat2.strip()
                and slug_texto(v.norm_cat2) not in CATEGORIAS_BASURA
            ):
                nc1 = nc1_resuelto
                nc2 = _canonicalizar_subcat(nc1, v.norm_cat2, arbol)
                if any(_motivo_incoherencia_categoria(str(it.get("nombre") or ""), nc1, nc2) for it in items):
                    filas_individuales.extend(items)
                    continue
                arbol.setdefault(nc1, [])
                if nc2 not in arbol[nc1]:
                    arbol[nc1].append(nc2)

                reglas_nuevas_maestro.append(
                    {"raw_cat1": rc1, "raw_cat2": rc2, "raw_cat3": "", "norm_cat1": nc1, "norm_cat2": nc2}
                )
                for it in items:
                    mapa_ean_cats[it["ean"]] = (nc1, nc2)
                    resumen["gemini_bloques"] += 1
            else:
                filas_individuales.extend(items)

        for idx, ((_rc1, _rc2), items) in enumerate(lote_b):
            if idx not in vistos:
                filas_individuales.extend(items)

    # 2) Productos sin categoría previa o de buckets ambiguos: lotes de 60 sin bloqueo HTTP
    for j in range(0, len(filas_individuales), 60):
        sub = filas_individuales[j : j + 60]
        items_f = []
        for it in sub:
            ean = it["ean"]
            url = str(it.get("url") or "")
            items_f.append(
                {
                    "ean": ean,
                    "nombre": str(it.get("nombre") or "")[:130],
                    "marca": mapa_marcas.get(ean, ""),
                    "pista_url": _extraer_breadcrumb_url(url),
                }
            )

        prompt_f = (
            "Clasificá cada producto individual en `(norm_cat1, norm_cat2)` usando su `nombre`, `marca` y `pista_url`.\n"
            "Usá estrictamente los rubros del CATÁLOGO MAESTRO y reutilizá sus subcategorías existentes.\n\n"
            f"CATÁLOGO MAESTRO:\n{texto_arbol}\n\n"
            f"PRODUCTOS:\n{json.dumps(items_f, ensure_ascii=False, separators=(',', ':'))}"
        )

        raw_f, _ = consultar_gemini(prompt_f, schema_cls=PlanFilasCat)
        plan_f = PlanFilasCat.model_validate_json(raw_f)
        por_ean = {r.ean: r for r in plan_f.resultados if r.ean}

        for it in sub:
            ean = it["ean"]
            res_f = por_ean.get(ean)
            nc1_resuelto = _resolver_rubro_maestro(res_f.norm_cat1) if res_f else ""
            if (
                res_f
                and nc1_resuelto
                and res_f.norm_cat2.strip()
                and slug_texto(res_f.norm_cat2) not in CATEGORIAS_BASURA
            ):
                nc1 = nc1_resuelto
                nc2 = _canonicalizar_subcat(nc1, res_f.norm_cat2, arbol)
                if _motivo_incoherencia_categoria(str(it.get("nombre") or ""), nc1, nc2):
                    resumen["rechazadas_semantica"] += 1
                    continue
                mapa_ean_cats[ean] = (nc1, nc2)
                resumen["gemini_url_fila"] += 1

    nombres_por_ean = {str(f.get("ean") or ""): str(f.get("nombre") or "") for f in filas}
    for ean, (nc1, nc2) in list(mapa_ean_cats.items()):
        if _motivo_incoherencia_categoria(nombres_por_ean.get(ean, ""), nc1, nc2):
            mapa_ean_cats.pop(ean, None)
            resumen["rechazadas_semantica"] += 1

    if reglas_nuevas_maestro:
        resumen["reglas_guardadas"] = guardar_reglas_categorias_maestro(reglas_nuevas_maestro)

    return mapa_ean_cats, stats_tienda, resumen
