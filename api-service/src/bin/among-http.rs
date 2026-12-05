use serde_json::{json, Value};
use std::{collections::BTreeMap, env, fs};
#[tokio::main]
async fn main() {
    if let Err(e) = run().await {
        eprintln!(
            "{}",
            json!({"error":{"code":"client_error","message":e.to_string()}})
        );
        std::process::exit(1)
    }
}
async fn run() -> Result<(), Box<dyn std::error::Error>> {
    let mut flags = BTreeMap::new();
    let mut args = vec![];
    let mut it = env::args().skip(1);
    while let Some(arg) = it.next() {
        if arg == "--help" {
            println!("among-http --endpoint HTTPS_URL --token-file FILE status|resources KIND|plan --request-file DOMAIN_INTENT.json|execute --plan-file FILE --idempotency-key KEY|operation ID\nNative HTTP only; no kubectl or kubeconfig. Loopback HTTP is allowed for isolated validation.");
            return Ok(());
        }
        if let Some(k) = arg.strip_prefix("--") {
            if ![
                "endpoint",
                "token-file",
                "ca-file",
                "kind",
                "service-namespace",
                "target",
                "seconds",
                "request-file",
                "plan-file",
                "idempotency-key",
                "receipt",
            ]
            .contains(&k)
            {
                return Err("unknown option".into());
            }
            let v = it.next().ok_or("missing option value")?;
            if flags.insert(k.to_string(), v).is_some() {
                return Err("duplicate option".into());
            }
        } else {
            args.push(arg)
        }
    }
    let need = |k: &str| {
        flags
            .get(k)
            .map(String::as_str)
            .ok_or("missing required option")
    };
    let endpoint = reqwest::Url::parse(need("endpoint")?)?;
    let local = endpoint
        .host_str()
        .map(|v| ["127.0.0.1", "localhost", "[::1]", "::1"].contains(&v))
        .unwrap_or(false);
    if endpoint.scheme() != "https" && !(endpoint.scheme() == "http" && local) {
        return Err("HTTPS required except loopback validation".into());
    }
    if !endpoint.username().is_empty()
        || endpoint.password().is_some()
        || endpoint.query().is_some()
        || endpoint.fragment().is_some()
    {
        return Err("endpoint must not contain credentials/query/fragment".into());
    }
    let token = fs::read_to_string(need("token-file")?)?;
    let mut builder = reqwest::Client::builder()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(std::time::Duration::from_secs(30));
    if let Some(ca) = flags.get("ca-file") {
        builder = builder.add_root_certificate(reqwest::Certificate::from_pem(&fs::read(ca)?)?);
    }
    let client = builder.build()?;
    let command = args.first().ok_or("command required")?.as_str();
    let base = endpoint.as_str().trim_end_matches('/');
    let mut request = match command {
        "status" => client.get(format!("{base}/v1/{command}")),
        "resources" => {
            if args.len() != 2
                || ![
                    "services",
                    "peers",
                    "policies",
                    "links",
                    "exports",
                    "imports",
                    "identities",
                ]
                .contains(&args[1].as_str())
            {
                return Err("resources KIND required".into());
            }
            client.get(format!("{base}/v1/resources/{}", args[1]))
        }
        "plan" => {
            let intent: Value = serde_json::from_slice(&fs::read(need("request-file")?)?)?;
            client.post(format!("{base}/v1/plans")).json(&intent)
        }
        "execute" => {
            let p: Value = serde_json::from_slice(&fs::read(need("plan-file")?)?)?;
            client
                .post(format!("{base}/v1/operations"))
                .header("If-Match", p["etag"].as_str().ok_or("invalid plan etag")?)
                .header("Idempotency-Key", need("idempotency-key")?)
                .json(&json!({"planID":p["planID"],"planDigest":p["planDigest"]}))
        }
        "operation" => {
            if args.len() != 2
                || !args[1]
                    .bytes()
                    .all(|c| c.is_ascii_alphanumeric() || c == b'-')
            {
                return Err("operation ID required".into());
            }
            client.get(format!("{base}/v1/operations/{}", args[1]))
        }
        _ => return Err("unsupported command".into()),
    };
    request = request.bearer_auth(token.trim());
    let response = request
        .send()
        .await
        .map_err(|_| "product endpoint unavailable")?;
    let status = response.status();
    let value: Value = response
        .json()
        .await
        .map_err(|_| "invalid product API response")?;
    if !status.is_success() {
        return Err(format!("product API returned {}: {}", status.as_u16(), value).into());
    }
    let mut out = serde_json::to_vec_pretty(&value)?;
    out.push(b'\n');
    if let Some(path) = flags.get("receipt") {
        use std::io::Write;
        use std::os::unix::fs::OpenOptionsExt;
        let mut f = fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .mode(0o600)
            .open(path)?;
        f.write_all(&out)?;
    }
    print!("{}", String::from_utf8_lossy(&out));
    Ok(())
}
