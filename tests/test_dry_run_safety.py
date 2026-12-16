import unittest
from unittest.mock import patch

from core import supabase_dual


class DryRunWriteProtectionTests(unittest.TestCase):
    def test_all_supabase_writes_are_blocked(self):
        with patch.object(supabase_dual, "AUDITOR_DRY_RUN", True), patch.object(
            supabase_dual, "sb_scrapers", side_effect=AssertionError("unexpected Supabase write")
        ), patch.object(
            supabase_dual, "sb_maestro", side_effect=AssertionError("unexpected Supabase write")
        ):
            self.assertEqual(
                supabase_dual.actualizar_productos_auditados(
                    [{"ean": "779000000001", "marca_norm": "Marca"}]
                ),
                0,
            )
            self.assertEqual(
                supabase_dual.guardar_reglas_categorias_maestro(
                    [{"raw_cat1": "A", "raw_cat2": "B", "norm_cat1": "Almacén", "norm_cat2": "Galletitas"}]
                ),
                0,
            )
            self.assertEqual(
                supabase_dual.guardar_reglas_marcas_maestro(
                    [{"raw_marca": "Marca cruda", "norm_marca": "Marca"}]
                ),
                0,
            )
            supabase_dual.guardar_estado_scrapers("memoria_patrones", {"version": 1})
            self.assertFalse(supabase_dual.guardar_codigo_scraper_cloud("scraper.py", "def extraer_producto(): pass"))


if __name__ == "__main__":
    unittest.main()
