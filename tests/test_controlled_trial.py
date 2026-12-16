import pathlib
import unittest


class ControlledTrialWorkflowTests(unittest.TestCase):
    def test_manual_run_is_safe_by_default_and_real_run_is_bounded(self):
        workflow = (
            pathlib.Path(__file__).resolve().parents[1]
            / ".github"
            / "workflows"
            / "auditor_cloud.yml"
        ).read_text(encoding="utf-8")

        self.assertIn("default: false", workflow)
        self.assertIn("needs: validar-codigo", workflow)
        self.assertIn("inputs.confirmar_escrituras && 'false' || 'true'", workflow)
        self.assertIn("inputs.confirmar_escrituras && 'true' || 'false'", workflow)
        self.assertIn("inputs.confirmar_escrituras && '25' || '1200'", workflow)
        self.assertIn("inputs.confirmar_escrituras && '1' || '0'", workflow)
        self.assertIn("inputs.confirmar_escrituras && 'false' || 'true'", workflow)
        self.assertIn("AUDITOR_PERSISTIR_REGLAS", workflow)
        self.assertIn("AUDITOR_ENABLE_LEARNING", workflow)

    def test_auditor_stops_after_configured_round_limit(self):
        source = (
            pathlib.Path(__file__).resolve().parents[1]
            / "main_auditor.py"
        ).read_text(encoding="utf-8")
        self.assertIn("AUDITOR_MAX_RONDAS > 0 and ronda >= AUDITOR_MAX_RONDAS", source)
        self.assertIn("Se alcanzó el máximo de", source)


if __name__ == "__main__":
    unittest.main()
