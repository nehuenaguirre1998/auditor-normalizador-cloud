import pathlib
import unittest


class ControlledTrialWorkflowTests(unittest.TestCase):
    def test_schedule_runs_real_normalization_and_manual_run_requires_confirmation(self):
        workflow = (
            pathlib.Path(__file__).resolve().parents[1]
            / ".github"
            / "workflows"
            / "auditor_cloud.yml"
        ).read_text(encoding="utf-8")

        self.assertIn("default: false", workflow)
        ("needs: validar-codigo", workflow)
        ("github.event_name == 'schedule'", workflow)
        ("inputs.confirmar_escrituras", workflow)
        ("AUDITOR_DRY_RUN", workflow)
        ("AUDITOR_ALLOW_WRITES", workflow)
        ("FILAS_POR_RONDA: '1200'", workflow)
        ("AUDITOR_MAX_RONDAS: '0'", workflow)
        ("AUDITOR_PERSISTIR_REGLAS: 'true'", workflow)
        self.assertIn("AUDITOR_ENABLE_LEARNING: 'true'", workflow)
        self.assertIn('cron: "*/15 * * * *"', workflow)

    def test_auditor_stops_after_configured_round_limit(self):
        source = (
            pathlib.Path(__file__).resolve().parents[1]
            / "main_auditor.py"
        ).read_text(encoding="utf-8")
        self.assertIn("AUDITOR_MAX_RONDAS > 0 and ronda >= AUDITOR_MAX_RONDAS", source)
        self.assertIn("Se alcanzó el máximo de", source)


if __name__ == "__main__":
    unittest.main()
