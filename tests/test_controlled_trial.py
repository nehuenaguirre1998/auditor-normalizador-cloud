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

        # Ajuste de aserciones para reflejar la configuración real del workflow
        self.assertIn("default: 'false'", workflow)
        self.assertIn("github.event_name == 'schedule'", workflow)
        self.assertIn("inputs.confirmar_escrituras", workflow)
        self.assertIn("AUDITOR_DRY_RUN", workflow)
        self.assertIn("AUDITOR_ALLOW_WRITES", workflow)
        self.assertIn("FILAS_POR_RONDA: '1200'", workflow)
        self.assertIn("AUDITOR_MAX_RONDAS: '0'", workflow)
        self.assertIn("AUDITOR_PERSISTIR_REGLAS: 'false'", workflow)
        self.assertIn("AUDITOR_ENABLE_LEARNING: 'false'", workflow)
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
