import pathlib
import unittest


class ApplyAuditSqlSafetyTests(unittest.TestCase):
    def test_rpc_only_updates_products_that_are_not_yet_audited(self):
        sql_path = (
            pathlib.Path(__file__).resolve().parents[1]
            / "supabase"
            / "sql"
            / "aplicar_auditoria_lote_body.sql"
        )
        sql = sql_path.read_text(encoding="utf-8").lower()

        self.assertIn("where p.ean = x.ean", sql)
        self.assertIn("and p.auditado is false", sql)
        self.assertIn("auditado     = true", sql)


if __name__ == "__main__":
    unittest.main()
