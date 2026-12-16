import unittest
from unittest.mock import patch

from auditor.saneador_marcas import _es_marca_ruido_obvio, auditar_y_normalizar_marcas


class SaneadorMarcasTests(unittest.TestCase):
    def test_detecta_ruido_y_no_rechaza_marca_real(self):
        self.assertTrue(_es_marca_ruido_obvio("Oferta"))
        self.assertTrue(_es_marca_ruido_obvio("2x1"))
        self.assertFalse(_es_marca_ruido_obvio("Coca-Cola"))

    def test_ean_duplicado_no_se_mapea_ni_con_maestro(self):
        filas = [
            {"ean": "123", "marca": "Arcor", "tienda": "A"},
            {"ean": "123", "marca": "Arcor", "tienda": "B"},
        ]
        mapa, _, resumen = auditar_y_normalizar_marcas(filas, {"arcor": "Arcor"}, ["Arcor"])
        self.assertNotIn("123", mapa)
        self.assertEqual(resumen["ean_duplicados"], 1)

    @patch("auditor.saneador_marcas.consultar_gemini", return_value=('{"veredictos":[]}', "mock"))
    def test_respuesta_de_grupo_incompleta_no_conserva_marca_cruda(self, _gemini):
        filas = [{"ean": "123", "marca": "MarcaDesconocida", "nombre": "Producto", "tienda": "A"}]
        mapa, _, resumen = auditar_y_normalizar_marcas(filas, {}, [])
        self.assertNotIn("123", mapa)
        self.assertEqual(resumen["sin_clasificar"], 1)

    @patch("auditor.saneador_marcas.AUTO_APLICAR_RESULTADOS_IA", False)
    @patch("auditor.saneador_marcas.guardar_propuestas_normalizacion", return_value=1)
    @patch("auditor.saneador_marcas.consultar_gemini")
    def test_marca_de_alta_confianza_requiere_revision_por_defecto(self, gemini, guardar):
        gemini.return_value = (
            '{"veredictos":[{"id":0,"accion":"VALIDA","marca_canonica":"Marca X","confidence":0.99}]}',
            "mock",
        )
        filas = [{
            "ean": "789", "marca": "MarcaDesconocida",
            "nombre": "Producto Marca X", "tienda": "A",
        }]
        mapa, _, resumen = auditar_y_normalizar_marcas(filas, {}, [])
        self.assertNotIn("789", mapa)
        guardar.assert_called_once()
        self.assertEqual(resumen["sin_clasificar"], 1)

    @patch("auditor.saneador_marcas.AUTO_APLICAR_RESULTADOS_IA", False)
    @patch("auditor.saneador_marcas.guardar_propuestas_normalizacion", return_value=1)
    @patch("auditor.saneador_marcas.consultar_gemini")
    def test_marca_extraida_de_nombre_requiere_revision_por_defecto(self, gemini, guardar):
        gemini.return_value = (
            '{"resultados":[{"ean":"790","marca_real":"Marca X","confidence":0.99}]}',
            "mock",
        )
        filas = [{
            "ean": "790", "marca": "Oferta", "nombre": "Producto Marca X",
            "tienda": "A",
        }]
        mapa, _, resumen = auditar_y_normalizar_marcas(filas, {}, [])
        self.assertNotIn("790", mapa)
        guardar.assert_called_once()
        self.assertEqual(resumen["sin_clasificar"], 1)

    @patch("auditor.saneador_marcas.guardar_propuestas_normalizacion", return_value=1)
    @patch("auditor.saneador_marcas.consultar_gemini")
    def test_marca_con_baja_confianza_no_se_aplica(self, gemini, guardar):
        gemini.return_value = (
            '{"veredictos":[{"id":0,"accion":"VALIDA","marca_canonica":"Marca X","confidence":0.4}]}',
            "mock",
        )
        filas = [{"ean": "456", "marca": "MarcaX", "nombre": "Producto Marca X", "tienda": "A"}]
        mapa, _, resumen = auditar_y_normalizar_marcas(filas, {}, [])
        self.assertNotIn("456", mapa)
        guardar.assert_called_once()
        self.assertEqual(resumen["sin_clasificar"], 1)


if __name__ == "__main__":
    unittest.main()
