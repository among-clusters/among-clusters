import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location('pages', Path(__file__).resolve().parents[2] / 'scripts/update_helm_pages.py')
pages = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pages)


class PagesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.destination = self.root / 'pages'
        self.metadata = self.root / 'metadata.yml'
        self.metadata.write_text('repositoryID: 0216560a-a252-4598-8958-85ba8bf87f45\n')

    def chart(self, version, marker=''):
        path = self.root / f'among-clusters-agent-{version}{marker}.tgz'
        with tarfile.open(path, 'w:gz') as archive:
            data = f'apiVersion: v2\nname: among-clusters-agent\nversion: {version}\ndescription: {marker or "fixture"}\n'.encode()
            info = tarfile.TarInfo('among-clusters-agent/Chart.yaml')
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        return str(path) + '=' + hashlib.sha256(path.read_bytes()).hexdigest()

    def run_update(self, *archives):
        return pages.update(self.destination, archives, 'among-clusters-agent', 'https://example.org/charts', self.metadata)

    def test_add_versions_preserve_prior_bytes_and_identical_replay(self):
        initial = self.chart('0.1.1')
        first = self.run_update(initial)
        archive = self.destination / 'among-clusters-agent-0.1.1.tgz'
        original = archive.read_bytes()
        self.assertEqual(first, self.run_update(initial))
        self.run_update(self.chart('0.1.2'))
        index = json.loads((self.destination / 'index.yaml').read_text())
        self.assertEqual({'0.1.1', '0.1.2'}, {x['version'] for x in index['entries']['among-clusters-agent']})
        self.assertEqual(original, archive.read_bytes())
        self.assertEqual(self.metadata.read_bytes(), (self.destination / 'artifacthub-repo.yml').read_bytes())
        # The JSON index is valid Helm repository input.
        (self.root / 'empty').mkdir()
        subprocess.run(['helm', 'repo', 'index', str(self.root / 'empty'), '--json', '--merge', str(self.destination / 'index.yaml')], check=True, capture_output=True)

    def test_digest_mismatch_rejected(self):
        descriptor = self.chart('0.1.1')
        with self.assertRaisesRegex(ValueError, 'digest mismatch'):
            self.run_update(descriptor.rsplit('=', 1)[0] + '=' + '0' * 64)
        self.assertFalse((self.destination / 'index.yaml').exists())

    def test_same_version_new_bytes_rejected_and_index_unchanged(self):
        self.run_update(self.chart('0.1.1'))
        previous = (self.destination / 'index.yaml').read_bytes()
        with self.assertRaisesRegex(ValueError, 'versions and digests'):
            self.run_update(self.chart('0.1.1', 'changed'))
        self.assertEqual(previous, (self.destination / 'index.yaml').read_bytes())
        self.assertFalse((self.destination / 'among-clusters-agent-0.1.1changed.tgz').exists())


if __name__ == '__main__':
    unittest.main()
