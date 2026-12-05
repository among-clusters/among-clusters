#!/usr/bin/env python3
"""Run the owner's native behavior unit suite; no live endpoint or credentials."""
import datetime,hashlib,json,pathlib,re,subprocess,sys
cfg=json.loads(pathlib.Path('delivery/status/config.json').read_text())
source=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip()
cmd=['cargo','+1.93.1','test','--locked','--manifest-path',cfg['crateManifest']]
# Tests have no customer credentials: live credentials are supplied only in the later probe step.
r=subprocess.run(cmd,capture_output=True,text=True)
cases=sum(int(x)for x in re.findall(r'test result: ok\. (\d+) passed',r.stdout+r.stderr))
value={'state':'pass'if r.returncode==0 and cases>0 else 'fail','sourceCommit':source,'testsPassed':cases,'exitCode':r.returncode,'command':cmd,'scope':'native Rust API behavior unit tests; not HTTP/Kubernetes/live or full write lifecycle','checkedAt':datetime.datetime.now(datetime.timezone.utc).isoformat()}
out=pathlib.Path(sys.argv[1]);out.parent.mkdir(parents=True,exist_ok=True);out.write_text(json.dumps(value,indent=2)+'\n')
print(json.dumps(value))
raise SystemExit(r.returncode or (0 if cases>0 else 1))
