use serde_json::{json, Value};
use std::{
    collections::BTreeMap,
    io::{Read, Write},
    os::unix::fs::OpenOptionsExt,
    process::{Command, Stdio},
    time::{Duration, Instant},
};
pub type Result<T> = std::result::Result<T, String>;
pub struct Opt {
    pub flags: BTreeMap<String, String>,
    pub args: Vec<String>,
    pub apply: bool,
}
impl Opt {
    pub fn get(&self, key: &str) -> &str {
        self.flags.get(key).map(String::as_str).unwrap_or("")
    }
    pub fn parse(args: Vec<String>, allowed: &[&str]) -> Result<Self> {
        let mut o = Self {
            flags: BTreeMap::new(),
            args: vec![],
            apply: false,
        };
        let mut it = args.into_iter();
        while let Some(a) = it.next() {
            if a == "--apply" {
                o.apply = true
            } else if let Some(k) = a.strip_prefix("--") {
                let (k, v) = if let Some((k, v)) = k.split_once('=') {
                    (k.to_owned(), v.to_owned())
                } else {
                    (
                        k.to_owned(),
                        it.next().ok_or(format!("missing value for {a}"))?,
                    )
                };
                if !allowed.contains(&k.as_str()) {
                    return Err(format!("unknown option --{k}"));
                }
                if o.flags.insert(k.clone(), v).is_some() {
                    return Err(format!("duplicate option --{k}"));
                }
            } else {
                o.args.push(a)
            }
        }
        for key in ["kubeconfig", "context", "namespace"] {
            if o.get(key).is_empty() {
                return Err(format!("--{key} is required"));
            }
        }
        if !dns(o.get("namespace"), false) {
            return Err("invalid namespace".into());
        }
        Ok(o)
    }
    pub fn kube(&self, args: &[String]) -> Result<Value> {
        let mut child = Command::new("kubectl")
            .args([
                format!("--kubeconfig={}", self.get("kubeconfig")),
                format!("--context={}", self.get("context")),
                "--request-timeout=20s".into(),
            ])
            .args(args)
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .map_err(|e| e.to_string())?;
        // Drain both pipes concurrently; bound the process even if kubectl ignores its request timeout.
        let mut stdout = child.stdout.take().unwrap();
        let mut stderr = child.stderr.take().unwrap();
        let a = std::thread::spawn(move || {
            let mut b = vec![];
            stdout.read_to_end(&mut b).map(|_| b)
        });
        let b = std::thread::spawn(move || {
            let mut b = vec![];
            stderr.read_to_end(&mut b).map(|_| b)
        });
        let deadline = Instant::now() + Duration::from_secs(30);
        let status = loop {
            if let Some(s) = child.try_wait().map_err(|e| e.to_string())? {
                break s;
            }
            if Instant::now() > deadline {
                let _ = child.kill();
                let _ = child.wait();
                return Err("kubectl process timeout".into());
            }
            std::thread::sleep(Duration::from_millis(15))
        };
        let stdout = a
            .join()
            .map_err(|_| "stdout reader failed")?
            .map_err(|e| e.to_string())?;
        let stderr = b
            .join()
            .map_err(|_| "stderr reader failed")?
            .map_err(|e| e.to_string())?;
        if !status.success() {
            let _ = stderr;
            return Err(format!("kubectl API operation failed ({status}); check customer connectivity and RBAC with kubectl"));
        }
        serde_json::from_slice(&stdout).map_err(|e| e.to_string())
    }
    pub fn get_object(&self, resource: &str, name: &str, namespace: bool) -> Result<Value> {
        let mut a = vec!["get".into(), resource.into()];
        if !name.is_empty() {
            a.push(name.into())
        }
        if namespace {
            a.extend(["-n".into(), self.get("namespace").into()])
        }
        a.extend(["-o".into(), "json".into()]);
        self.kube(&a)
    }
    pub fn cluster(&self) -> Result<String> {
        let v = self.kube(&[
            "get".into(),
            "service".into(),
            "kubernetes".into(),
            "-n".into(),
            "default".into(),
            "-o".into(),
            "json".into(),
        ])?;
        Ok(text(&v["metadata"]["uid"])?.into())
    }
    pub fn patch(
        &self,
        resource: &str,
        name: &str,
        namespace: bool,
        patch: &Value,
    ) -> Result<Value> {
        let mut a = vec!["patch".into(), resource.into(), name.into()];
        if namespace {
            a.extend(["-n".into(), self.get("namespace").into()])
        }
        a.extend([
            "--type=merge".into(),
            "-p".into(),
            patch.to_string(),
            "-o".into(),
            "json".into(),
        ]);
        if !self.apply {
            a.push("--dry-run=server".into())
        }
        let v = self.kube(&a)?;
        if self.apply {
            self.get_object(resource, name, namespace)
        } else {
            Ok(v)
        }
    }
    pub fn fence(&self, key: &str, actual: &str) -> Result<()> {
        if !self.get(key).is_empty() && self.get(key) != actual {
            return Err(format!("{key} mismatch; review a fresh preview"));
        }
        Ok(())
    }
    pub fn require(&self, keys: &[&str]) -> Result<()> {
        if self.apply && keys.iter().any(|k| self.get(k).is_empty()) {
            return Err(format!("--apply requires {}", keys.join(", ")));
        }
        Ok(())
    }
}
pub fn text(v: &Value) -> Result<&str> {
    v.as_str()
        .filter(|v| !v.is_empty())
        .ok_or("missing resource identity or version".into())
}
pub fn dns(v: &str, sub: bool) -> bool {
    if v.is_empty() || v.len() > if sub { 253 } else { 63 } {
        return false;
    }
    v.split('.').all(|p| {
        !p.is_empty()
            && p.len() <= 63
            && (p.as_bytes()[0].is_ascii_lowercase() || p.as_bytes()[0].is_ascii_digit())
            && (p.as_bytes()[p.len() - 1].is_ascii_lowercase()
                || p.as_bytes()[p.len() - 1].is_ascii_digit())
            && p.bytes()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
    }) && (sub || !v.contains('.'))
}
pub fn number(o: &Opt, key: &str, min: i64, max: i64) -> Result<i64> {
    let n = o
        .get(key)
        .parse::<i64>()
        .map_err(|_| format!("invalid --{key}"))?;
    if n < min || n > max {
        return Err(format!("--{key} must be between {min} and {max}"));
    }
    Ok(n)
}
pub fn finish(name: &str, help: &str, allowed: &[&str], run: fn(&Opt) -> Result<Value>) {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.len() == 1 && ["--help", "-h", "--version"].contains(&args[0].as_str()) {
        if args[0] == "--version" {
            println!("{name} 0.1.0-dev (Rust)")
        } else {
            println!("{name} {help}\nRequires customer-installed kubectl and explicit --kubeconfig, --context, --namespace.")
        }
        return;
    }
    let result = (|| {
        let o = Opt::parse(args, allowed)?;
        let value = run(&o)?;
        let b = serde_json::to_vec_pretty(&value).map_err(|e| e.to_string())?;
        if !o.get("receipt").is_empty() {
            let path = std::path::Path::new(o.get("receipt"));
            if path
                .symlink_metadata()
                .map(|m| m.file_type().is_symlink())
                .unwrap_or(false)
            {
                return Err("receipt symlinks are not allowed".into());
            }
            let temporary = path.with_file_name(format!(
                ".receipt-{}-{}",
                std::process::id(),
                std::time::SystemTime::now()
                    .duration_since(std::time::UNIX_EPOCH)
                    .map_err(|e| e.to_string())?
                    .as_nanos()
            ));
            let write = (|| {
                let mut f = std::fs::OpenOptions::new()
                    .write(true)
                    .create_new(true)
                    .mode(0o600)
                    .custom_flags(libc::O_NOFOLLOW)
                    .open(&temporary)
                    .map_err(|e| e.to_string())?;
                f.write_all(&b).map_err(|e| e.to_string())?;
                f.sync_all().map_err(|e| e.to_string())?;
                std::fs::rename(&temporary, path).map_err(|e| e.to_string())
            })();
            if write.is_err() {
                let _ = std::fs::remove_file(&temporary);
            }
            write?;
        }
        println!("{}", String::from_utf8_lossy(&b));
        Ok::<(), String>(())
    })();
    if let Err(e) = result {
        eprintln!("{}", json!({"error":e}));
        std::process::exit(1)
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn names() {
        for bad in ["-oops", "a..b", "a/../b", "UPPER", "a_b"] {
            assert!(!dns(bad, true))
        }
        assert!(dns("node.zone", true));
        assert!(!dns("node.zone", false));
    }
    #[test]
    fn parser_rejects_duplicates() {
        let args = ["--context", "x", "--context", "y"]
            .iter()
            .map(|v| v.to_string())
            .collect();
        assert!(Opt::parse(args, &["context"]).is_err());
    }
}
