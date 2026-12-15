import unittest
from pydantic import BaseModel

from core.gemini_client import _cache_key


class SchemaA(BaseModel):
    marca: str


class SchemaB(BaseModel):
    categoria: str


class GeminiCacheTests(unittest.TestCase):
    def test_cache_key_depends_on_schema(self):
        self.assertNotEqual(_cache_key("same prompt", SchemaA), _cache_key("same prompt", SchemaB))

    def test_cache_key_depends_on_prompt(self):
        self.assertNotEqual(_cache_key("prompt A", SchemaA), _cache_key("prompt B", SchemaA))


if __name__ == "__main__":
    unittest.main()
