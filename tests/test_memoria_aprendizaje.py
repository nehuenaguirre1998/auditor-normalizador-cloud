import unittest

from auditor.memoria_aprendizaje import construir_observaciones, fusionar_memoria


class MemoriaAprendizajeTests(unittest.TestCase):
    def test_agrupa_por_dominio_campo_y_valores_sin_guardar_datos_de_producto(self):
        filas = [
            {"ean": "1", "url": "https://www.tienda.example/p/1?token=secreto", "marca": "ARCR", "cat1": "Bebida", "cat2": "Gaseosa"},
            {"ean": "2", "url": "https://tienda.example/p/2", "marca": "ARCR", "cat1": "Bebida", "cat2": "Gaseosa"},
        ]
        eventos = construir_observaciones(
            filas,
            {"1": "Arcor", "2": "Arcor"},
            {"1": ("Bebidas", "Gaseosas"), "2": ("Bebidas", "Gaseosas")},
        )
        marca = next(x for x in eventos.values() if x["campo"] == "marca")
        self.assertEqual(marca["dominio"], "tienda.example")
        self.assertEqual(marca["apariciones"], 2)
        self.assertEqual(marca["estado"], "observado_no_verificado")
        self.assertNotIn("ean", marca)
        self.assertNotIn("url", marca)
        self.assertNotIn("secreto", str(eventos))

    def test_fusiona_contadores_y_limita_ejemplos(self):
        primera = construir_observaciones(
            [{"ean": "1", "url": "https://shop.example", "marca": "X", "cat1": "A", "cat2": "B"}],
            {"1": "Marca"},
            {"1": ("Bebidas", "Gaseosas")},
        )
        segunda = construir_observaciones(
            [{"ean": "2", "url": "https://shop.example", "marca": "X", "cat1": "A", "cat2": "B"}],
            {"2": "Marca"},
            {"2": ("Bebidas", "Gaseosas")},
        )
        fusion = fusionar_memoria(fusionar_memoria({}, primera), segunda)
        evento = next(x for x in fusion["eventos"].values() if x["campo"] == "marca")
        self.assertEqual(evento["apariciones"], 2)
        self.assertLessEqual(len(evento["ejemplos"]), 3)

    def test_ignora_filas_sin_dominio_o_sin_resultado(self):
        eventos = construir_observaciones(
            [{"ean": "1", "url": "javascript:alert(1)", "marca": "x"}],
            {},
            {},
        )
        self.assertEqual(eventos, {})


if __name__ == "__main__":
    unittest.main()
