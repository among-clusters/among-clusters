#!/usr/bin/env python3
"""Native API and Hub TLS cold recovery; no Agent or global RBAC required."""
import argparse,base64,hashlib,json,os,pathlib,secrets,socket,ssl,subprocess,time,urllib.request,urllib.error,uuid,yaml
p=argparse.ArgumentParser();p.add_argument('--kubeconfig',required=True);p.add_argument('--output',required=True);p.add_argument('--runtime-image',default='pillars-local/among-runtime:recovered-final-arm64');p.add_argument('--api-image',default='pillars-local/among-api:recovered-final-arm64');a=p.parse_args()
out=pathlib.Path(a.output);out.mkdir(parents=True,exist_ok=False);out.chmod(0o700);priv=out/'private';priv.mkdir(mode=0o700)
root=pathlib.Path(__file__).resolve().parents[2];suffix=uuid.uuid4().hex[:7];ns='delivery-among-fault-'+suffix;cluster='fault-'+suffix;events=[];created=False;forward=None
kc=['kubectl','--kubeconfig',a.kubeconfig,'--context','kind-pillars-infra-acceptance']
def run(args,**kw):
 r=subprocess.run(args,capture_output=True,**kw)
 if r.returncode:(out/'command-error.json').write_text(json.dumps({'args':args,'stderr':r.stderr.decode(errors='replace')},indent=2));r.check_returncode()
 return r

def kube(*args,**kw):return run(kc+list(args),**kw)
def obj(kind,name):return json.loads(kube('-n',ns,'get',kind,name,'-o','json').stdout)
def put(name,data):f=priv/name;f.write_bytes(data if isinstance(data,bytes) else data.encode());f.chmod(0o600);return f
def apply(items):
 for d in items:
  assert d['kind'] not in ['ClusterRole','ClusterRoleBinding','CustomResourceDefinition'],d['kind']
  d.setdefault('metadata',{})['namespace']=ns
 kube('apply','-f','-',input=json.dumps({'apiVersion':'v1','kind':'List','items':items}).encode())
def secret(name,data,t='Opaque'):
 apply([{'apiVersion':'v1','kind':'Secret','metadata':{'name':name},'type':t,'data':{k:base64.b64encode(v if isinstance(v,bytes) else v.encode()).decode() for k,v in data.items()}}])
def checkpoint():
 (out/'events.json').write_text(json.dumps(events,indent=2))
def wait(fn,seconds=75):
 end=time.monotonic()+seconds;last=None
 while time.monotonic()<end:
  try:return fn()
  except Exception as e:last=e;time.sleep(.6)
 raise AssertionError(str(last))
def deployment_ready(name):
 d=obj('deployment',name);assert d['status'].get('readyReplicas',0)==1;return d

def manifest(chart,release,values):
 f=put(release+'-values.json',json.dumps(values));raw=run(['helm','template',release,str(root/'charts'/chart),'--namespace',ns,'-f',str(f)]).stdout
 docs=[d for d in yaml.safe_load_all(raw) if d]
 for d in docs:
  if d['kind']=='ClusterRole':d['kind']='Role';d['metadata']['name']='fault-'+d['metadata']['name']
  elif d['kind']=='ClusterRoleBinding':d['kind']='RoleBinding';d['metadata']['name']='fault-'+d['metadata']['name']
  if d['kind']=='RoleBinding' and d['roleRef']['kind']=='ClusterRole':d['roleRef']['kind']='Role';d['roleRef']['name']='fault-'+d['roleRef']['name']
  assert d['kind'] not in ['ClusterRole','ClusterRoleBinding','CustomResourceDefinition']
  for subject in d.get('subjects',[]):assert subject.get('namespace',ns)==ns
 apply(docs)
 # Public workload/RBAC shape only, no material Secret manifests are saved here.
 (out/(release+'-namespaced-manifests.json')).write_text(json.dumps(docs,indent=2))

def leaf(stem,hostname,serial,node_ip):
 run(['openssl','req','-new','-newkey','rsa:2048','-nodes','-keyout',str(priv/(stem+'.key')),'-out',str(priv/(stem+'.csr')),'-subj','/CN='+hostname])
 ext=put(stem+'.extensions',f'subjectAltName=DNS:{hostname}'+(f',DNS:among-clusters-hub.{ns}.svc,IP:127.0.0.1,IP:{node_ip}' if hostname=='localhost' else '')+'\nbasicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n')
 run(['openssl','x509','-req','-in',str(priv/(stem+'.csr')),'-CA',str(priv/'ca.crt'),'-CAkey',str(priv/'ca.key'),'-set_serial',str(serial),'-out',str(priv/(stem+'.crt')),'-days','1','-extfile',str(ext)])
 run(['openssl','verify','-x509_strict','-CAfile',str(priv/'ca.crt'),str(priv/(stem+'.crt'))])
 return {'tls.crt':(priv/(stem+'.crt')).read_bytes(),'tls.key':(priv/(stem+'.key')).read_bytes()}
ctx=None;node_ip=None;admin=secrets.token_urlsafe(36);token=secrets.token_urlsafe(36);put('operator.token',token)
def pf():
 global forward
 if forward:forward.terminate();forward.wait(timeout=5)
 forward=subprocess.Popen(kc+['-n',ns,'port-forward','deployment/among-clusters-hub','18943:8080','--address','127.0.0.1'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
def request(path='/healthz',body=None):
 req=urllib.request.Request('https://127.0.0.1:18943'+path,data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json','Authorization':'Bearer '+admin})
 with urllib.request.urlopen(req,context=ctx,timeout=5) as res:
  raw=res.read();return json.loads(raw) if raw else {}
def serial(hostname):
 with socket.create_connection(('127.0.0.1',18943),timeout=3) as s:
  with ctx.wrap_socket(s,server_hostname=hostname) as t:return int(t.getpeercert()['serialNumber'],16)
def cli(*args,ok=True):
 cmd=['docker','run','--rm','--pull=never','--network','kind','--user',f'{os.getuid()}:{os.getgid()}','-v',f'{priv}:/fixture:ro','--entrypoint','/usr/local/bin/among-http',a.api_image,'--endpoint',f'https://{node_ip}:31647','--ca-file','/fixture/ca.crt','--token-file','/fixture/operator.token']+list(args)
 r=subprocess.run(cmd,capture_output=True)
 if ok:assert r.returncode==0,r.stderr.decode(errors='replace')
 return json.loads(r.stdout) if r.returncode==0 else {'exit':r.returncode,'error':r.stderr.decode(errors='replace')}
try:
 node=json.loads(kube('get','nodes','-o','json').stdout)['items'];assert len(node)==1 and node[0]['metadata']['name']=='pillars-infra-acceptance-control-plane'
 node_ip=next(x['address'] for x in node[0]['status']['addresses'] if x['type']=='InternalIP');kube('get','crd','peerpolicies.peering.re8ch.com')
 kube('create','namespace',ns);created=True
 for stem in ['ca','wrong-ca']:
  run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(priv/(stem+'.key')),'-out',str(priv/(stem+'.crt')),'-days','1','-subj','/CN='+stem,'-addext','basicConstraints=critical,CA:TRUE','-addext','keyUsage=critical,keyCertSign,cRLSign','-addext','subjectKeyIdentifier=hash'])
 correct=leaf('correct','localhost',2,node_ip);incorrect=leaf('wrong-host','wrong.invalid',3,node_ip)
 ctx=ssl.create_default_context(cafile=str(priv/'ca.crt'));ctx.minimum_version=ssl.TLSVersion.TLSv1_3
 for f in priv.iterdir():f.chmod(0o600)
 secret('hub-admin',{'token':admin});secret('hub-tls',correct,'kubernetes.io/tls');secret('api-auth',{'token':token});secret('api-tls',correct,'kubernetes.io/tls')
 runtime_digest=json.loads(run(['docker','image','inspect',a.runtime_image]).stdout)[0]['RepoDigests'][0].split('@')[1];api_digest=json.loads(run(['docker','image','inspect',a.api_image]).stdout)[0]['RepoDigests'][0].split('@')[1]
 manifest('among-clusters-hub','hub',{'image':{'repository':'docker.io/pillars-local/among-runtime','digest':runtime_digest},'adminTokenSecret':'hub-admin','replicaCount':1,'publication':{'enabled':False},'tls':{'existingSecret':'hub-tls'},'networkPolicy':{'enabled':False},'service':{'type':'ClusterIP','port':443},'resources':{'requests':{'cpu':'10m','memory':'48Mi'},'limits':{'cpu':'250m','memory':'128Mi'}}})
 wait(lambda:deployment_ready('among-clusters-hub'));pf();wait(request)
 invited=request('/v1/invitations',{'tenant':ns,'ttlSeconds':900,'capabilities':['service','quic-mtls']});invname='among-clusters-invite-'+invited['invitationID']
 def durable():return {name:obj('secret',name)['metadata']['uid'] for name in ['hub-admin','hub-tls',invname]}
 initial=durable();events.append({'phase':'native-hub-tls-baseline','durableUIDs':initial});checkpoint()
 wrong_context=ssl.create_default_context(cafile=str(priv/'wrong-ca.crt'))
 try:
  with urllib.request.urlopen('https://127.0.0.1:18943/healthz',context=wrong_context,timeout=5):pass
 except urllib.error.URLError as e:assert 'CERTIFICATE_VERIFY_FAILED' in str(e);events.append({'phase':'wrong-ca-rejected','verificationError':str(e)})
 else:raise AssertionError('wrong CA accepted')
 wait(request);events.append({'phase':'correct-ca-recovers'});checkpoint()
 secret('hub-tls',incorrect,'kubernetes.io/tls');wait(lambda:(serial('wrong.invalid')==3) or (_ for _ in ()).throw(AssertionError('old cert still projected')),seconds=110)
 try:request()
 except urllib.error.URLError as e:assert 'CERTIFICATE_VERIFY_FAILED' in str(e);events.append({'phase':'wrong-san-rejected','serial':3,'verificationError':str(e)})
 else:raise AssertionError('wrong SAN accepted')
 secret('hub-tls',correct,'kubernetes.io/tls');wait(lambda:(serial('localhost')==2) or (_ for _ in ()).throw(AssertionError('wrong cert still projected')),seconds=110);wait(request);assert durable()==initial;events.append({'phase':'correct-certificate-recovers','durableUIDsRetained':True});checkpoint()
 kube('-n',ns,'scale','deployment/among-clusters-hub','--replicas=0')
 def no_hub():
  pods=json.loads(kube('-n',ns,'get','pods','-l','app.kubernetes.io/name=among-clusters-hub','-o','json').stdout)['items'];assert not pods;return True
 wait(no_hub)
 try:request()
 except Exception:events.append({'phase':'hub-unavailable-refuses-connection'})
 else:raise AssertionError('scaled-down Hub still available')
 time.sleep(12);assert durable()==initial
 kube('-n',ns,'scale','deployment/among-clusters-hub','--replicas=1');wait(lambda:deployment_ready('among-clusters-hub'));pf();wait(request);assert durable()==initial;events.append({'phase':'hub-cold-restart-recovers','adminTlsInvitationUIDsRetained':True});checkpoint()
 apply([{'apiVersion':'peering.re8ch.com/v1alpha1','kind':'PeerPolicy','metadata':{'name':'fault-policy'},'spec':{'peerSelector':{'matchNames':[]},'serviceClasses':['web'],'protocols':['http'],'maxAdvertisements':2}}])
 manifest('among-api','api',{'image':{'repository':'docker.io/pillars-local/among-api','digest':api_digest,'pullPolicy':'Never'},'auth':{'existingSecret':'api-auth'},'tls':{'existingSecret':'api-tls'},'target':{'serviceNamespace':ns,'services':[],'peers':[],'policies':['fault-policy']},'service':{'type':'NodePort','port':8443,'nodePort':31647}})
 wait(lambda:deployment_ready('api-among-api'));wait(lambda:cli('status'))
 # API identity is namespaced/named; no privileges in the installer namespace.
 denied=subprocess.run(kc+['auth','can-i','get','secrets','-n','pillars-system','--as',f'system:serviceaccount:{ns}:api-among-api'],capture_output=True,text=True);assert denied.stdout.strip()=='no'
 put('request.json',json.dumps({'action':'policy.quota.set','target':'fault-policy','parameters':{'maxAdvertisements':3}}));plan=cli('plan','--request-file','/fixture/request.json');put('plan.json',json.dumps(plan));key='fault-'+uuid.uuid4().hex;op=cli('execute','--plan-file','/fixture/plan.json','--idempotency-key',key);policy_uid=obj('peerpolicy','fault-policy')['metadata']['uid']
 kube('-n',ns,'scale','deployment/api-among-api','--replicas=0')
 def no_api():
  pods=json.loads(kube('-n',ns,'get','pods','-l','app.kubernetes.io/name=api-among-api','-o','json').stdout)['items'];assert not pods;return True
 wait(no_api);failure=cli('status',ok=False);assert failure['exit']!=0;assert obj('peerpolicy','fault-policy')['spec']['maxAdvertisements']==3
 kube('-n',ns,'scale','deployment/api-among-api','--replicas=1');wait(lambda:deployment_ready('api-among-api'));wait(lambda:cli('status'));again=cli('execute','--plan-file','/fixture/plan.json','--idempotency-key',key);assert again['operationID']==op['operationID'];assert obj('peerpolicy','fault-policy')['metadata']['uid']==policy_uid
 events.append({'phase':'api-cold-restart-durable-replay','operationID':op['operationID'],'policyUID':policy_uid,'quotaRetained':3});checkpoint()
 put('restore.json',json.dumps({'action':'policy.quota.set','target':'fault-policy','parameters':{'maxAdvertisements':2}}));plan=cli('plan','--request-file','/fixture/restore.json');put('restore-plan.json',json.dumps(plan));cli('execute','--plan-file','/fixture/restore-plan.json','--idempotency-key','restore-'+uuid.uuid4().hex);assert obj('peerpolicy','fault-policy')['spec']['maxAdvertisements']==2
 (out/'summary.json').write_text(json.dumps({'passed':True,'events':events,'runtimeDigest':runtime_digest,'apiDigest':api_digest,'limitations':['Hub/API only; Agent inventory still requires global service list in candidate1, proven separately','Namespaced-only QA RBAC prevents cluster-wide reconcile; not formal Chart tenant isolation','No ClusterRole/ClusterRoleBinding/CRD applied or deleted','No installer pillars-system or original A/B resource changed','No Agent heartbeat or cross-cluster QUIC recovery claim']},indent=2));print('PASS Hub wrongCA/wrongSAN reject and recover, Hub/API cold restart retains material/receipt')
except Exception as e:(out/'failure.json').write_text(json.dumps({'passed':False,'error':str(e),'events':events},indent=2));raise
finally:
 if forward:
  forward.terminate()
  try:forward.wait(timeout=5)
  except subprocess.TimeoutExpired:forward.kill()
 if created:
  for name in ['among-clusters-hub','api-among-api']:
   r=subprocess.run(kc+['-n',ns,'logs','deployment/'+name,'--tail=100'],capture_output=True);(out/(name+'.log')).write_bytes(r.stdout+r.stderr)
  kube('delete','namespace',ns,'--wait=false')
 (priv/'operator.token').unlink(missing_ok=True);checkpoint()
