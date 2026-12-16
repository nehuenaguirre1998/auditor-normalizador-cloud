import unittest
from unittest.mock import patch

from auditor.normalizador_categorias import (
    _canonicalizar_subcat,
    _es_categoria_basura_o_ambigua,
    _host_publico,
    construir_diccionarios_categorias,
    normalizar_categorias_lote,
)


class NormalizadorCategoriasTests(unittest.TestCase):
    def test_detecta_subcategoria_basura_aunque_cat1_sea_valida(self):
        self.assertTrue(_es_categoria_basura_o_ambigua("Bebidas", "Varios"))

    def test_cat3_vacio_es_opcional(self):
        self.assertFalse(_es_categoria_basura_o_ambigua("Bebidas", "Gaseosas", ""))

    def test_cat1_o_cat2_vacios_no_son_validos(self):
        self.assertTrue(_es_categoria_basura_o_ambigua("", "Gaseosas"))
        self.assertTrue(_es_categoria_basura_o_ambigua("Bebidas", ""))

    def test_raw_cat3_no_colisiona(self):
        reglas = [
            {"raw_cat1": "Bebidas", "raw_cat2": "Gaseosas", "raw_cat3": "Agua", "norm_cat1": "Bebidas", "norm_cat2": "Aguas"},
            {"raw_cat1": "Bebidas", "raw_cat2": "Gaseosas", "raw_cat3": "Cola", "norm_cat1": "Bebidas", "norm_cat2": "Gaseosas"},
        ]
        exacto, _, _ = construir_diccionarios_categorias(reglas)
        self.assertEqual(exacto[("Bebidas", "Gaseosas", "Agua")], ("Bebidas", "Aguas"))
        self.assertEqual(exacto[("Bebidas", "Gaseosas", "Cola")], ("Bebidas", "Gaseosas"))

    def test_sin_cat3_acepta_solo_destino_univoco(self):
        reglas = [
            {"raw_cat1": "Bebidas", "raw_cat2": "Gaseosas", "raw_cat3": "Agua", "norm_cat1": "Bebidas", "norm_cat2": "Aguas"},
            {"raw_cat1": "Bebidas", "raw_cat2": "Gaseosas", "raw_cat3": "Cola", "norm_cat1": "Bebidas", "norm_cat2": "Aguas"},
        ]
        mapa, _, _ = normalizar_categorias_lote(
            [{"ean": "100", "cat1": "Bebidas", "cat2": "Gaseosas", "tienda": "T"}], {}, reglas
        )
        self.assertEqual(mapa["100"], ("Bebidas", "Aguas"))


    def test_fuzzy_collision_is_not_resolved_by_last_rule(self):
        reglas = [
            {"raw_cat1": "Bebidas", "raw_cat2": "Gaseosas", "raw_cat3": "", "norm_cat1": "Bebidas", "norm_cat2": "Gaseosas"},
            {"raw_cat1": "bebidas", "raw_cat2": "Gaseosas", "raw_cat3": "", "norm_cat1": "Bebidas", "norm_cat2": "Aguas"},
        ]
        _, fuzzy, _ = construir_diccionarios_categorias(reglas)
        self.assertNotIn(("bebidas", "gaseosas", ""), fuzzy)

    @patch("auditor.normalizador_categorias.consultar_gemini")
    def test_duplicated_bucket_ids_are_not_applied(self, gemini):
        gemini.return_value = (
            '{"veredictos":['
            '{"id":0,"accion":"MAPEAR_BLOQUE","norm_cat1":"Bebidas","norm_cat2":"Gaseosas","confidence":0.99},'
            '{"id":0,"accion":"AUDITAR_FILA_POR_FILA","norm_cat1":"","norm_cat2":"","confidence":0.99}'
            ']}',
            "mock",
        )
        filas = [{"ean": "987", "cat1": "Nueva raíz", "cat2": "Nueva subcategoría", "nombre": "Producto", "tienda": "Demo"}]
        mapa, _, resumen = normalizar_categorias_lote(filas, {}, [])
        self.assertNotIn("987", mapa)
        self.assertEqual(resumen["sin_clasificar"], 1)

    def test_no_inventa_subcategorias(self):
        self.assertEqual(_canonicalizar_subcat("Bebidas", "Gaseosas nuevas", {"Bebidas": ["Gaseosas"]}), "")

    def test_bloquea_ips_privadas_y_permite_ip_publica_literal(self):
        self.assertFalse(_host_publico("http://127.0.0.1"))
        self.assertFalse(_host_publico("http://169.254.169.254/latest/meta-data"))
        self.assertFalse(_host_publico("file:///etc/passwd"))
        self.assertTrue(_host_publico("https://8.8.8.8"))

    @patch("auditor.normalizador_categorias.consultar_gemini", return_value=('{"resultados":[]}', "mock"))
    def test_respuesta_individual_incompleta_no_asigna_categoria(self, _gemini):
        filas = [{"ean": "123", "cat1": "Tienda", "cat2": "Inicio", "nombre": "Producto", "tienda": "Demo"}]
        mapa, _, resumen = normalizar_categorias_lote(filas, {}, [])
        self.assertNotIn("123", mapa)
        self.assertEqual(resumen["sin_clasificar"], 1)

    @patch("auditor.normalizador_categorias.AUTO_APLICAR_RESULTADOS_IA", False)
    @patch("auditor.normalizador_categorias.guardar_propuestas_normalizacion", return_value=1)
    @patch("auditor.normalizador_categorias.consultar_gemini")
    def test_alta_confianza_tambien_requiere_revision_si_flag_desactivado(self, gemini, guardar):
        gemini.return_value = (
            '{"veredictos":[{"id":0,"accion":"MAPEAR_BLOQUE","norm_cat1":"Bebidas","norm_cat2":"Gaseosas","confidence":0.99}]}',
            "mock",
        )
        reglas = [{
            "raw_cat1": "Bebidas", "raw_cat2": "Gaseosas", "raw_cat3": "",
            "norm_cat1": "Bebidas", "norm_cat2": "Gaseosas",
        }]
        filas = [{
            "ean": "654", "cat1": "Nueva raíz", "cat2": "Nueva subcategoría",
            "nombre": "Gaseosa", "tienda": "Demo",
        }]
        mapa, _, resumen = normalizar_categorias_lote(filas, {}, reglas)
        self.assertNotIn("654", mapa)
        guardar.assert_called_once()
        self.assertEqual(resumen["sin_clasificar"], 1)

    @patch("auditor.normalizador_categorias.guardar_propuestas_normalizacion", return_value=1)
    @patch("auditor.normalizador_categorias.consultar_gemini")
    def test_baja_confianza_no_se_aplica(self, gemini, guardar):
        gemini.return_value = (
            '{"veredictos":[{"id":0,"accion":"MAPEAR_BLOQUE","norm_cat1":"Bebidas","norm_cat2":"Gaseosas","confidence":0.35}]}',
            "mock",
        )
        reglas = [{"raw_cat1": "Bebidas", "raw_cat2": "Gaseosas", "raw_cat3": "", "norm_cat1": "Bebidas", "norm_cat2": "Gaseosas"}]
        filas = [{"ean": "321", "cat1": "CatNueva", "cat2": "SubNueva", "nombre": "Gaseosa", "tienda": "Demo"}]
        mapa, _, resumen = normalizar_categorias_lote(filas, {}, reglas)
        self.assertNotIn("321", mapa)
        guardar.assert_called_once()
        self.assertEqual(resumen["sin_clasificar"], 1)


if __name__ == "__main__":
    unittest.main()
