"""Informe de calidad, de solo lectura, para la memoria observacional del auditor.

Uso:
    python -m auditor.reporte_memoria
    python -m auditor.reporte_memoria --formato json --salida memoria-reporte.json
    python -m auditor.reporte_memoria --min-apariciones 10

No promueve observaciones a reglas ni escribe en Supabase.
"""
import argparse
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict

from auditor.memoria_aprendizaje import CLAVE_MEMORIA
from core.supabase_dual import cargar_estado_scrapers

VALORES_NO_INFORMATIVOS = {
    "", "n/a", "na", "null", "none", "undefined", "sin marca",
    "generica", "genérica", "generico", "genérico", "otros", "otro",
    "varios", "default", "sin categoria", "sin categoría",
}


def analizar_memoria(memoria: Any, min_apariciones: int = 5) -> Dict[str, Any]:
    """Resume recurrencia, conflictos y candidatos para revisión humana."""
    if min_apariciones < 1:
        raise ValueError("min_apariciones debe ser >= 1")
    eventos = memoria.get("eventos", {}) if isinstance(memoria, dict) else {}
    if not isinstance(eventos, dict):
        eventos = {}

    validos = []
    conflictos = defaultdict(set)
    por_campo = defaultdict(int)
    por_dominio = defaultdict(int)
    total_apariciones = 0

    for firma, evento in eventos.items():
        if not isinstance(evento, dict):
            continue
        campo = str(evento.get("campo") or "desconocido")
        dominio = str(evento.get("dominio") or "")
        origen = str(evento.get("valor_origen") or "").strip()
        resultado = str(evento.get("valor_resultado") or "").strip()
        try:
            apariciones = max(0, int(evento.get("apariciones") or 0))
        except (TypeError, ValueError):
            apariciones = 0
        if not resultado:
            continue
        item = {
            "firma": str(firma),
            "dominio": dominio,
            "campo": campo,
            "valor_origen": origen,
            "valor_resultado": resultado,
            "apariciones": apariciones,
            "primera_vez": evento.get("primera_vez"),
            "ultima_vez": evento.get("ultima_vez"),
            "estado": str(evento.get("estado") or "desconocido"),
        }
        validos.append(item)
        por_campo[campo] += 1
        por_dominio[dominio or "(sin dominio)"] += 1
        total_apariciones += apariciones
        conflictos[(dominio, campo, origen.casefold())].add(resultado.casefold())

    claves_conflictivas = {
        clave for clave, resultados in conflictos.items()
        if clave[2] and len(resultados) > 1
    }
    candidatos = []
    revisar = []
    for item in validos:
        clave = (item["dominio"], item["campo"], item["valor_origen"].casefold())
        motivos = []
        if item["apariciones"] < min_apariciones:
            motivos.append("recurrencia_insuficiente")
        if clave in claves_conflictivas:
            motivos.append("origen_con_resultados_distintos")
        if item["valor_origen"].casefold() in VALORES_NO_INFORMATIVOS:
            motivos.append("valor_origen_no_informativo")
        if item["valor_resultado"].casefold() in VALORES_NO_INFORMATIVOS:
            motivos.append("resultado_no_informativo")
        if item["estado"] != "observado_no_verificado":
            motivos.append("estado_no_esperado")
        if not motivos:
            candidatos.append(item)
        else:
            revisar.append({**item, "motivos": motivos})

    candidatos.sort(key=lambda x: (-x["apariciones"], x["dominio"], x["campo"], x["valor_origen"]))
    revisar.sort(key=lambda x: (-x["apariciones"], x["dominio"], x["campo"], x["valor_origen"]))
    return {
        "generado_en": datetime.now(timezone.utc).isoformat(),
        "fuente": CLAVE_MEMORIA,
        "solo_lectura": True,
        "umbral_apariciones": min_apariciones,
        "resumen": {
            "eventos_validos": len(validos),
            "apariciones_acumuladas": total_apariciones,
            "dominios": len(por_dominio),
            "por_campo": dict(sorted(por_campo.items())),
            "por_dominio": dict(sorted(por_dominio.items())),
            "candidatos_revision_humana": len(candidatos),
            "requieren_revision": len(revisar),
            "claves_origen_conflictivas": len(claves_conflictivas),
        },
        "candidatos_revision_humana": candidatos,
        "requieren_revision": revisar,
        "advertencia": (
            "Los candidatos solo superan filtros mecánicos de recurrencia y consistencia. "
            "Siguen siendo observaciones no verificadas: no son reglas aprobadas."
        ),
    }


def _markdown(reporte: Dict[str, Any]) -> str:
    r = reporte["resumen"]
    lineas = [
        "# Informe de calidad de memoria observacional",
        "",
        f"- Generado: {reporte['generado_en']}",
        f"- Fuente: {reporte['fuente']}",
        f"- Umbral: {reporte['umbral_apariciones']} apariciones",
        "- Modo: solo lectura",
        "",
        "## Resumen",
        "",
        f"- Eventos: {r['eventos_validos']}",
        f"- Apariciones acumuladas: {r['apariciones_acumuladas']}",
        f"- Dominios: {r['dominios']}",
        f"- Candidatos para revisión humana: {r['candidatos_revision_humana']}",
        f"- Eventos que requieren revisión: {r['requieren_revision']}",
        f"- Claves de origen conflictivas: {r['claves_origen_conflictivas']}",
        "",
        "### Distribución por campo",
        "",
    ]
    lineas.extend(f"- {campo}: {cantidad}" for campo, cantidad in r["por_campo"].items())
    lineas.extend(["", "## Candidatos para revisión humana", ""])
    if reporte["candidatos_revision_humana"]:
        lineas.extend([
            "| Dominio | Campo | Origen | Resultado | Apariciones | Última vez |",
            "|---|---|---|---|---:|---|",
        ])
        for x in reporte["candidatos_revision_humana"]:
            safe = lambda value: str(value or "").replace("|", "\\|").replace("\\n", " ")
            lineas.append(
                f"| {safe(x['dominio'])} | {safe(x['campo'])} | {safe(x['valor_origen'])} "
                f"| {safe(x['valor_resultado'])} | {x['apariciones']} | {safe(x['ultima_vez'])} |"
            )
    else:
        lineas.append("No hay candidatos que superen el umbral y los filtros actuales.")
    lineas.extend(["", "## Requieren revisión", ""])
    if reporte["requieren_revision"]:
        for x in reporte["requieren_revision"]:
            origen = x["valor_origen"].replace("\\n", " ").replace("\\r", " ")
            resultado = x["valor_resultado"].replace("\\n", " ").replace("\\r", " ")
            motivos = ", ".join(x["motivos"])
            lineas.append(
                f"- {x['dominio']} · {x['campo']}: {origen!r} → {resultado!r} "
                f"({x['apariciones']} apariciones; {motivos})"
            )
    else:
        lineas.append("No se detectaron observaciones que requieran revisión.")
    lineas.extend(["", "## Advertencia", "", reporte["advertencia"], ""])
    return "\\n".join(lineas)


def main() -> int:
    parser = argparse.ArgumentParser(description="Genera un informe de solo lectura de la memoria observacional.")
    parser.add_argument("--min-apariciones", type=int, default=5)
    parser.add_argument("--formato", choices=("markdown", "json"), default="markdown")
    parser.add_argument("--salida", help="Ruta opcional; por defecto imprime en stdout.")
    args = parser.parse_args()

    memoria = cargar_estado_scrapers(CLAVE_MEMORIA)
    if not isinstance(memoria, dict) or not isinstance(memoria.get("eventos"), dict):
        parser.error(
            "No se pudo leer la memoria compartida de Supabase. "
            "Verificá SUPABASE_SCRAPERS_URL y SUPABASE_SCRAPERS_KEY; no se usa el respaldo local como si fuera cloud."
        )
    reporte = analizar_memoria(memoria, args.min_apariciones)
    contenido = json.dumps(reporte, ensure_ascii=False, indent=2) if args.formato == "json" else _markdown(reporte)
    if args.salida:
        Path(args.salida).write_text(contenido + "\n", encoding="utf-8")
    else:
        print(contenido)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
