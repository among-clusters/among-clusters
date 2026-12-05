"""Release-boundary tests: wrong identity and conflicting registry bytes stop writes."""
import copy
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
import urllib.request

SPEC = importlib.util.spec_from_file_location('mirror_charts', Path(__file__).with_name('mirror_charts.py'))
mirror = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(mirror)


class FakeRegistry:
    def __init__(self, destination=None, *, wrong_name=False, corrupt=False, changed_tag=False):
        self.config = json.dumps({'name': 'wrong' if wrong_name else 'advanced-fabric', 'version': '1.0.0-rc.18'}).encode()
        self.manifest = json.dumps({'schemaVersion': 2, 'config': {'mediaType': mirror.HELM_CONFIG, 'digest': mirror.sha(self.config)},
                                    'layers': [{'mediaType': mirror.HELM_LAYER, 'digest': 'sha256:' + '1' * 64}]}).encode()
        self.destination = destination
        self.corrupt, self.changed_tag = corrupt, changed_tag

    def get(self, repository, path, *, destination=False):
        if destination:
            return self.destination
        if path.startswith('/blobs/'):
            return b'changed' if self.corrupt else self.config
        if path.endswith('/1.0.0-rc.18') and self.changed_tag:
            return b'changed'
        return self.manifest


class MirrorBoundaryTest(unittest.TestCase):
    def setUp(self):
        self.registry = FakeRegistry()
        self.chart = {'name': 'advanced-fabric', 'destination': 'ghcr.io/pillars-infra/charts/advanced-fabric',
                      'repositoryID': mirror.POLICIES['advfab'][1]['advanced-fabric'], 'metadata': 'artifacthub-repo.yml',
                      'versions': [{'tag': '1.0.0-rc.18', 'source': 'ghcr.io/advanced-fabrics/charts/advanced-fabric', 'digest': mirror.sha(self.registry.manifest)}]}
        self.plan = {'version': 1, 'product': 'advfab', 'repository': 'pillars-infra/advanced-fabrics-core', 'charts': [self.chart]}

    def test_blob_redirect_drops_authorization_and_rejects_downgrade(self):
        handler = mirror.RegistryRedirect()
        request = urllib.request.Request('https://ghcr.io/v2/pillars-infra/charts/advanced-fabric/blobs/sha256:abc', headers={'Authorization': 'Bearer test-only'})
        redirected = handler.redirect_request(request, None, 302, 'Found', {}, 'https://pkg-containers.githubusercontent.com/blob')
        self.assertFalse(redirected.has_header('Authorization'))
        same = handler.redirect_request(request, None, 302, 'Found', {}, 'https://ghcr.io/v2/another-blob')
        self.assertEqual(same.get_header('Authorization'), 'Bearer test-only')
        with self.assertRaises(ValueError):
            handler.redirect_request(request, None, 302, 'Found', {}, 'http://pkg-containers.githubusercontent.com/blob')
        token = urllib.request.Request('https://ghcr.io/token', headers={'Authorization': 'Basic test-only'})
        with self.assertRaises(ValueError):
            handler.redirect_request(token, None, 302, 'Found', {}, 'https://unreviewed.example/token')

    def test_registry_rejects_unreviewed_or_ambiguous_urls_before_network(self):
        registry = mirror.Registry()
        for value in ('https://ghcr.io/elsewhere', 'ghcr.io/another/charts/advanced-fabric', 'ghcr.io/../another', 'ghcr.io/pillars-infra/charts/advanced-fabric?host=evil'):
            with self.assertRaisesRegex(ValueError, 'exact reviewed'):
                registry.get(value, '/manifests/1.0.0')

    def test_only_missing_destination_is_planned_for_copy_and_identical_replays(self):
        self.assertEqual(mirror.preflight(self.plan, self.registry)[0]['action'], 'copy')
        self.registry.destination = self.registry.manifest
        self.assertEqual(mirror.preflight(self.plan, self.registry)[0]['action'], 'identical')

    def test_existing_different_destination_is_never_accepted(self):
        self.registry.destination = b'another published chart'
        with self.assertRaisesRegex(ValueError, 'different bytes'):
            mirror.preflight(self.plan, self.registry)

    def test_source_digest_configuration_and_tag_must_all_agree(self):
        for registry in [FakeRegistry(wrong_name=True), FakeRegistry(corrupt=True), FakeRegistry(changed_tag=True)]:
            self.chart['versions'][0]['digest'] = mirror.sha(registry.manifest)
            with self.assertRaises(ValueError):
                mirror.preflight(self.plan, registry)
        self.chart['versions'][0]['digest'] = 'sha256:' + '0' * 64
        with self.assertRaisesRegex(ValueError, 'missing or changed'):
            mirror.preflight(self.plan, self.registry)

    def test_reviewed_plan_enforces_owner_namespace_metadata_and_release_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            metadata = root / 'artifacthub-repo.yml'
            metadata.write_text('repositoryID: ' + self.chart['repositoryID'] + '\n')
            self.chart['metadataDigest'] = mirror.sha(metadata.read_bytes())
            mirror.validate(self.plan, 'advfab', root)
            mutations = [('repository', 'other/owner'), ('destination', 'ghcr.io/another/charts/advanced-fabric'),
                         ('repositoryID', 'another-id'), ('source', 'ghcr.io/unreviewed/charts/advanced-fabric'), ('tag', '--context=unsafe'),
                         ('digest', 'sha256:bad')]
            for key, value in mutations:
                changed = copy.deepcopy(self.plan)
                target = changed if key == 'repository' else changed['charts'][0]['versions'][0] if key in ('source', 'tag', 'digest') else changed['charts'][0]
                target[key] = value
                with self.assertRaises(ValueError):
                    mirror.validate(changed, 'advfab', root)
            metadata.write_text('repositoryID: wrong\n')
            with self.assertRaisesRegex(ValueError, 'ID mismatch'):
                mirror.validate(self.plan, 'advfab', root)

    def test_duplicate_versions_and_metadata_symlinks_are_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            metadata = root / 'artifacthub-repo.yml'
            metadata.write_text('repositoryID: ' + self.chart['repositoryID'] + '\n')
            self.chart['metadataDigest'] = mirror.sha(metadata.read_bytes())
            self.chart['versions'].append(copy.deepcopy(self.chart['versions'][0]))
            with self.assertRaisesRegex(ValueError, 'duplicate'):
                mirror.validate(self.plan, 'advfab', root)
            self.chart['versions'].pop()
            metadata.rename(root/'original')
            metadata.symlink_to(root/'original')
            with self.assertRaisesRegex(ValueError, 'regular file'):
                mirror.validate(self.plan, 'advfab', root)


if __name__ == '__main__':
    unittest.main()
