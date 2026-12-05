use std::{fs, os::unix::fs::PermissionsExt, process::Command};
#[test]
fn atomic_owner_controls() {
    let dir = std::env::temp_dir().join(format!("amongctl-test-{}", std::process::id()));
    fs::create_dir_all(&dir).unwrap();
    let fake = dir.join("kubectl");
    fs::write(&fake,r##"#!/usr/bin/env python3
import json,sys,os
args=sys.argv[1:]
with open(os.environ['CALLS'],'a') as f:f.write(json.dumps(args)+'\n')
if 'service' in args and 'kubernetes' in args:print(json.dumps({'metadata':{'uid':'cluster'}}));sys.exit(0)
p=os.environ['STATE']
if os.path.exists(p):x=json.load(open(p))
else:x={'metadata':{'uid':'peer','resourceVersion':'23'},'spec':{'suspended':False,'localIdentityRef':'local','remoteIdentityRef':'remote'}}
if 'patch' in args:
 patch=json.loads(args[args.index('-p')+1]);assert patch['metadata']=={'uid':'peer','resourceVersion':'23'}
 if os.environ.get('CONFLICT')=='true': print('SENSITIVE_CREDENTIAL_PLUGIN_OUTPUT',file=sys.stderr);sys.exit(1)
 x['spec'].update(patch['spec'])
 if '--dry-run=server' not in args:json.dump(x,open(p,'w'))
print(json.dumps(x))
"##).unwrap();
    fs::set_permissions(&fake, fs::Permissions::from_mode(0o700)).unwrap();
    let calls = dir.join("calls");
    let state = dir.join("state");
    let call = |args: &[&str], conflict: bool| {
        Command::new(env!("CARGO_BIN_EXE_amongctl"))
            .args([
                "--kubeconfig",
                "-owner",
                "--context",
                "customer",
                "--namespace",
                "owner",
            ])
            .args(args)
            .env(
                "PATH",
                format!("{}:{}", dir.display(), std::env::var("PATH").unwrap()),
            )
            .env("CALLS", &calls)
            .env("STATE", &state)
            .env("CONFLICT", conflict.to_string())
            .output()
            .unwrap()
    };
    let dry = call(&["peer", "suspend", "peer"], false);
    assert!(
        dry.status.success(),
        "{}",
        String::from_utf8_lossy(&dry.stderr)
    );
    assert!(!state.exists());
    assert!(fs::read_to_string(&calls)
        .unwrap()
        .contains("--dry-run=server"));
    let before = fs::read_to_string(&calls).unwrap();
    assert!(!call(&["peer", "suspend", "peer", "--apply"], false)
        .status
        .success());
    assert_eq!(fs::read_to_string(&calls).unwrap(), before);
    for (uid, rv) in [("wrong", "23"), ("peer", "old")] {
        assert!(!call(
            &[
                "peer",
                "suspend",
                "peer",
                "--apply",
                "--expected-cluster-uid",
                "cluster",
                "--expected-peer-uid",
                uid,
                "--expected-resource-version",
                rv
            ],
            false
        )
        .status
        .success());
        assert!(!state.exists())
    }
    let edits = [
        "peer",
        "suspend",
        "peer",
        "--apply",
        "--expected-cluster-uid",
        "cluster",
        "--expected-peer-uid",
        "peer",
        "--expected-resource-version",
        "23",
    ];
    let old = fs::read_to_string(&calls)
        .unwrap()
        .matches("\"patch\"")
        .count();
    let conflict = call(&edits, true);
    assert!(!conflict.status.success());
    assert!(!String::from_utf8_lossy(&conflict.stderr).contains("SENSITIVE"));
    assert_eq!(
        fs::read_to_string(&calls)
            .unwrap()
            .matches("\"patch\"")
            .count(),
        old + 1
    );
    assert!(!state.exists());
    assert!(call(&edits, false).status.success());
    let x: serde_json::Value = serde_json::from_slice(&fs::read(&state).unwrap()).unwrap();
    assert_eq!(x["spec"]["suspended"], true);
    assert_eq!(x["spec"]["localIdentityRef"], "local");
    assert_eq!(x["spec"]["remoteIdentityRef"], "remote");
    fs::remove_dir_all(dir).unwrap();
}
