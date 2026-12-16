import os
import unittest
from unittest.mock import patch
from pydantic import BaseModel

from core.gemini_client import _cache_key, obtener_api_keys


class SchemaA(BaseModel):
    marca: str


class SchemaB(BaseModel):
    categoria: str


class GeminiCacheTests(unittest.TestCase):
    def test_cache_key_depends_on_schema(self):
        self.assertNotEqual(_cache_key("same prompt", SchemaA), _cache_key("same prompt", SchemaB))


    def test_discovers_numbered_api_keys_in_numeric_order(self):
        env = {
            "GEMINI_API_KEY_10": "tenth-key",
            "GEMINI_API_KEY_2": "second-key",
            "GEMINI_API_KEY": "primary-key",
        }
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(
                obtener_api_keys(),
                ["primary-key", "second-key", "tenth-key"],
            )

    def test_splits_gemini_api_keys_without_splitting_inside_key(self):
        env = {"GEMINI_API_KEYS": "keywiths,anothersecret;third-key"}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(
                obtener_api_keys(),
                ["keywiths", "anothersecret", "third-key"],
            )

    def test_cache_key_depends_on_prompt(self):
        self.assertNotEqual(_cache_key("prompt A", SchemaA), _cache_key("prompt B", SchemaA))


if __name__ == "__main__":
    unittest.main()
