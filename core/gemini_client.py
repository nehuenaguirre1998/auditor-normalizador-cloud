import hashlib
import json
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from google import genai
from google.genai import types

from core.config import MODELOS_OPERATIVOS, TIMEOUT_GEMINI_SEG

_LOCK = threading.Lock()
_COOLDOWN: Dict[str, float] = {}
_CACHE: Dict[str, Tuple[float, str, str]] = {}
_STATS = {"llamadas": 0, "cache_hits": 0, "tokens_in": 0, "tokens_out": 0}
_CACHE_VERSION = "gemini-cache-v2"


def obtener_api_keys() -> List[str]:
    pares: List[Tuple[int, str]] = []
    for k, v in os.environ.items():
        val = str(v or "").strip()
        if not val:
            continue
        if k == "GEMINI_API_KEY":
            pares.append((1, val))
        elif re.fullmatch(r"GEMINI_API_KEY_\\d+", k):
            pares.append((int(k.split("_")[-1]), val))
    pares.sort(key=lambda x: x[0])
    keys = [v for _, v in pares]
    for extra in re.split(r"[,;\\s]+", os.getenv("GEMINI_API_KEYS", "")):
        if extra.strip():
            keys.append(extra.strip())
    return list(dict.fromkeys(keys))


def estadisticas_gemini() -> Dict[str, int]:
    with _LOCK:
        return dict(_STATS)


def _schema_fingerprint(schema_cls: Any) -> str:
    if schema_cls is None:
        return "no-schema"
    try:
        schema = schema_cls.model_json_schema()
    except AttributeError:
        schema = repr(schema_cls)
    return json.dumps(schema, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _cache_key(prompt: str, schema_cls: Any) -> str:
    material = "\\n".join(
        (_CACHE_VERSION, prompt, _schema_fingerprint(schema_cls), ",".join(MODELOS_OPERATIVOS))
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _llamar_sync(api_key: str, modelo: str, prompt: str, schema_cls: Any = None) -> str:
    # El SDK aplica el timeout HTTP. No envolver en ThreadPoolExecutor: al salir
    # de su context manager, shutdown(wait=True) puede anular el timeout externo.
    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=TIMEOUT_GEMINI_SEG * 1000),
    )
    cfg: Dict[str, Any] = {"temperature": 0.1}
    if schema_cls is not None:
        cfg["response_mime_type"] = "application/json"
        cfg["response_schema"] = schema_cls

    resp = client.models.generate_content(
        model=modelo,
        contents=prompt,
        config=types.GenerateContentConfig(**cfg),
    )
    meta = getattr(resp, "usage_metadata", None)
    if meta:
        with _LOCK:
            _STATS["llamadas"] += 1
            _STATS["tokens_in"] += int(getattr(meta, "prompt_token_count", 0) or 0)
            _STATS["tokens_out"] += int(getattr(meta, "candidates_token_count", 0) or 0)
    return resp.text or ""


def consultar_gemini(
    prompt: str,
    schema_cls: Any = None,
    clave_cache: str = "",
    ttl_seg: int = 1800,
) -> Tuple[str, str]:
    keys = obtener_api_keys()
    if not keys:
        raise RuntimeError("Falta GEMINI_API_KEY en los Secrets/env del repositorio.")

    # clave_cache se conserva como namespace opcional, pero nunca reemplaza la
    # huella del prompt y el esquema: evita mezclar respuestas de contratos distintos.
    h = hashlib.sha256(
        f"{clave_cache}\\n{_cache_key(prompt, schema_cls)}".encode("utf-8")
    ).hexdigest()
    ahora = time.monotonic()

    with _LOCK:
        hit = _CACHE.get(h)
        if hit and hit[0] > ahora:
            _STATS["cache_hits"] += 1
            return hit[1], f"{hit[2]} (caché)"
        if hit:
            _CACHE.pop(h, None)

    ordenadas = sorted(keys, key=lambda k: 0 if _COOLDOWN.get(k, 0.0) <= ahora else 1)
    ultimo_err: Optional[Exception] = None

    for key in ordenadas:
        idx = keys.index(key) + 1
        if _COOLDOWN.get(key, 0.0) > time.monotonic():
            continue

        for modelo in MODELOS_OPERATIVOS:
            reintentos = 2 if len(ordenadas) == 1 else 1
            for intento in range(reintentos):
                try:
                    texto = _llamar_sync(key, modelo, prompt, schema_cls)
                    if not texto.strip():
                        raise RuntimeError("Gemini devolvió una respuesta vacía.")

                    etiqueta = f"{modelo} (Key #{idx}/{len(keys)})"
                    with _LOCK:
                        _CACHE[h] = (time.monotonic() + max(0, ttl_seg), texto, etiqueta)
                    return texto, etiqueta

                except Exception as err:
                    ultimo_err = err
                    msg = str(err).upper()
                    if "429" in msg or "RESOURCE_EXHAUSTED" in msg:
                        with _LOCK:
                            _COOLDOWN[key] = time.monotonic() + 65.0
                        break
                    if "503" in msg or "UNAVAILABLE" in msg or "TIMEOUT" in msg:
                        if intento + 1 < reintentos:
                            time.sleep(2.5)
                            continue
                        if len(ordenadas) > 1:
                            with _LOCK:
                                _COOLDOWN[key] = time.monotonic() + 20.0
                        break
                    # Errores de autenticación, formato o validación no se arreglan
                    # repitiendo la misma solicitud con la misma clave.
                    break
            # Si esta clave entró en cooldown, no probar otros modelos con ella.
            if _COOLDOWN.get(key, 0.0) > time.monotonic():
                break

    raise RuntimeError(f"Gemini falló tras rotar modelos/keys: {ultimo_err}")
