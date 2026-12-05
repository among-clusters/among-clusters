#!/usr/bin/env python3
"""Helm contract checks: TLS, immutable images, exact mutation identities, no Secret adoption."""
import pathlib,subprocess,json,yaml
root=pathlib.Path(__file__).resolve().parents[2]
chart=root/'charts'/'among-api'
base=['helm','template','contract',str(chart),'--namespace','owner-lab','--set','image.digest=sha256:'+'1'*64,'--set','auth.existingSecret=owner-auth','--set','tls.existingSecret=owner-tls']
base += ['--set','target.peers[0]=fixture']
def render(args=base,ok=True):
 p=subprocess.run(args,capture_output=True,text=True)
 if not ok: assert p.returncode!=0,p.stdout; return
 assert p.returncode==0,p.stderr
 return [d for d in yaml.safe_load_all(p.stdout) if d]
docs=render();assert not any(d['kind'] in ['Secret','ConfigMap'] for d in docs)
deployment=next(d for d in docs if d['kind']=='Deployment');pod=deployment['spec']['template']['spec'];container=pod['containers'][0]
assert deployment['spec']['replicas']==1 and pod['securityContext']['runAsNonRoot'] and container['securityContext']['readOnlyRootFilesystem']
assert '@sha256:' in container['image'];assert all('subPath' not in m for m in container['volumeMounts'])
assert container['readinessProbe']['httpGet']['scheme']=='HTTPS'
mutations=[]
for d in docs:
 for rule in d.get('rules',[]):
  assert '*' not in rule.get('resources',[]) and '*' not in rule.get('verbs',[])
  if 'patch' in rule['verbs']:assert rule.get('resourceNames');mutations.append(rule)
assert mutations
for key in ['image.digest=','auth.existingSecret=','tls.existingSecret=','unknownNamespace=foreign','service.nodePort=12']:
 render(base+['--set',key],ok=False)
assert render(base+['--set','enabled=false'])==[]
print('PASS immutable/native TLS/non-root/projection/scoped RBAC/no credential ownership/schema boundaries')
