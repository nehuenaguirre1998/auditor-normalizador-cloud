import unittest
from unittest.mock import patch

from core import gemini_client


class GeminiCooldownTests(unittest.TestCase):
    def test_all_keys_in_cooldown_raise_retryable_error_with_remaining_time(self):
        with patch.object(gemini_client, "obtener_api_keys", return_value=["key-a", "key-b"]), patch.object(
            gemini_client.time, "monotonic", return_value=100.0
        ), patch.dict(gemini_client._COOLDOWN, {"key-a": 125.0, "key-b": 140.0}, clear=True):
            with self.assertRaises(gemini_client.GeminiCooldownError) as ctx:
                gemini_client.consultar_gemini("prompt de prueba")

        self.assertEqual(ctx.exception.retry_after, 25.0)
        self.assertIn("25s", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
