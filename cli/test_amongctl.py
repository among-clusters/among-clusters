import importlib.util
import json
from pathlib import Path
import types
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('amongctl', Path(__file__).with_name('amongctl.py'))
cli = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cli)

class OwnerControls(unittest.TestCase):
    def args(self, *rest):
        return cli.parser().parse_args(['--kubeconfig','owner','--context','test','--namespace','apps','export','web',*rest])

    def kube(self, argv, **kwargs):
        self.commands.append(argv)
        if 'patch' in argv:
            payload = json.loads(argv[argv.index('-p')+1])
            self.assertEqual(payload['metadata']['uid'], 'service')
            self.assertEqual(payload['metadata']['resourceVersion'], '19')
            self.assertIn('--dry-run=server', argv)
            value = {'metadata': {'uid':'service','resourceVersion':'19','annotations':{'peering.re8ch.com/ttl-seconds':'120'}}}
        elif 'kubernetes' in argv:
            value = {'metadata': {'uid':'cluster'}}
        else:
            value = {'metadata': {'uid':'service','resourceVersion':'19'}}
        return types.SimpleNamespace(returncode=0, stdout=json.dumps(value), stderr='')

    def setUp(self): self.commands=[]

    def test_preview_is_real_server_dryrun_and_fences_resource_version(self):
        with patch.object(cli.subprocess, 'run', side_effect=self.kube):
            result=cli.run(self.args('--ttl-seconds','120'))
        self.assertEqual(result['delivery'],'server-dry-run')
        self.assertEqual(result['clusterUID'],'cluster')

    def test_target_replacement_rejects_before_patch(self):
        for flags in [('--expected-cluster-uid','other'),('--expected-service-uid','other')]:
            self.commands=[]
            with patch.object(cli.subprocess,'run',side_effect=self.kube), self.assertRaises(ValueError):
                cli.run(self.args('--ttl-seconds','120',*flags))
            self.assertFalse(any('patch' in c for c in self.commands))

    def test_apply_requires_both_explicit_uids_without_connecting(self):
        with patch.object(cli.subprocess,'run') as invoke, self.assertRaises(ValueError):
            cli.run(self.args('--ttl-seconds','120','--apply'))
        invoke.assert_not_called()

    def test_invalid_ttl_rejects_without_connecting(self):
        for ttl in ('29','86401'):
            with patch.object(cli.subprocess,'run') as invoke, self.assertRaises(ValueError):
                cli.run(self.args('--ttl-seconds',ttl))
            invoke.assert_not_called()

    def test_option_and_path_names_never_connect(self):
        for field in ('service', 'namespace'):
            for value in ('--context=foreign', '--kubeconfig=/tmp/foreign', '../other', 'a/b', '.', 'Upper', 'a'*64):
                a = self.args('--ttl-seconds','120')
                setattr(a, field, value)
                with self.subTest(field=field, value=value), patch.object(cli.subprocess,'run') as invoke, self.assertRaises(ValueError):
                    cli.run(a)
                invoke.assert_not_called()

    def test_numeric_leading_service_is_safe_and_server_validated(self):
        a = self.args('--ttl-seconds','120')
        a.service = '1web'
        with patch.object(cli.subprocess,'run',side_effect=self.kube):
            cli.run(a)
        self.assertTrue(any('1web' in c for c in self.commands))
        self.assertTrue(all('--kubeconfig=owner' in c and '--context=test' in c for c in self.commands))

    def test_empty_edit_rejects_without_connecting(self):
        with patch.object(cli.subprocess,'run') as invoke, self.assertRaises(ValueError):
            cli.run(self.args())
        invoke.assert_not_called()

if __name__=='__main__': unittest.main()
