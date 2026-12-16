import unittest
from unittest.mock import patch

from core import supabase_dual


class FakeResponse:
    def __init__(self, data):
        self.data = data


class FakeRpcQuery:
    def __init__(self, response):
        self.response = response
        self.name = None
        self.params = None

    def execute(self):
        return self.response


class FakeSupabase:
    def __init__(self):
        self.calls = []

    def rpc(self, name, params):
        query = FakeRpcQuery(FakeResponse(len(params["p_items"])))
        query.name = name
        query.params = params
        self.calls.append(query)
        return query


class ApplyAuditRpcContractTests(unittest.TestCase):
    def test_payload_matches_aplicar_auditoria_lote_and_chunks_at_300(self):
        client = FakeSupabase()
        rows = [
            {
                "ean": str(779000000000 + i),
                "marca_norm": "Marca",
                "norm_cat1": "Almacén",
                "norm_cat2": "Galletitas",
                "presentacion": "500",
                "unidad": "g",
            }
            for i in range(301)
        ]

        with patch.object(supabase_dual, "AUDITOR_DRY_RUN", False), patch.object(
            supabase_dual, "sb_scrapers", return_value=client
        ):
            updated = supabase_dual.actualizar_productos_auditados(rows)

        self.assertEqual(updated, 301)
        self.assertEqual([len(c.params["p_items"]) for c in client.calls], [300, 1])
        expected_keys = {
            "ean", "marca_norm", "norm_cat1", "norm_cat2", "presentacion", "unidad"
        }
        for call in client.calls:
            self.assertEqual(call.name, "aplicar_auditoria_lote")
            self.assertEqual(set(call.params), {"p_items"})
            for item in call.params["p_items"]:
                self.assertEqual(set(item), expected_keys)

    def test_rejects_unexpected_rpc_return_value(self):
        class InvalidSupabase:
            def rpc(self, _name, _params):
                return FakeRpcQuery(FakeResponse({"updated": 1}))

        with patch.object(supabase_dual, "AUDITOR_DRY_RUN", False), patch.object(
            supabase_dual, "sb_scrapers", return_value=InvalidSupabase()
        ):
            with self.assertRaisesRegex(RuntimeError, "resultado inesperado"):
                supabase_dual.actualizar_productos_auditados(
                    [{
                        "ean": "779000000001",
                        "marca_norm": "Marca",
                        "norm_cat1": "Almacén",
                        "norm_cat2": "Galletitas",
                        "presentacion": "500",
                        "unidad": "g",
                    }]
                )


if __name__ == "__main__":
    unittest.main()
