import json

import pytest

from auditor import normalizador_categorias as categorias
from auditor import saneador_marcas as marcas


def producto(
    product_id="row-1",
    *,
    raw_cat1="Inicio",
    raw_cat2="Ver todo",
    raw_cat3="",
    raw_brand="Pack",
    name="Producto de prueba",
    url="",
):
    return {
        "id": product_id,
        "ean": "7791234567890",
        "nombre": name,
        "marca": raw_brand,
        "cat1": raw_cat1,
        "cat2": raw_cat2,
        "cat3": raw_cat3,
        "url": url,
        "tienda": "tienda.example",
    }


def test_categoria_basura_evalua_cat1_y_cat2_independientemente():
    assert categorias._es_categoria_basura_o_ambigua("Bebidas", "Varios")
    assert categorias._es_categoria_basura_o_ambigua("Inicio", "Bebidas")
    assert not categorias._es_categoria_basura_o_ambigua("Bebidas", "Gaseosas")


def test_reglas_de_categoria_incluyen_el_tercer_nivel():
    rules = [
        {
            "raw_cat1": "Catalogo",
            "raw_cat2": "Bebidas",
            "raw_cat3": "Sin alcohol",
            "norm_cat1": "Bebidas",
            "norm_cat2": "Gaseosas",
        },
        {
            "raw_cat1": "Catalogo",
            "raw_cat2": "Bebidas",
            "raw_cat3": "Con alcohol",
            "norm_cat1": "Bebidas",
            "norm_cat2": "Cervezas",
        },
    ]
    exact, fuzzy, tree = categorias.construir_diccionarios_categorias(rules)
    assert exact[("Catalogo", "Bebidas", "Sin alcohol")] == ("Bebidas", "Gaseosas")
    assert exact[("Catalogo", "Bebidas", "Con alcohol")] == ("Bebidas", "Cervezas")
    assert fuzzy[("catalogo", "bebidas", "sin alcohol")] == ("Bebidas", "Gaseosas")
    assert "Gaseosas" in tree["Bebidas"]
    assert "Cervezas" in tree["Bebidas"]


def test_regla_maestra_exacta_clasifica_sin_llamar_a_gemini(monkeypatch):
    row = producto(
        raw_cat1="Catalogo",
        raw_cat2="Bebidas",
        raw_cat3="Sin alcohol",
        raw_brand="Coca-Cola",
    )
    monkeypatch.setattr(
        categorias,
        "consultar_gemini",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("Gemini no debería invocarse")),
    )
    monkeypatch.setattr(categorias, "guardar_propuestas_normalizacion", lambda proposals: 0)
    result, _stats, summary = categorias.normalizar_categorias_lote(
        [row],
        {"row-1": "Coca-Cola"},
        [{
            "raw_cat1": "Catalogo",
            "raw_cat2": "Bebidas",
            "raw_cat3": "Sin alcohol",
            "norm_cat1": "Bebidas",
            "norm_cat2": "Gaseosas",
        }],
    )
    assert result["row-1"] == ("Bebidas", "Gaseosas")
    assert summary["0_tokens"] == 1


def test_categoria_omitida_por_gemini_no_recibe_fallback_generico(monkeypatch):
    row = producto(url="")
    monkeypatch.setattr(
        categorias,
        "consultar_gemini",
        lambda *args, **kwargs: (json.dumps({"resultados": []}), "test-model"),
    )
    monkeypatch.setattr(categorias, "guardar_propuestas_normalizacion", lambda proposals: 0)
    result, _stats, summary = categorias.normalizar_categorias_lote([row], {}, [])
    assert "row-1" not in result
    assert summary["sin_clasificar"] == 1


def test_categoria_de_alta_confianza_solo_acepta_subcategoria_aprobada(monkeypatch):
    row = producto()
    plan = {
        "resultados": [{
            "id": "row-1",
            "norm_cat1": "Limpieza",
            "norm_cat2": "Lavandina",
            "confianza": 0.95,
            "motivo": "Nombre y evidencia consistentes",
        }]
    }
    monkeypatch.setattr(categorias, "consultar_gemini", lambda *args, **kwargs: (json.dumps(plan), "test-model"))
    monkeypatch.setattr(categorias, "guardar_propuestas_normalizacion", lambda proposals: len(proposals))
    rules = [{
        "raw_cat1": "Regla aprobada",
        "raw_cat2": "Origen",
        "raw_cat3": "",
        "norm_cat1": "Limpieza",
        "norm_cat2": "Lavandina",
    }]
    result, _stats, summary = categorias.normalizar_categorias_lote([row], {}, rules)
    assert result["row-1"] == ("Limpieza", "Lavandina")
    assert summary["reglas_propuestas"] == 1


def test_subcategoria_nueva_no_se_aplica_automaticamente(monkeypatch):
    row = producto()
    plan = {
        "resultados": [{
            "id": "row-1",
            "norm_cat1": "Limpieza",
            "norm_cat2": "Nueva subcategoria inventada",
            "confianza": 0.99,
            "motivo": "Propuesta",
        }]
    }
    monkeypatch.setattr(categorias, "consultar_gemini", lambda *args, **kwargs: (json.dumps(plan), "test-model"))
    monkeypatch.setattr(categorias, "guardar_propuestas_normalizacion", lambda proposals: len(proposals))
    rules = [{
        "raw_cat1": "Regla aprobada",
        "raw_cat2": "Origen",
        "raw_cat3": "",
        "norm_cat1": "Limpieza",
        "norm_cat2": "Lavandina",
    }]
    result, _stats, summary = categorias.normalizar_categorias_lote([row], {}, rules)
    assert "row-1" not in result
    assert summary["sin_clasificar"] == 1
    assert summary["reglas_propuestas"] == 1


def test_bloque_de_categoria_aprobado_por_gemini_requiere_confianza_y_subcategoria_existente(monkeypatch):
    row = producto(raw_cat1="Categoria nueva", raw_cat2="Limpieza hogar", raw_cat3="")
    plan = {
        "veredictos": [{
            "id": 0,
            "accion": "MAPEAR_BLOQUE",
            "norm_cat1": "Limpieza",
            "norm_cat2": "Lavandina",
            "confianza": 0.95,
            "motivo": "El grupo es homogéneo",
        }]
    }
    monkeypatch.setattr(categorias, "consultar_gemini", lambda *args, **kwargs: (json.dumps(plan), "test-model"))
    monkeypatch.setattr(categorias, "guardar_propuestas_normalizacion", lambda proposals: len(proposals))
    rules = [{
        "raw_cat1": "Regla aprobada",
        "raw_cat2": "Origen",
        "raw_cat3": "",
        "norm_cat1": "Limpieza",
        "norm_cat2": "Lavandina",
    }]
    result, _stats, _summary = categorias.normalizar_categorias_lote([row], {}, rules)
    assert result["row-1"] == ("Limpieza", "Lavandina")


def test_url_local_o_privada_se_rechaza_antes_de_hacer_request():
    assert categorias._validar_url_publica("http://127.0.0.1/admin") is None
    assert categorias._validar_url_publica("http://169.254.169.254/latest/meta-data") is None
    assert categorias._validar_url_publica("http://[::1]/") is None
    assert categorias._validar_url_publica("file:///etc/passwd") is None


def test_respuesta_de_grupo_incompleta_no_conserva_marca_cruda(monkeypatch):
    row = producto(raw_brand="MarcaNoValidada")
    responses = iter([
        json.dumps({"veredictos": []}),
        json.dumps({"resultados": []}),
    ])
    monkeypatch.setattr(marcas, "consultar_gemini", lambda *args, **kwargs: (next(responses), "test-model"))
    monkeypatch.setattr(marcas, "guardar_propuestas_normalizacion", lambda proposals: len(proposals))
    result, _stats, summary = marcas.auditar_y_normalizar_marcas([row], {}, [])
    assert "row-1" not in result
    assert summary["sin_clasificar"] == 1


def test_sin_marca_explicito_con_confianza_se_acepta(monkeypatch):
    row = producto(raw_brand="Pack")
    response = {
        "resultados": [{
            "id": "row-1",
            "marca_real": "SIN MARCA",
            "confianza": 0.93,
            "motivo": "No hay evidencia de marca comercial",
        }]
    }
    monkeypatch.setattr(marcas, "consultar_gemini", lambda *args, **kwargs: (json.dumps(response), "test-model"))
    monkeypatch.setattr(marcas, "guardar_propuestas_normalizacion", lambda proposals: len(proposals))
    result, _stats, summary = marcas.auditar_y_normalizar_marcas([row], {}, [])
    assert result["row-1"] == "SIN MARCA"
    assert summary["sin_clasificar"] == 0


def test_marca_maestra_se_resuelve_por_id_y_sin_gemini(monkeypatch):
    row = producto(raw_brand="Coca-Cola")
    monkeypatch.setattr(
        marcas,
        "consultar_gemini",
        lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("Gemini no debería invocarse")),
    )
    monkeypatch.setattr(marcas, "guardar_propuestas_normalizacion", lambda proposals: 0)
    result, _stats, summary = marcas.auditar_y_normalizar_marcas(
        [row], {"coca-cola": "Coca-Cola"}, ["Coca-Cola"]
    )
    assert result["row-1"] == "Coca-Cola"
    assert summary["0_tokens"] == 1


def test_cache_gemini_distingue_esquemas_de_respuesta(monkeypatch):
    from pydantic import BaseModel
    from core import gemini_client

    class SchemaA(BaseModel):
        field_a: str

    class SchemaB(BaseModel):
        field_b: int

    calls = []
    monkeypatch.setattr(gemini_client, "obtener_api_keys", lambda: ["fake-key"])
    monkeypatch.setattr(
        gemini_client,
        "_llamar_sync",
        lambda key, model, prompt, schema: calls.append(schema.__name__) or schema.__name__,
    )
    gemini_client._CACHE.clear()

    first, _ = gemini_client.consultar_gemini("same prompt", schema_cls=SchemaA)
    second, _ = gemini_client.consultar_gemini("same prompt", schema_cls=SchemaB)
    cached, _ = gemini_client.consultar_gemini("same prompt", schema_cls=SchemaA)

    assert first == "SchemaA"
    assert second == "SchemaB"
    assert cached == "SchemaA"
    assert calls == ["SchemaA", "SchemaB"]
    gemini_client._CACHE.clear()


def test_categoria_sin_raw_cat3_solo_usa_prefijo_si_la_regla_es_univoca():
    rules = [{
        "raw_cat1": "Catalogo",
        "raw_cat2": "Bebidas",
        "raw_cat3": "Sin alcohol",
        "norm_cat1": "Bebidas",
        "norm_cat2": "Gaseosas",
    }]
    exact, fuzzy, _tree = categorias.construir_diccionarios_categorias(rules)
    assert exact[("Catalogo", "Bebidas", "")] == ("Bebidas", "Gaseosas")
    assert fuzzy[("catalogo", "bebidas", "")] == ("Bebidas", "Gaseosas")


def test_categoria_sin_raw_cat3_no_colapsa_ramas_distintas():
    rules = [
        {
            "raw_cat1": "Catalogo",
            "raw_cat2": "Bebidas",
            "raw_cat3": "Sin alcohol",
            "norm_cat1": "Bebidas",
            "norm_cat2": "Gaseosas",
        },
        {
            "raw_cat1": "Catalogo",
            "raw_cat2": "Bebidas",
            "raw_cat3": "Con alcohol",
            "norm_cat1": "Bebidas",
            "norm_cat2": "Cervezas",
        },
    ]
    exact, fuzzy, _tree = categorias.construir_diccionarios_categorias(rules)
    assert ("Catalogo", "Bebidas", "") not in exact
    assert ("catalogo", "bebidas", "") not in fuzzy
