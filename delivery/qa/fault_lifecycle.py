#!/usr/bin/env python3
"""Concurrent-safe native fault fixture: namespaced RBAC, no global resources."""
import argparse,base64,hashlib,json,os,pathlib,secrets,socket,ssl,subprocess,time,urllib.request,urllib.error,uuid,yaml
p=argparse.ArgumentParser();p.add_argument('--kubeconfig',required=True);p.add_argument('--output',required=True);p.add_argument('--runtime-image',default='pillars-local/among-runtime:scoped-discovery-arm64');a=p.parse_args()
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
def get_secret_state():
 d=obj('secret','fault-identity');return {'uid':d['metadata']['uid'],'publicKeySha256':hashlib.sha256(base64.b64decode(d['data']['public-key'])).hexdigest(),'generation':int(d['metadata']['annotations']['peering.re8ch.com/generation'])}
def registration():return obj('clusteridentity',cluster)['status']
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
def restart_agent(ca_name):
 kube('-n',ns,'patch','deployment','among-clusters-agent','--type=strategic','-p',json.dumps({'spec':{'template':{'spec':{'volumes':[{'name':'hub-ca','secret':{'secretName':ca_name,'defaultMode':288,'items':[{'key':'ca.crt','path':'ca.crt'}]}}]}}}}))
 kube('-n',ns,'rollout','restart','deployment/among-clusters-agent');kube('-n',ns,'rollout','status','deployment/among-clusters-agent','--timeout=90s')

def log_contains(part):
 text=run(kc+['-n',ns,'logs','deployment/among-clusters-agent','--tail=50']).stdout.decode(errors='replace');assert part in text,text;return True

def resumed_after(g,identity):
 s=registration();current=get_secret_state();assert s.get('lastGeneration',0)>g and s['state']=='Ready';assert current['uid']==identity['uid'] and current['publicKeySha256']==identity['publicKeySha256'];return {'status':s,'identity':current}
try:
 node=json.loads(kube('get','nodes','-o','json').stdout)['items'];assert len(node)==1 and node[0]['metadata']['name']=='pillars-infra-acceptance-control-plane'
 node_ip=next(x['address'] for x in node[0]['status']['addresses'] if x['type']=='InternalIP')
 for name in ['clusteridentities','peerpolicies']:kube('get','crd',name+'.peering.re8ch.com') # read-only shared CRDs
 kube('create','namespace',ns);created=True
 for stem in ['ca','wrong-ca']:
  run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(priv/(stem+'.key')),'-out',str(priv/(stem+'.crt')),'-days','1','-subj','/CN='+stem,'-addext','basicConstraints=critical,CA:TRUE','-addext','keyUsage=critical,keyCertSign,cRLSign','-addext','subjectKeyIdentifier=hash'])
 correct=leaf('correct','localhost',2,node_ip);incorrect=leaf('wrong-host','wrong.invalid',3,node_ip)
 ctx=ssl.create_default_context(cafile=str(priv/'ca.crt'));ctx.minimum_version=ssl.TLSVersion.TLSv1_3
 for f in priv.iterdir():f.chmod(0o600)
 secret('hub-admin',{'token':admin});secret('hub-tls',correct,'kubernetes.io/tls');secret('hub-ca',{'ca.crt':(priv/'ca.crt').read_bytes()});secret('wrong-ca',{'ca.crt':(priv/'wrong-ca.crt').read_bytes()})
 runtime_digest=json.loads(run(['docker','image','inspect',a.runtime_image]).stdout)[0]['RepoDigests'][0].split('@')[1]
 image={'repository':'docker.io/pillars-local/among-runtime','digest':runtime_digest}
 manifest('among-clusters-hub','hub',{'image':image,'adminTokenSecret':'hub-admin','replicaCount':1,'publication':{'enabled':False},'tls':{'existingSecret':'hub-tls'},'networkPolicy':{'enabled':False},'service':{'type':'ClusterIP','port':443},'resources':{'requests':{'cpu':'10m','memory':'48Mi'},'limits':{'cpu':'250m','memory':'128Mi'}}})
 wait(lambda:deployment_ready('among-clusters-hub'));pf();wait(request)
 invited=request('/v1/invitations',{'tenant':ns,'ttlSeconds':900,'capabilities':['service','quic-mtls']});secret('invitation',{'invitation-id':invited['invitationID'],'token':invited['token']})
 manifest('among-clusters-agent','agent',{'image':image,'clusterID':cluster,'tenant':ns,'trustDomain':'fault.invalid','hubEndpoint':f'https://among-clusters-hub.{ns}.svc','hubTLS':{'caSecret':'hub-ca'},'identitySecret':'fault-identity','invitation':{'existingSecret':'invitation'},'serviceDiscovery':{'namespace':ns},'syncInterval':'15s','gateway':{'enabled':False},'networkPolicy':{'enabled':False}})
 wait(lambda:deployment_ready('among-clusters-agent'))
 def first():
  s=registration();assert s.get('state')=='Ready' and s.get('lastGeneration',0)>0;return s
 healthy=wait(first);identity=get_secret_state()
 # Fixture identities cannot act on the installer namespace or cluster-wide data.
 for sa in ['among-clusters-hub','among-clusters-agent']:
  for args in [['get','secrets','-n','pillars-system'],['list','peers','--all-namespaces']]:
   r=subprocess.run(kc+['auth','can-i']+args+['--as',f'system:serviceaccount:{ns}:{sa}'],capture_output=True,text=True);assert r.stdout.strip()=='no',(sa,args,r.stdout)
 events.append({'phase':'scoped-baseline','namespace':ns,'identity':identity,'hubGeneration':healthy['lastGeneration'],'crossNamespaceAndClusterPrivileges':'denied'});checkpoint()
 restart_agent('wrong-ca');wait(lambda:log_contains('unknown authority'));frozen=registration()['lastGeneration'];time.sleep(16);assert registration()['lastGeneration']==frozen
 events.append({'phase':'wrong-ca-rejected','hubGenerationFrozen':frozen,'identityPreserved':get_secret_state()['uid']==identity['uid'],'agentPodReadyDoesNotEstablishConnectivity':True});checkpoint()
 restart_agent('hub-ca');recovered=wait(lambda:resumed_after(frozen,identity));events.append({'phase':'correct-ca-recovers','generation':recovered['status']['lastGeneration']});checkpoint()
 secret('hub-tls',incorrect,'kubernetes.io/tls');wait(lambda:(serial('wrong.invalid')==3) or (_ for _ in ()).throw(AssertionError('old cert still projected')),seconds=110)
 restart_agent('hub-ca');wait(lambda:log_contains('wrong.invalid'));wrong_frozen=registration()['lastGeneration'];time.sleep(16);assert registration()['lastGeneration']==wrong_frozen
 events.append({'phase':'wrong-san-rejected','servedCertificateSerial':3,'hubGenerationFrozen':wrong_frozen});checkpoint()
 secret('hub-tls',correct,'kubernetes.io/tls');wait(lambda:(serial('localhost')==2) or (_ for _ in ()).throw(AssertionError('wrong cert still projected')),seconds=110);recovered=wait(lambda:resumed_after(wrong_frozen,identity));events.append({'phase':'correct-certificate-recovers','generation':recovered['status']['lastGeneration']});checkpoint()
 kube('-n',ns,'scale','deployment/among-clusters-hub','--replicas=0')
 def no_hub():
  pods=json.loads(kube('-n',ns,'get','pods','-l','app.kubernetes.io/name=among-clusters-hub','-o','json').stdout)['items'];assert not pods;return True
 wait(no_hub);before_outage=registration();time.sleep(30);after_outage=registration();assert after_outage['lastGeneration']==before_outage['lastGeneration'];assert get_secret_state()['uid']==identity['uid']
 events.append({'phase':'hub-unavailable','generationFrozen':after_outage['lastGeneration'],'persistedStateDuringOutage':after_outage.get('state'),'lastSeenAt':after_outage.get('lastSeenAt'),'limitation':'Identity Ready records last accepted authentication; it is not a live Hub reachability assertion'});checkpoint()
 kube('-n',ns,'scale','deployment/among-clusters-hub','--replicas=1');wait(lambda:deployment_ready('among-clusters-hub'));pf();wait(request);recovered=wait(lambda:resumed_after(after_outage['lastGeneration'],identity));events.append({'phase':'hub-cold-restart-recovers','identity':recovered['identity'],'generation':recovered['status']['lastGeneration']});checkpoint()
 (out/'summary.json').write_text(json.dumps({'passed':True,'events':events,'runtimeDigest':runtime_digest,'limitations':['Namespaced-only QA RBAC intentionally prevents cluster-wide reconcile; not formal production Chart tenant isolation','No ClusterRole/ClusterRoleBinding/CRD is applied or deleted','No installer pillars-system resource or original A/B target is mutated','Signed heartbeat/credential rejection and identity recovery verified; not cross-cluster QUIC traffic','Agent Pod Ready and persisted ClusterIdentity Ready do not mean current Hub connectivity; outage freshness is recorded explicitly']},indent=2));print('PASS scoped Agent wrongCA/wrongSAN reject and recover; Hub cold restart identity retained')
except Exception as e:(out/'failure.json').write_text(json.dumps({'passed':False,'error':str(e),'events':events},indent=2));raise
finally:
 if forward:
  forward.terminate()
  try:forward.wait(timeout=5)
  except subprocess.TimeoutExpired:forward.kill()
 if created:
  for name in ['among-clusters-hub','among-clusters-agent']:
   r=subprocess.run(kc+['-n',ns,'logs','deployment/'+name,'--tail=100'],capture_output=True);(out/(name+'.log')).write_bytes(r.stdout+r.stderr)
  kube('delete','namespace',ns,'--wait=false')
 (priv/'operator.token').unlink(missing_ok=True);checkpoint()
