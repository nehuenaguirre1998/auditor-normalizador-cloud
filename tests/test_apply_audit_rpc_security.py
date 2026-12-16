import pathlib
import unittest


class ApplyAuditRpcSecurityTests(unittest.TestCase):
    def test_supabase_migration_hardens_definer_rpc(self):
        sql_path = (
            pathlib.Path(__file__).resolve().parents[1]
            / "supabase"
            / "sql"
            / "secure_aplicar_auditoria_lote.sql"
        )
        sql = sql_path.read_text(encoding="utf-8").lower()

        self.assertIn("security definer", sql)
        self.assertIn("set search_path = pg_catalog", sql)
        self.assertIn("revoke execute", sql)
        self.assertIn("from public", sql)
        self.assertIn("grant execute", sql)
        self.assertIn("to service_role", sql)
        self.assertIn("and p.auditado is false", sql)
        self.assertIn("where p.ean = x.ean", sql)


if __name__ == "__main__":
    unittest.main()
