"""Contract drift and protocol fixtures; external QA owns generative coverage."""
import json
from pathlib import Path
import unittest
import yaml

ROOT = Path(__file__).resolve().parents[2]

class Contract(unittest.TestCase):
    def test_yaml_is_the_served_contract_source(self):
        schema = yaml.safe_load((ROOT / 'api/openapi.yaml').read_text())
        self.assertEqual(schema, json.loads((ROOT / 'api/openapi.json').read_text()))
        self.assertEqual(schema['openapi'], '3.1.0')
        operations = [operation for methods in schema['paths'].values() for operation in methods.values()]
        self.assertTrue(all(operation.get('x-implementation-status') == 'implemented' for operation in operations))
        self.assertEqual(len({operation['operationId'] for operation in operations}), len(operations))
        self.assertIn('links', schema['paths']['/v1/plans']['post']['responses']['200'])
        self.assertIn('links', schema['paths']['/v1/operations']['post']['responses']['201'])

    def test_offline_docs_assets_are_pinned(self):
        import hashlib
        manifest = json.loads((ROOT / 'api/docs/vendor-manifest.json').read_text())
        self.assertIn('1.87.0', (ROOT / 'api/docs/index.html').read_text())
        self.assertNotIn('https://cdn', (ROOT / 'api/docs/index.html').read_text())
        self.assertIn('disabled: true', (ROOT / 'api/docs/index.html').read_text())
        for name, expected in manifest["files"].items():
            self.assertEqual(hashlib.sha256((ROOT / "api/docs" / name).read_bytes()).hexdigest(), expected)

if __name__ == '__main__':
    unittest.main()
