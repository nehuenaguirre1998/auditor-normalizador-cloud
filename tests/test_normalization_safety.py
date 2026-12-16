import unittest

from auditor.extractor_unidad import slug_texto
from auditor.normalizador_categorias import (
    _es_categoria_basura_o_ambigua,
    construir_diccionarios_categorias,
)
from auditor.saneador_marcas import _es_marca_ruido_obvio


class NormalizationSafetyTests(unittest.TestCase):
    def test_slug_removes_accents_and_normalizes_spaces(self):
        self.assertEqual(slug_texto("  Categoría   General "), "categoria general")

    def test_garbage_subcategory_is_rejected_even_with_valid_category(self):
        self.assertTrue(_es_categoria_basura_o_ambigua("Almacén", "Varios"))
        self.assertTrue(_es_categoria_basura_o_ambigua("Bebidas", "General"))

    def test_specific_subcategory_is_not_rejected(self):
        self.assertFalse(_es_categoria_basura_o_ambigua("Bebidas", "Aguas saborizadas"))

    def test_generic_master_rules_are_not_loaded(self):
        exacto, fuzzy, arbol = construir_diccionarios_categorias(
            [
                {
                    "raw_cat1": "Bebidas",
                    "raw_cat2": "General",
                    "raw_cat3": "",
                    "norm_cat1": "Bebidas",
                    "norm_cat2": "General",
                },
                {
                    "raw_cat1": "Bebidas",
                    "raw_cat2": "Agua saborizada",
                    "raw_cat3": "",
                    "norm_cat1": "Bebidas",
                    "norm_cat2": "Aguas saborizadas",
                },
            ]
        )
        self.assertNotIn(("Bebidas", "General"), exacto.values())
        self.assertNotIn(("bebidas", "general"), fuzzy)
        self.assertIn(("Bebidas", "Agua saborizada"), exacto)
        self.assertEqual(arbol["Bebidas"], ["Aguas saborizadas"])

    def test_obvious_brand_noise_is_rejected(self):
        self.assertTrue(_es_marca_ruido_obvio("PROMOCIÓN"))
        self.assertTrue(_es_marca_ruido_obvio("Gaseosa"))

    def test_real_brand_candidate_is_not_rejected_as_obvious_noise(self):
        self.assertFalse(_es_marca_ruido_obvio("Arcor"))


if __name__ == "__main__":
    unittest.main()
