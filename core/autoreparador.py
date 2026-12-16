
import os
import re
import shutil
import traceback
from datetime import datetime
from typing import Optional, Tuple

from pydantic import BaseModel, Field

from core.config import AUDITOR_DRY_RUN, BACKUP_DIR, BASE_DIR
from core.gemini_client import consultar_gemini
from core.supabase_dual import enviar_telegram, esc_html


class ParcheAutoreparacion(BaseModel):
    diagnostico: str = Field(description="Causa raíz breve del error")
    archivo_objetivo: str = Field(description="Ruta relativa del archivo .py a corregir")
    buscar_codigo: str = Field(description="Bloque literal exacto presente en el archivo")
    reemplazar_codigo: str = Field(description="Bloque corregido en Python 3.11 válido")


def _identificar_archivo_fallo(tb_texto: str) -> Optional[str]:
    rutas = re.findall(r'File "([^"]+\.py)"', tb_texto)
    for r in reversed(rutas):
        abs_r = os.path.abspath(r)
        if abs_r.startswith(BASE_DIR) and os.path.exists(abs_r):
            return os.path.relpath(abs_r, BASE_DIR).replace("\\", "/")
    return None


def intentar_autoreparacion(exc: Exception) -> Tuple[bool, str]:
    if AUDITOR_DRY_RUN:
        print("[DRY-RUN] Se omite la autoreparación: no se modifican archivos ni se crean backups.", flush=True)
        return False, "Autoreparación deshabilitada durante DRY-RUN."

    tb_txt = traceback.format_exc()
    archivo_rel = _identificar_archivo_fallo(tb_txt)
    if not archivo_rel:
        return False, "No se identificó archivo local en el traceback."

    ruta_abs = os.path.join(BASE_DIR, archivo_rel)
    try:
        with open(ruta_abs, "r", encoding="utf-8") as f:
            codigo_actual = f.read()
    except Exception as e:
        return False, f"No se pudo leer {archivo_rel}: {e}"

    prompt = (
        "Eres el módulo de autocuración de un auditor de datos en Python 3.11.\n"
        f"Ocurrió esta excepción en `{archivo_rel}`:\n{tb_txt[-2500:]}\n\n"
        "REGLAS:\n"
        "1. Devuelve un parche quirúrgico con `buscar_codigo` (literal exacto del archivo actual) y `reemplazar_codigo`.\n"
        "2. No uses `from __future__` ni operadores `:=`.\n"
        "3. Garantiza sintaxis 100% válida en Python.\n\n"
        f"CÓDIGO ACTUAL DE {archivo_rel}:\n{codigo_actual[:24000]}"
    )

    try:
        raw_json, modelo = consultar_gemini(prompt, schema_cls=ParcheAutoreparacion)
        plan = ParcheAutoreparacion.model_validate_json(raw_json)
    except Exception as e_gem:
        return False, f"Gemini no pudo generar parche: {e_gem}"

    if not plan.buscar_codigo.strip() or plan.buscar_codigo not in codigo_actual:
        return False, f"Bloque buscar_codigo no coincidió en {archivo_rel}."

    nuevo_codigo = codigo_actual.replace(plan.buscar_codigo, plan.reemplazar_codigo, 1)
    try:
        compile(nuevo_codigo, ruta_abs, "exec")
    except SyntaxError as se:
        return False, f"El parche propuesto tenía SyntaxError: {se}"

    os.makedirs(BACKUP_DIR, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    shutil.copy2(ruta_abs, os.path.join(BACKUP_DIR, f"{ts}_{os.path.basename(ruta_abs)}"))

    with open(ruta_abs, "w", encoding="utf-8") as f:
        f.write(nuevo_codigo)

    msg = f"[{modelo}] {archivo_rel} parcheado: {plan.diagnostico}"
    enviar_telegram(
        f"🧬 <b>Auto-Reparación Ejecutada (Auditor Cloud)</b>\n"
        f"📄 <b>Archivo:</b> <code>{esc_html(archivo_rel)}</code>\n"
        f"🧠 <b>Modelo:</b> <code>{esc_html(modelo)}</code>\n"
        f"🔧 <b>Diagnóstico:</b> {esc_html(plan.diagnostico)}"
    )
    return True, msg