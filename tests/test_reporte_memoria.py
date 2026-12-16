import unittest

from auditor.reporte_memoria import analizar_memoria


class ReporteMemoriaTests(unittest.TestCase):
    def test_detecta_candidato_recurrente_y_sin_conflicto(self):
        memoria = {"eventos": {
            "a": {
                "dominio": "tienda.example", "campo": "marca",
                "valor_origen": "ARCR", "valor_resultado": "Arcor",
                "apariciones": 8, "estado": "observado_no_verificado",
            }
        }}
        reporte = analizar_memoria(memoria, min_apariciones=5)
        self.assertEqual(reporte["resumen"]["candidatos_revision_humana"], 1)
        self.assertEqual(reporte["candidatos_revision_humana"][0]["valor_resultado"], "Arcor")
        self.assertTrue(reporte["solo_lectura"])

    def test_marca_conflicto_para_mismo_origen(self):
        base = {
            "dominio": "tienda.example", "campo": "marca",
            "valor_origen": "ACME", "apariciones": 9,
            "estado": "observado_no_verificado",
        }
        memoria = {"eventos": {
            "a": {**base, "valor_resultado": "Acme"},
            "b": {**base, "valor_resultado": "ACME Corp"},
        }}
        reporte = analizar_memoria(memoria, min_apariciones=5)
        self.assertEqual(reporte["resumen"]["claves_origen_conflictivas"], 1)
        self.assertEqual(reporte["resumen"]["candidatos_revision_humana"], 0)
        self.assertIn("origen_con_resultados_distintos", reporte["requieren_revision"][0]["motivos"])

    def test_recurrencia_baja_no_se_promueve(self):
        memoria = {"eventos": {
            "a": {
                "dominio": "shop.example", "campo": "cat1",
                "valor_origen": "Almacen", "valor_resultado": "Almacén",
                "apariciones": 1, "estado": "observado_no_verificado",
            }
        }}
        reporte = analizar_memoria(memoria, min_apariciones=5)
        self.assertEqual(reporte["resumen"]["candidatos_revision_humana"], 0)
        self.assertIn("recurrencia_insuficiente", reporte["requieren_revision"][0]["motivos"])

    def test_memoria_vacia_y_valores_no_informativos(self):
        vacio = analizar_memoria({}, min_apariciones=5)
        self.assertEqual(vacio["resumen"]["eventos_validos"], 0)
        basura = {"eventos": {"x": {
            "dominio": "shop.example", "campo": "marca",
            "valor_origen": "sin marca", "valor_resultado": "Marca",
            "apariciones": 20, "estado": "observado_no_verificado",
        }}}
        reporte = analizar_memoria(basura)
        self.assertEqual(reporte["resumen"]["candidatos_revision_humana"], 0)

    def test_rechaza_umbral_invalido(self):
        with self.assertRaises(ValueError):
            analizar_memoria({}, min_apariciones=0)


if __name__ == "__main__":
    unittest.main()
