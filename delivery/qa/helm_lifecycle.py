#!/usr/bin/env python3
"""Owned kind-only native Hub TLS, Agent identity and Rust owner CLI lifecycle."""
import argparse,base64,hashlib,json,os,pathlib,secrets,ssl,subprocess,time,urllib.request,urllib.error,uuid
p=argparse.ArgumentParser();p.add_argument('--runtime-image',required=True);p.add_argument('--api-image',required=True);p.add_argument('--kubeconfig',required=True);p.add_argument('--output',required=True);a=p.parse_args()
out=pathlib.Path(a.output);out.mkdir(parents=True,exist_ok=False);out.chmod(0o700);private=out/'private';private.mkdir(mode=0o700)
root=pathlib.Path(__file__).resolve().parents[2];suffix=uuid.uuid4().hex[:8];ns='delivery-among-'+suffix;cluster='factory-'+suffix;events=[];calls=[];created=False;releases=[]
kc=['kubectl','--kubeconfig',a.kubeconfig,'--context','kind-pillars-infra-acceptance'];hc=['helm','--kubeconfig',a.kubeconfig,'--kube-context','kind-pillars-infra-acceptance']
def save(): (out/'phases.json').write_text(json.dumps(events,indent=2));(out/'calls.json').write_text(json.dumps(calls,indent=2))
def run(args,**kw):
 r=subprocess.run(args,capture_output=True,**kw)
 if r.returncode:
  (out/'last-command-error.json').write_text(json.dumps({'command':args,'exit':r.returncode,'stdout':r.stdout.decode(errors='replace'),'stderr':r.stderr.decode(errors='replace')},indent=2))
  r.check_returncode()
 return r

def kube(*args,**kw):return run(kc+list(args),**kw)
def helm(*args,**kw):return run(hc+list(args),**kw)
def obj(kind,name):return json.loads(kube('-n',ns,'get',kind,name,'-o','json').stdout)
def apply(d):return kube('apply','-f','-',input=json.dumps(d).encode())
def put(name,data):
 f=private/name;f.write_bytes(data if isinstance(data,bytes) else data.encode());f.chmod(0o600);return f

def secret(name,data,t='Opaque'):
 return apply({'apiVersion':'v1','kind':'Secret','metadata':{'name':name,'namespace':ns},'type':t,'data':{k:base64.b64encode(v if isinstance(v,bytes) else v.encode()).decode() for k,v in data.items()}})
def wait(fn,limit=65):
 end=time.monotonic()+limit;last=None
 while time.monotonic()<end:
  try:return fn()
  except Exception as e:last=e;time.sleep(.7)
 raise AssertionError(str(last))

def import_image(image,repo):
 inspect=json.loads(run(['docker','image','inspect',image]).stdout)[0];digest=inspect['RepoDigests'][0].split('@')[1]
 export=subprocess.Popen(['docker','image','save',image],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
 r=run(['docker','exec','-i','pillars-infra-acceptance-control-plane','ctr','--namespace','k8s.io','images','import','--digests','-'],stdin=export.stdout);export.stdout.close();assert export.wait(timeout=20)==0
 source=inspect['RepoTags'][0]
 if '.' not in source.split('/')[0] and ':' not in source.split('/')[0]:source='docker.io/'+source
 ref=repo+'@'+digest
 # Docker save keeps a tag but CRI Never/IfNotPresent needs this exact reference.
 run(['docker','exec','pillars-infra-acceptance-control-plane','ctr','--namespace','k8s.io','images','tag','--force',source,ref])
 run(['docker','exec','pillars-infra-acceptance-control-plane','crictl','inspecti',ref]);return digest

def install(release,chart,values):
 f=put(release+'-values.json',json.dumps(values));releases.append(release)
 helm('install',release,str(root/'charts'/chart),'-n',ns,'-f',str(f),'--wait','--timeout','180s')

admin=secrets.token_urlsafe(36);token=secrets.token_urlsafe(36);put('operator.token',token)
ctx=None;node_ip=None

def http(port,path,method='GET',body=None,bearer=None,expected=200):
 headers={'Content-Type':'application/json'}
 if bearer:headers['Authorization']='Bearer '+bearer
 req=urllib.request.Request(f'https://{node_ip}:{port}'+path,data=None if body is None else json.dumps(body).encode(),headers=headers,method=method)
 # Host tooling uses the owned API proxy tunnel for health/admin only; CLI uses NodePort directly.
 req=urllib.request.Request(f'https://127.0.0.1:{18843 if port==31644 else 18844}'+path,data=None if body is None else json.dumps(body).encode(),headers=headers,method=method)
 try:
  with urllib.request.urlopen(req,context=ctx,timeout=8) as r:code=r.status;raw=r.read()
 except urllib.error.HTTPError as r:code=r.code;raw=r.read()
 try:value=json.loads(raw)
 except ValueError:value={'text':raw.decode(errors='replace')[:200]}
 assert code==expected,(path,code,value);return value

forwards=[]
def forward(resource,local,remote):
 f=subprocess.Popen(kc+['-n',ns,'port-forward',resource,f'{local}:{remote}','--address','127.0.0.1'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);forwards.append(f)

def cli(*args,ok=True):
 cmd=['docker','run','--rm','--pull=never','--network','kind','--user',f'{os.getuid()}:{os.getgid()}','-v',f'{private}:/fixture:ro','--entrypoint','/usr/local/bin/among-http',a.api_image,'--endpoint',f'https://{node_ip}:31645','--ca-file','/fixture/ca.crt','--token-file','/fixture/operator.token']+list(args)
 r=subprocess.run(cmd,capture_output=True)
 row={'command':list(args),'exit':r.returncode,'stdout':r.stdout.decode(errors='replace'),'stderr':r.stderr.decode(errors='replace')};calls.append(row);save()
 if ok:assert r.returncode==0,row
 return json.loads(r.stdout) if r.returncode==0 else row

def identity():
 d=obj('secret','customer-agent-identity');return {'uid':d['metadata']['uid'],'publicKeySha256':hashlib.sha256(base64.b64decode(d['data']['public-key'])).hexdigest(),'generation':int(d['metadata']['annotations']['peering.re8ch.com/generation'])}

try:
 node=json.loads(kube('get','nodes','-o','json').stdout)['items'];assert len(node)==1 and node[0]['metadata']['name']=='pillars-infra-acceptance-control-plane'
 node_ip=next(v['address'] for v in node[0]['status']['addresses'] if v['type']=='InternalIP')
 # Do not adopt another installer's global Roles/Bindings.
 for kind,name in [('clusterrole','among-clusters-hub'),('clusterrolebinding','among-clusters-hub'),('clusterrole','among-clusters-agent-observer'),('clusterrolebinding','among-clusters-agent-observer'),('clusterrole','among-clusters-view')]:
  r=subprocess.run(kc+['get',kind,name,'-o','name'],capture_output=True);assert r.returncode!=0,('existing global resource',kind,name)
 runtime_digest=import_image(a.runtime_image,'docker.io/pillars-local/among-runtime');api_digest=import_image(a.api_image,'docker.io/pillars-local/among-api')
 kube('create','namespace',ns);created=True
 run(['openssl','req','-x509','-newkey','rsa:2048','-nodes','-keyout',str(private/'ca.key'),'-out',str(private/'ca.crt'),'-days','1','-subj','/CN=Pillars Among QA CA','-addext','basicConstraints=critical,CA:TRUE','-addext','keyUsage=critical,keyCertSign,cRLSign','-addext','subjectKeyIdentifier=hash'])
 run(['openssl','req','-new','-newkey','rsa:2048','-nodes','-keyout',str(private/'tls.key'),'-out',str(private/'tls.csr'),'-subj','/CN=localhost'])
 ext=put('extensions',f'subjectAltName=DNS:localhost,DNS:among-clusters-hub.{ns}.svc,DNS:api-among-api.{ns}.svc,IP:127.0.0.1,IP:{node_ip}\nbasicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid,issuer\n')
 run(['openssl','x509','-req','-in',str(private/'tls.csr'),'-CA',str(private/'ca.crt'),'-CAkey',str(private/'ca.key'),'-set_serial','2','-out',str(private/'tls.crt'),'-days','1','-extfile',str(ext)])
 run(['openssl','verify','-x509_strict','-CAfile',str(private/'ca.crt'),str(private/'tls.crt')])
 for f in private.iterdir():f.chmod(0o600)
 ctx=ssl.create_default_context(cafile=str(private/'ca.crt'));ctx.minimum_version=ssl.TLSVersion.TLSv1_3
 tls={'tls.crt':(private/'tls.crt').read_bytes(),'tls.key':(private/'tls.key').read_bytes()}
 secret('hub-admin',{'token':admin});secret('hub-tls',tls,'kubernetes.io/tls');secret('hub-ca',{'ca.crt':(private/'ca.crt').read_bytes()});secret('api-auth',{'token':token});secret('api-tls',tls,'kubernetes.io/tls')
 image={'repository':'docker.io/pillars-local/among-runtime','digest':runtime_digest}
 hub={'image':image,'adminTokenSecret':'hub-admin','replicaCount':1,'reconcileInterval':'15s','publication':{'enabled':False},'tls':{'existingSecret':'hub-tls'},'service':{'type':'NodePort','port':443,'nodePort':31644},'networkPolicy':{'enabled':False},'managedAccess':{'enabled':False}}
 install('hub','among-clusters-hub',hub);forward('deployment/among-clusters-hub',18843,8080);wait(lambda:http(31644,'/healthz'))
 http(31644,'/v1/invitations','POST',{'tenant':ns},bearer='wrong',expected=401)
 invitation=http(31644,'/v1/invitations','POST',{'tenant':ns,'ttlSeconds':900,'capabilities':['service','quic-mtls']},bearer=admin,expected=201)
 secret('agent-invitation',{'invitation-id':invitation['invitationID'],'token':invitation['token']})
 events.append({'phase':'native-hub-tls-invitation','tls':'TLS1.3','adminReject':401,'invitationAccepted':201});save()
 agent={'image':image,'clusterID':cluster,'tenant':ns,'trustDomain':'factory.invalid','hubEndpoint':f'https://among-clusters-hub.{ns}.svc','hubTLS':{'caSecret':'hub-ca'},'identitySecret':'customer-agent-identity','invitation':{'existingSecret':'agent-invitation'},'syncInterval':'15s','gateway':{'enabled':True,'listener':{'enabled':False}},'networkPolicy':{'enabled':False},'managedAccess':{'enabled':False}}
 install('agent','among-clusters-agent',agent)
 def registered():
  d=obj('clusteridentity',cluster);assert d['status']['state']=='Ready' and d['status']['lastGeneration']>=1,d;return d
 registered_identity=wait(registered);before_identity=identity();events.append({'phase':'agent-register-heartbeat-over-customer-tls','identityUID':before_identity['uid'],'lastGeneration':registered_identity['status']['lastGeneration']});save()
 # Temporary QA owner objects only. None are defaults in a product profile.
 service={'apiVersion':'v1','kind':'Service','metadata':{'name':'qa-export','namespace':ns,'annotations':{'peering.re8ch.com/protocol':'http','peering.re8ch.com/service-class':'web','peering.re8ch.com/policy-ref':'qa-policy','peering.re8ch.com/target-peers':'qa-peer','peering.re8ch.com/ttl-seconds':'60'}},'spec':{'ports':[{'name':'http','port':8080,'targetPort':8080}],'selector':{'app':'not-a-business-workload'}}};apply(service)
 apply({'apiVersion':'peering.re8ch.com/v1alpha1','kind':'Peer','metadata':{'name':'qa-peer','namespace':ns},'spec':{'localIdentityRef':cluster,'remoteIdentityRef':'not-enrolled-remote','invitationRef':invitation['invitationID'],'transports':['quic-mtls'],'suspended':False}})
 apply({'apiVersion':'peering.re8ch.com/v1alpha1','kind':'PeerPolicy','metadata':{'name':'qa-policy','namespace':ns},'spec':{'peerSelector':{'matchNames':['qa-peer']},'serviceClasses':['web'],'protocols':['http'],'ports':[8080],'directions':['import','export'],'maxAdvertisements':2}})
 api={'image':{'repository':'docker.io/pillars-local/among-api','digest':api_digest,'pullPolicy':'Never'},'auth':{'existingSecret':'api-auth'},'tls':{'existingSecret':'api-tls'},'target':{'serviceNamespace':ns,'services':['qa-export'],'peers':['qa-peer'],'policies':['qa-policy'],'allowEmpty':False},'service':{'type':'NodePort','port':8443,'nodePort':31645}}
 install('api','among-api',api);forward('deployment/api-among-api',18844,8443);wait(lambda:http(31645,'/v1/status',bearer=token));cli('status');cli('resources','identities')
 deny=subprocess.run(kc+['auth','can-i','get','secrets','-n',ns,'--as',f'system:serviceaccount:{ns}:api-among-api'],capture_output=True,text=True);assert deny.stdout.strip()=='no'
 operation_counter=0
 def execute(action,target,parameters):
  global operation_counter
  for attempt in range(3):
   operation_counter+=1;request_file=put(f'request-{operation_counter}.json',json.dumps({'action':action,'target':target,'parameters':parameters}));plan=cli('plan','--request-file','/fixture/'+request_file.name)
   pf=put(f'plan-{operation_counter}.json',json.dumps(plan));key='native-'+uuid.uuid4().hex
   args=['execute','--plan-file','/fixture/'+pf.name,'--idempotency-key',key]
   result=cli(*args,ok=False)
   if 'operationID' not in result:
    if '412' in result['stderr'] or '409' in result['stderr']:continue
    raise AssertionError(result)
   replay=cli(*args);assert replay['operationID']==result['operationID'];cli('operation',result['operationID']);return result
  raise AssertionError('target changed during every bounded preview/apply attempt')
 execute('policy.quota.set','qa-policy',{'maxAdvertisements':3});assert obj('peerpolicy','qa-policy')['spec']['maxAdvertisements']==3
 execute('policy.quota.set','qa-policy',{'maxAdvertisements':2});assert obj('peerpolicy','qa-policy')['spec']['maxAdvertisements']==2
 execute('peer.suspend','qa-peer',{})
 def suspended():
  d=obj('peer','qa-peer');assert d['spec']['suspended'] is True and d['status']['state']=='Suspended';return d
 wait(suspended,limit=40)
 execute('peer.resume','qa-peer',{})
 def resumed():
  d=obj('peer','qa-peer');assert d['spec']['suspended'] is False and d['status']['state']=='PendingConfirmation';return d
 wait(resumed,limit=40)
 execute('export.set','qa-export',{'enabled':True,'ttlSeconds':90});d=obj('service','qa-export');assert d['metadata']['labels']['peering.re8ch.com/advertise']=='true' and d['metadata']['annotations']['peering.re8ch.com/ttl-seconds']=='90'
 execute('export.set','qa-export',{'enabled':False,'ttlSeconds':60});d=obj('service','qa-export');assert 'peering.re8ch.com/advertise' not in d['metadata'].get('labels',{}) and d['metadata']['annotations']['peering.re8ch.com/ttl-seconds']=='60'
 events.append({'phase':'native-owner-cli-all4-actions','quota':'2->3->2','peer':'PendingConfirmation->Suspended->PendingConfirmation','export':'off->on90->off60','idempotentReplay':True,'secretsPermission':'denied'});save()
 # Agent Recreate upgrade must keep the signing identity and monotonic generation.
 initial=identity();helm('upgrade','agent',str(root/'charts/among-clusters-agent'),'-n',ns,'--reuse-values','--set','resources.requests.cpu=30m','--wait','--timeout','180s')
 def advanced():
  v=identity();assert v['uid']==initial['uid'] and v['publicKeySha256']==initial['publicKeySha256'] and v['generation']>initial['generation'];registered();return v
 after=wait(advanced);events.append({'phase':'agent-upgrade-identity-retained','before':initial,'after':after});save()
 # API restarts retain owner target identities and previously executed receipts.
 target_uids={kind:obj(kind,name)['metadata']['uid'] for kind,name in [('peer','qa-peer'),('peerpolicy','qa-policy'),('service','qa-export')]}
 kube('-n',ns,'rollout','restart','deployment/api-among-api');kube('-n',ns,'rollout','status','deployment/api-among-api','--timeout=120s');wait(lambda:cli('status'));assert {kind:obj(kind,name)['metadata']['uid'] for kind,name in [('peer','qa-peer'),('peerpolicy','qa-policy'),('service','qa-export')]}==target_uids
 events.append({'phase':'api-restart-owner-uids-retained','uids':target_uids});save()
 (out/'summary.json').write_text(json.dumps({'passed':True,'sourceCommit':run(['git','rev-parse','HEAD']).stdout.decode().strip(),'runtimeImage':a.runtime_image,'runtimeDigest':runtime_digest,'apiImage':a.api_image,'apiDigest':api_digest,'events':events,'limitations':['Owned disposable single Kubernetes cluster: not physical multi-cluster or QUIC consumer delivery','Gateway is idle; no real remote identity was forged or marked Ready','QA Peer/Policy/Service are temporary and never included as product defaults','Native management TLS/customer CA/Agent signed heartbeat and all4 CLI actions verified; consumer traffic is separate','QA explicitly disables legacy platform NetworkPolicy, so does not claim network-policy isolation']},indent=2));print('PASS native Hub TLS/invitation/Agent heartbeat/all4 Rust CLI actions/identity-preserving upgrade')
except Exception as e:
 (out/'failure.json').write_text(json.dumps({'passed':False,'error':str(e),'completedPhases':events},indent=2));raise
finally:
 for f in forwards:f.terminate()
 for f in forwards:
  try:f.wait(timeout=5)
  except subprocess.TimeoutExpired:f.kill()
 if created:
  cleanup_errors=[]
  for name in ['among-clusters-hub','among-clusters-agent','among-clusters-gateway','api-among-api']:
   r=subprocess.run(kc+['-n',ns,'logs','deployment/'+name],capture_output=True);(out/(name+'.log')).write_bytes(r.stdout+r.stderr)
  # Runtime-owned identity and routes must survive chart uninstall, before QA namespace cleanup.
  preserved=None
  try:preserved=identity()
  except Exception:pass
  for release in reversed(releases):
   removed=subprocess.run(hc+['uninstall',release,'-n',ns,'--wait','--timeout','120s'],capture_output=True)
   if removed.returncode:cleanup_errors.append({'release':release,'stderr':removed.stderr.decode(errors='replace')})
  if preserved:
   try:after=identity();assert after['uid']==preserved['uid'] and after['publicKeySha256']==preserved['publicKeySha256'];events.append({'phase':'uninstall-retains-runtime-identity','identityUID':after['uid']})
   except Exception as e:
    cleanup_errors.append({'identityRetentionError':str(e)});(out/'retention-failure.json').write_text(json.dumps({'error':str(e)}))
  kube('delete','namespace',ns,'--wait=false')
  if (out/'summary.json').exists():
   final=json.loads((out/'summary.json').read_text());final['events']=events;final['passed']=not cleanup_errors;final['cleanupErrors']=cleanup_errors;(out/'summary.json').write_text(json.dumps(final,indent=2))
  if cleanup_errors:raise AssertionError('owned release cleanup or identity retention failed; see evidence')
 (private/'operator.token').unlink(missing_ok=True);save()
