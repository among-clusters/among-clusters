#!/usr/bin/env python3
"""Owned, reproducible component status. Public artifacts != live API acceptance."""
import argparse,datetime,hashlib,json,os,pathlib,ssl,subprocess,tempfile,urllib.request,urllib.parse,xml.etree.ElementTree as ET
UTC=datetime.timezone.utc
def stamp():return datetime.datetime.now(UTC).isoformat()
def sha(b):return hashlib.sha256(b).hexdigest()
class NoRedirect(urllib.request.HTTPRedirectHandler):
 def redirect_request(self,*args,**kw):return None
def fetch(url,limit=32*1024*1024,headers=None,context=None,no_redirect=False):
 u=urllib.parse.urlparse(url)
 if u.scheme!='https' or not u.hostname or u.username or u.password:raise ValueError('HTTPS source required')
 opener=urllib.request.build_opener(urllib.request.HTTPSHandler(context=context or ssl.create_default_context()),*( [NoRedirect()] if no_redirect else []))
 with opener.open(urllib.request.Request(url,headers=headers or {}),timeout=25)as r:
  if urllib.parse.urlparse(r.url).scheme!='https':raise ValueError('HTTPS redirect required')
  body=r.read(limit+1)
  if len(body)>limit:raise ValueError('response exceeded bounded size')
  return body
def result(state,scope,evidence,reason=None,**extra):
 v={'state':state,'scope':scope,'evidenceURL':evidence,'checkedAt':stamp(),'expiresAt':(datetime.datetime.now(UTC)+datetime.timedelta(days=1)).isoformat()}
 if reason:v['reason']=reason
 return v|extra
def origin(raw):
 u=urllib.parse.urlparse(raw)
 if u.scheme!='https' or not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in ('','/'):raise ValueError('explicit HTTPS origin required')
 return raw.rstrip('/')
def live(config,evidence,schema):
 url=os.getenv('COMPONENT_LIVE_API_URL','');token=os.getenv('COMPONENT_LIVE_API_TOKEN','');ca=os.getenv('COMPONENT_LIVE_API_CA_FILE','')
 scope='configured customer API HTTPS authenticated GET /v1/status; no mutation or business traffic'
 if not url or not token:return result('unknown',scope,evidence,'Live endpoint/token not configured'),result('skipped','Schemathesis generated GET-only checks',evidence,'Live probe not configured')
 try:
  url=origin(url)
  if any(c in token for c in '\r\n'):raise ValueError('invalid token')
  context=ssl.create_default_context(cafile=ca or None);context.minimum_version=ssl.TLSVersion.TLSv1_3
  value=json.loads(fetch(url+'/v1/status',1024*1024,{'Authorization':'Bearer '+token},context,True))
  if not isinstance(value,dict) or value.get('product')!=config['id'] or value.get('apiVersion')!='v1':raise ValueError('unexpected product API identity')
  probe=result('pass',scope,evidence,'Authenticated JSON status observed; resource acceptance remains separately scoped')
 except Exception:return result('fail',scope,evidence,'Authenticated TLS/JSON probe failed; private endpoint and response suppressed'),result('skipped','Schemathesis generated GET-only checks',evidence,'Live probe failed')
 try:
  with tempfile.TemporaryDirectory(prefix='component-contract-')as tmp:
   d=pathlib.Path(tmp);(d/'schema.json').write_text(json.dumps(schema));(d/'auth.toml').write_text('[auth.openapi.bearerAuth]\nbearer = "${COMPONENT_LIVE_API_TOKEN}"\n');(d/'auth.toml').chmod(0o600)
   args=['st','--config-file',str(d/'auth.toml'),'run',str(d/'schema.json'),'--url',url,'--include-method','GET','--phases','coverage,fuzzing','--max-time','20','--max-examples','10','--workers','1','--rate-limit','2/s','--checks','not_a_server_error,response_schema_conformance','--report','junit','--report-dir',str(d/'reports')]
   if ca:args+=['--tls-verify',ca]
   r=subprocess.run(args,capture_output=True,text=True,timeout=90)
   cases=[]
   for p in (d/'reports').rglob('*.xml'):cases+=list(ET.parse(p).getroot().iter('testcase'))
   attempted=sum(c.find('skipped')is None for c in cases)
   state='pass'if r.returncode==0 and attempted>0 else 'fail'
   # No raw Schemathesis logs/reports are published: they may contain auth headers.
   return probe,result(state,'Schemathesis 4.35.0 GET-only generated response-schema and server-error checks; not write lifecycle or full completeness',evidence,testsAttempted=attempted,exitCode=r.returncode)
 except Exception:return probe,result('fail','Schemathesis GET-only generated checks',evidence,'Runner/tool/report failure; no successful coverage claimed')
def collect(config,evidence):
 repo=config['repository'];tag=config['releaseTag'];base='https://github.com/'+repo+'/releases/download/'+tag
 checks={};schema=None
 try:
  raw=fetch(base+'/delivery-manifest.json',2*1024*1024);assert sha(raw)==config['manifestSHA256'];m=json.loads(raw);assert m['sourceCommit']==config['sourceCommit']
  selected=[n for n in m['files']if n=='openapi.json'or n.endswith('.tgz')or n.startswith(config['cli']+'-linux-')]
  assert 'openapi.json'in selected and any(n.startswith(config['cli']+'-linux-')for n in selected)
  for n in selected:
   assert pathlib.PurePosixPath(n).name==n
   body=fetch(base+'/'+n);assert m['files'][n]=='sha256:'+sha(body)
   if n=='openapi.json':schema=json.loads(body)
  checks['artifact']=result('pass','anonymous published manifest + OpenAPI/native CLI/chart asset SHA256; not registry pull/signature/liveAPI',evidence,assetsVerified=len(selected))
 except Exception:checks['artifact']=result('fail','anonymous published manifest and selected artifact integrity',evidence,'Download/identity/hash verification failed')
 try:
  assert schema is not None
  from openapi_spec_validator import validate
  import yaml
  validate(schema);assert yaml.safe_load(pathlib.Path(config['schemaPath']).read_text())==schema
  checks['openapiDocument']=result('pass','released OpenAPI document validation and exact semantic equality with this checkout; not live API',evidence)
 except Exception:checks['openapiDocument']=result('fail','released OpenAPI document and checkout contract',evidence,'Schema unavailable, invalid, or different from release')
 contract=pathlib.Path(os.getenv('COMPONENT_CONTRACT_REPORT','health-contract.json'))
 try:
  c=json.loads(contract.read_text());current=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
  assert c['sourceCommit']==current and c['testsPassed']>0
  checks['apiContract']=result(c['state'],c['scope'],evidence,testsPassed=c['testsPassed'],checkedSourceCommit=current)
 except Exception:checks['apiContract']=result('unknown','native Rust API behavior suite at exact checkout; document validation is separate',evidence,'No source-matching nonempty execution report')
 checks['chartOCI']=result('unknown','anonymous OCI chart manifest/layer pull only; release tgz SHA is separate',None,'OCI pull not executed by the HTTP release-asset check; no registry acceptance claimed')
 if schema is not None:checks['liveAPI'],checks['schemathesis']=live(config,evidence,schema)
 else:
  checks['liveAPI']=result('unknown','configured authenticated live API',evidence,'Released schema unavailable')
  checks['schemathesis']=result('skipped','GET-only generated checks',evidence,'Released schema unavailable')
 hub=config.get('artifactHubAPI')
 if not hub:checks['artifactHub']=result('unknown','Artifact Hub registration/read API only; does not gate product artifacts',None,'Verified package mapping not configured')
 else:
  try:
   assert urllib.parse.urlparse(hub).hostname=='artifacthub.io'
   data=json.loads(fetch(hub,2*1024*1024));assert data.get('package_id')or data.get('name')
   checks['artifactHub']=result('pass','Artifact Hub package metadata availability only; not OCI/chart pull or latest-version acceptance',hub)
  except Exception:checks['artifactHub']=result('fail','Artifact Hub package metadata availability; non-blocking for product artifacts',hub,'Metadata probe failed')
 return {'id':config['id'],'repository':'https://github.com/'+repo,'release':{'tag':tag,'url':'https://github.com/'+repo+'/releases/tag/'+tag,'sourceCommit':config['sourceCommit']},'documentation':{'openapiURL':base+'/openapi.json','scalarURL':None,'runtimeScalarPath':'/docs','docsURL':'https://github.com/'+repo+'/blob/'+config['sourceCommit']+'/'+config['schemaPath']},'checks':checks,'checkedSourceCommit':os.getenv('GITHUB_SHA')or subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()}
def write(out,value):
 out.mkdir(parents=True,exist_ok=True);(out/'component-status.json').write_text(json.dumps(value,indent=2)+'\n')
 lines=['# '+value['id']+' scoped component checks','','Snapshots expire after 24h; artifact/schema/unit results are not live API acceptance.','']
 for key,c in value['checks'].items():lines+=['- '+key+': **'+c['state']+'** — '+c['scope']]
 lines+=['','[Component artifacts]('+value['release']['url']+')','[OpenAPI]('+value['documentation']['openapiURL']+')','Scalar is embedded at the deployed native API /docs; no hosted playground is implied.']
 (out/'STATUS.md').write_text('\n'.join(lines)+'\n')
if __name__=='__main__':
 p=argparse.ArgumentParser();p.add_argument('--config',default='delivery/status/config.json');p.add_argument('--output',required=True);p.add_argument('--evidence-url',required=True);a=p.parse_args();v=collect(json.loads(pathlib.Path(a.config).read_text()),a.evidence_url);write(pathlib.Path(a.output),v)
 raise SystemExit(1 if any(v['checks'][k]['state']=='fail'for k in ['artifact','openapiDocument','apiContract','liveAPI','schemathesis'])else 0)
