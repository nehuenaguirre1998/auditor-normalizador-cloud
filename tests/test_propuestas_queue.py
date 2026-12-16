import unittest
from unittest.mock import patch

from core.supabase_dual import guardar_propuestas_normalizacion


class PropuestasNormalizacionQueueTests(unittest.TestCase):
    @patch("core.supabase_dual.guardar_estado_scrapers")
    @patch("core.supabase_dual._cargar_estado_scrapers_para_modificar", return_value={"items": "contenido-invalido"})
    def test_no_reemplaza_cola_si_la_lista_de_items_esta_corrupta(self, _leer, guardar):
        propuestas = [{
            "tipo": "categoria",
            "valor_origen": "Categoria cruda",
            "normalizado": "Categoria canonica",
        }]
        resultado = guardar_propuestas_normalizacion(propuestas)
        self.assertEqual(resultado, 0)
        guardar.assert_not_called()

    @patch("core.supabase_dual.guardar_estado_scrapers")
    @patch("core.supabase_dual._cargar_estado_scrapers_para_modificar", return_value=None)
    def test_no_escribe_ni_reemplaza_cola_si_falla_lectura(self, _leer, guardar):
        propuestas = [{
            "tipo": "marca",
            "valor_origen": "Marca cruda",
            "normalizado": "Marca canonica",
        }]
        resultado = guardar_propuestas_normalizacion(propuestas)
        self.assertEqual(resultado, 0)
        guardar.assert_not_called()


if __name__ == "__main__":
    unittest.main()
