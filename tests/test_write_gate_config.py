import os
import subprocess
import sys
import unittest


class WriteGateConfigTests(unittest.TestCase):
    def _load_flags(self, dry_run=None, allow_writes=None):
        env = os.environ.copy()
        env.pop("AUDITOR_DRY_RUN", None)
        env.pop("AUDITOR_ALLOW_WRITES", None)
        if dry_run is not None:
            env["AUDITOR_DRY_RUN"] = dry_run
        if allow_writes is not None:
            env["AUDITOR_ALLOW_WRITES"] = allow_writes
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from core.config import AUDITOR_DRY_RUN; print(str(AUDITOR_DRY_RUN).lower())",
            ],
            check=True,
            capture_output=True,
            text=True,
            env=env,
        )
        return result.stdout.strip().splitlines()[-1]

    def test_default_is_read_only(self):
        self.assertEqual(self._load_flags(), "true")

    def test_dry_run_false_alone_does_not_enable_writes(self):
        self.assertEqual(self._load_flags(dry_run="false"), "true")

    def test_allow_writes_alone_does_not_disable_dry_run(self):
        self.assertEqual(self._load_flags(allow_writes="true"), "true")

    def test_both_explicit_flags_are_required_to_enable_writes(self):
        self.assertEqual(
            self._load_flags(dry_run="false", allow_writes="true"),
            "false",
        )


if __name__ == "__main__":
    unittest.main()
