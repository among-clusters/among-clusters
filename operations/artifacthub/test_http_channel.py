import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

DIRECTORY = Path(__file__).resolve().parent
sys.path.insert(0, str(DIRECTORY))
SPEC = importlib.util.spec_from_file_location('http_channel', DIRECTORY / 'build_http_channel.py')
channel = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(channel)


class HTTPHistoryTests(unittest.TestCase):
    def setUp(self):
        self.payload = b'exact existing public archive bytes'
        self.base = 'https://pillars-infra.github.io/advanced-fabrics-core'
        self.name = 'advanced-fabric'
        self.filename = 'advanced-fabric-1.0.0-rc.18.tgz'
        self.entry = {'version': '1.0.0-rc.18', 'digest': hashlib.sha256(self.payload).hexdigest(), 'urls': [self.base + '/' + self.filename]}

    def index(self):
        return json.dumps({'apiVersion': 'v1', 'entries': {self.name: [self.entry]}}).encode()

    def test_download_existing_complete_history_and_preserve_raw_index(self):
        index = self.index()
        with tempfile.TemporaryDirectory() as d, mock.patch.object(channel, 'http_get', side_effect=[index, self.payload]):
            path = Path(d)
            channel.previous(path, self.name, self.base)
            self.assertEqual((path / self.filename).read_bytes(), self.payload)
            self.assertEqual((path / 'index.yaml').read_bytes(), index)

    def test_history_corruption_or_foreign_archive_url_refuses_index_commit(self):
        for corrupt_url in (False, True):
            if corrupt_url:
                self.entry['urls'] = ['https://unreviewed.example/archive.tgz']
            with tempfile.TemporaryDirectory() as d, mock.patch.object(channel, 'http_get', side_effect=[self.index(), b'changed']):
                with self.assertRaises(ValueError):
                    channel.previous(Path(d), self.name, self.base)
                self.assertFalse((Path(d) / 'index.yaml').exists())

    def test_missing_history_only_allowed_for_reviewed_bootstrap(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(channel, 'http_get', return_value=None):
            with self.assertRaisesRegex(ValueError, 'append requires'):
                channel.previous(Path(d), self.name, self.base)
            channel.previous(Path(d), self.name, self.base, initial=True)

    def test_http_initial_destination_and_redirects_remain_exact_https_origin(self):
        for url in ('http://pillars-infra.github.io/advanced-fabrics-core/index.yaml',
                    'https://pillars-infra.github.io.unreviewed.example/advanced-fabrics-core/index.yaml',
                    'https://user@pillars-infra.github.io/advanced-fabrics-core/index.yaml',
                    'https://pillars-infra.github.io/elsewhere/index.yaml'):
            with self.assertRaises(ValueError):
                channel.http_get(url)


if __name__ == '__main__':
    unittest.main()
