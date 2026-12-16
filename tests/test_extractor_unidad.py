import unittest

from auditor.extractor_unidad import extraer_presentacion_unidad


class ExtractorUnidadTests(unittest.TestCase):
    def test_extrae_mililitros(self):
        self.assertEqual(extraer_presentacion_unidad("Gaseosa 1,5 L"), ("1.5", "l"))

    def test_extrae_multipack(self):
        presentacion, unidad = extraer_presentacion_unidad("Pack 6 x 500 ml")
        self.assertEqual((presentacion, unidad), ("500", "ml"))


if __name__ == "__main__":
    unittest.main()
