import copy
import importlib.util
import json
from pathlib import Path
import types
import unittest
from unittest.mock import patch

SPEC=importlib.util.spec_from_file_location('amongctl',Path(__file__).with_name('amongctl.py'))
cli=importlib.util.module_from_spec(SPEC);SPEC.loader.exec_module(cli)


class PeerControls(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        self.state={'peer':{'suspended':False,'localIdentityRef':'owner','remoteIdentityRef':'remote'},
                    'policy':{'maxAdvertisements':2,'serviceClasses':['web'],'directions':['export','import'],'ports':[8080]}}

    def args(self,*commands):
        return cli.parser().parse_args(['--kubeconfig','owner','--context','hub','--namespace','tenant',*commands])

    def kube(self,argv,**kwargs):
        self.calls.append(argv)
        if 'kubernetes' in argv:
            result={'metadata':{'uid':'cluster'}}
        else:
            kind='peer' if cli.RESOURCES['peers'] in argv else 'policy'
            metadata={'uid':kind+'-uid','resourceVersion':'23'}
            result={'metadata':metadata,'spec':copy.deepcopy(self.state[kind])}
            if 'patch' in argv:
                body=json.loads(argv[argv.index('-p')+1])
                self.assertEqual(body['metadata'],metadata)
                expected={'suspended'} if kind=='peer' else {'maxAdvertisements'}
                self.assertEqual(set(body['spec']),expected)
                result['spec'].update(body['spec'])
                if '--dry-run=server' not in argv:self.state[kind]=copy.deepcopy(result['spec'])
        return types.SimpleNamespace(returncode=0,stdout=json.dumps(result),stderr='')

    def test_peer_suspend_and_resume_are_default_server_previews_without_other_field_changes(self):
        for operation,value in [('suspend',True),('resume',False)]:
            with patch.object(cli.subprocess,'run',side_effect=self.kube):
                result=cli.run(self.args('peer',operation,'customer-peer'))
            self.assertEqual(result['observedSpec']['suspended'],value)
            self.assertFalse(self.state['peer']['suspended'])
            self.assertEqual(result['delivery'],'server-dry-run')
            self.assertIn('--dry-run=server',self.calls[-1])

    def test_explicit_apply_requires_and_retains_uid_resource_version_fences(self):
        args=self.args('peer','suspend','customer-peer','--apply','--expected-cluster-uid','cluster',
                       '--expected-peer-uid','peer-uid','--expected-resource-version','23')
        with patch.object(cli.subprocess,'run',side_effect=self.kube):result=cli.run(args)
        self.assertTrue(self.state['peer']['suspended'])
        self.assertEqual(self.state['peer']['localIdentityRef'],'owner')
        self.assertEqual(result['delivery'],'applied')
        self.assertEqual(result['resourceVersion'],'23')

    def test_wrong_or_stale_preview_never_patches(self):
        for field,value in [('expected_cluster_uid','wrong'),('expected_peer_uid','wrong'),('expected_resource_version','old')]:
            self.calls=[]
            args=self.args('peer','suspend','customer-peer','--expected-cluster-uid','cluster',
                           '--expected-peer-uid','peer-uid','--expected-resource-version','23')
            setattr(args,field,value)
            with patch.object(cli.subprocess,'run',side_effect=self.kube), self.assertRaises(ValueError):cli.run(args)
            self.assertFalse(any('patch' in call for call in self.calls))

    def test_mutation_missing_fence_or_invalid_name_quota_never_connects(self):
        commands=[('peer','suspend','peer','--apply'),('peer','resume','peer','--apply','--expected-cluster-uid','cluster','--expected-peer-uid','peer-uid'),
                  ('policy','web','--max-advertisements','-1'),('policy','web','--max-advertisements','10001')]
        for command in commands:
            with patch.object(cli.subprocess,'run') as invoke,self.assertRaises(ValueError):cli.run(self.args(*command))
            invoke.assert_not_called()
        for name in ('--context=foreign','../other','a/b','UPPER'):
            args=self.args('peer','suspend','peer');args.name=name
            with patch.object(cli.subprocess,'run') as invoke,self.assertRaises(ValueError):cli.run(args)
            invoke.assert_not_called()

    def test_quota_zero_is_an_explicit_spec_edit_not_an_unlimited_sentinel(self):
        with patch.object(cli.subprocess,'run',side_effect=self.kube):
            result=cli.run(self.args('policy','web','--max-advertisements','0'))
        self.assertEqual(result['observedSpec']['maxAdvertisements'],0)
        self.assertEqual(result['observedSpec']['ports'],[8080])
        self.assertEqual(self.state['policy']['maxAdvertisements'],2)

    def test_api_conflict_fails_without_force_or_retry(self):
        calls=[]
        def conflict(argv,**kwargs):
            if 'patch' in argv:
                calls.append(argv);return types.SimpleNamespace(returncode=1,stdout='',stderr='Conflict: resourceVersion changed')
            return self.kube(argv,**kwargs)
        args=self.args('peer','suspend','peer','--apply','--expected-cluster-uid','cluster','--expected-peer-uid','peer-uid','--expected-resource-version','23')
        with patch.object(cli.subprocess,'run',side_effect=conflict),self.assertRaisesRegex(ValueError,'Conflict'):cli.run(args)
        self.assertEqual(len(calls),1)
        self.assertNotIn('--force',calls[0])


if __name__=='__main__':unittest.main()
