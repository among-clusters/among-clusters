import importlib.util,json,os,pathlib,tempfile,unittest
from unittest import mock
spec=importlib.util.spec_from_file_location('owned_status',pathlib.Path(__file__).with_name('check.py'));m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class ScopeTests(unittest.TestCase):
 def test_no_credentials_is_not_live_success(self):
  with mock.patch.dict(os.environ,{},clear=True):
   live,generated=m.live({'id':'among'},'https://example.invalid/evidence',{})
  self.assertEqual(live['state'],'unknown');self.assertEqual(generated['state'],'skipped')
 def test_https_origin_boundary(self):
  self.assertEqual(m.origin('https://api.example.invalid:443/'),'https://api.example.invalid:443')
  for url in ['http://localhost','https://u:p@host','https://host/path','https://host?q=secret']:
   with self.assertRaises(ValueError):m.origin(url)
 def test_wrong_manifest_cannot_turn_green(self):
  config={'id':'among','repository':'pillars-infra/among-clusters','releaseTag':'api-vtest','manifestSHA256':'0'*64,'sourceCommit':'x','cli':'among','schemaPath':'api/openapi.yaml'}
  with mock.patch.object(m,'fetch',return_value=b'{}'),mock.patch.dict(os.environ,{},clear=True):
   result=m.collect(config,'https://example.invalid/evidence')
  self.assertEqual(result['checks']['artifact']['state'],'fail');self.assertEqual(result['checks']['artifactHub']['state'],'unknown');self.assertEqual(result['checks']['chartOCI']['state'],'unknown')
 def test_zero_case_generated_run_cannot_pass(self):
  with mock.patch.dict(os.environ,{'COMPONENT_LIVE_API_URL':'https://example.invalid','COMPONENT_LIVE_API_TOKEN':'synthetic-token-'+'x'*32},clear=True),mock.patch.object(m,'fetch',return_value=b'{"product":"among","apiVersion":"v1"}'),mock.patch.object(m.subprocess,'run',return_value=mock.Mock(returncode=0)):
   live,generated=m.live({'id':'among'},'https://example.invalid/evidence',{})
  self.assertEqual(live['state'],'pass');self.assertEqual(generated['state'],'fail');self.assertEqual(generated['testsAttempted'],0)
if __name__=='__main__':unittest.main()
