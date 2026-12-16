import unittest
from unittest.mock import patch

from core import supabase_dual
from auditor import evolucion_memoria
from core import autoreparador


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

    def test_dry_run_blocks_local_memory_persistence(self):
        with patch.object(evolucion_memoria, "AUDITOR_DRY_RUN", True), patch.object(
            evolucion_memoria, "_cargar_json_o_cloud", side_effect=AssertionError("unexpected memory access")
        ):
            self.assertEqual(evolucion_memoria.registrar_aprendizaje_y_parchear_scrapers({}, {}), [])

    def test_dry_run_blocks_self_repair_before_gemini_or_file_access(self):
        with patch.object(autoreparador, "AUDITOR_DRY_RUN", True), patch.object(
            autoreparador, "_identificar_archivo_fallo", side_effect=AssertionError("unexpected file access")
        ), patch.object(autoreparador, "consultar_gemini", side_effect=AssertionError("unexpected Gemini call")):
            repaired, message = autoreparador.intentar_autoreparacion(RuntimeError("test"))
        self.assertFalse(repaired)
        self.assertIn("deshabilitada", message)


if __name__ == "__main__":
    unittest.main()
