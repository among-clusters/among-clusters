#[path = "../../delivery/kube_tls.rs"]
mod kube_tls;
#[path = "../../delivery/tls.rs"]
mod product_tls;
use axum::{
    extract::{Path, Request, State},
    http::{HeaderMap, StatusCode},
    middleware::{self, Next},
    response::{Html, IntoResponse, Response},
    routing::{get, post},
    Json, Router,
};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::{
    collections::{BTreeMap, HashMap},
    env,
    sync::{Arc, Mutex},
    time::{SystemTime, UNIX_EPOCH},
};
type Result<T> = std::result::Result<T, Failure>;
#[derive(Debug)]
struct Failure(StatusCode, &'static str);
impl IntoResponse for Failure {
    fn into_response(self) -> Response {
        (
            self.0,
            Json(json!({"error":{"code":self.0.as_u16(),"message":self.1}})),
        )
            .into_response()
    }
}
struct App {
    client: kube_tls::Client,
    kube: String,
    sa_file: String,
    auth_file: String,
    namespace: String,
    service_namespace: String,
    services: Vec<String>,
    peers: Vec<String>,
    policies: Vec<String>,
    plans: Mutex<HashMap<String, Value>>,
    plan_cache_bytes: usize,
    plan_ttl_seconds: u64,
    gate: tokio::sync::Mutex<()>,
}
fn fail(code: u16, msg: &'static str) -> Failure {
    Failure(StatusCode::from_u16(code).unwrap(), msg)
}
fn now() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_secs()
}
fn hash(v: &str) -> String {
    format!("{:x}", Sha256::digest(v.as_bytes()))
}
fn etag(v: &Value) -> String {
    format!(
        "\"{}\"",
        hash(&format!(
            "{}:{}",
            v["metadata"]["uid"].as_str().unwrap_or(""),
            v["metadata"]["resourceVersion"].as_str().unwrap_or("")
        ))
    )
}
fn valid_name(v: &str, sub: bool) -> bool {
    if v.is_empty() || v.len() > if sub { 253 } else { 63 } {
        return false;
    }
    if !sub && v.contains('.') {
        return false;
    }
    v.split('.').all(|p| {
        !p.is_empty()
            && p.len() <= 63
            && p.bytes()
                .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || c == b'-')
            && p.as_bytes()[0] != b'-'
            && p.as_bytes()[p.len() - 1] != b'-'
    })
}
fn field<'a>(v: &'a Value, key: &str) -> Result<&'a str> {
    v[key]
        .as_str()
        .filter(|s| !s.is_empty())
        .ok_or(fail(400, "missing or invalid field"))
}
fn keys(v: &Value, allowed: &[&str]) -> Result<()> {
    if !v.is_object()
        || v.as_object()
            .unwrap()
            .keys()
            .any(|k| !allowed.contains(&k.as_str()))
    {
        return Err(fail(400, "unknown fields are not allowed"));
    }
    Ok(())
}
impl App {
    async fn kube(
        &self,
        method: reqwest::Method,
        path: &str,
        body: Option<&Value>,
    ) -> Result<Value> {
        let token = std::fs::read_to_string(&self.sa_file)
            .map_err(|_| fail(503, "service identity unavailable"))?;
        let mut request = self
            .client
            .get()
            .map_err(|_| fail(503, "cluster trust unavailable"))?
            .request(method, self.kube.clone() + path)
            .bearer_auth(token.trim());
        if let Some(body) = body {
            request = request
                .header("Content-Type", "application/merge-patch+json")
                .json(body)
        }
        let response = request
            .send()
            .await
            .map_err(|_| fail(503, "Kubernetes adapter unavailable"))?;
        let status = response.status().as_u16();
        if !(200..300).contains(&status) {
            return Err(fail(
                if status == 409 { 409 } else { 503 },
                if status == 409 {
                    "target changed; create a fresh plan"
                } else {
                    "Kubernetes adapter rejected operation"
                },
            ));
        }
        response
            .json()
            .await
            .map_err(|_| fail(503, "invalid adapter response"))
    }

    fn collection(&self, kind: &str) -> Result<String> {
        let resource = match kind {
            "services" => {
                return Ok(format!(
                    "/api/v1/namespaces/{}/services",
                    self.service_namespace
                ))
            }
            "peers" => "peers",
            "policies" => "peerpolicies",
            "links" => "authenticatedlinks",
            "exports" => "serviceadvertisements",
            "imports" => "importedservices",
            "identities" => "clusteridentities",
            _ => return Err(fail(400, "unsupported resource kind")),
        };
        Ok(format!(
            "/apis/peering.re8ch.com/v1alpha1/namespaces/{}/{resource}",
            self.namespace
        ))
    }
    fn targets(&self) -> Vec<(&str, &str)> {
        self.services
            .iter()
            .map(|s| ("services", s.as_str()))
            .chain(self.peers.iter().map(|s| ("peers", s.as_str())))
            .chain(self.policies.iter().map(|s| ("policies", s.as_str())))
            .collect()
    }
    fn resolve(&self, intent: &Value) -> Result<String> {
        let action = field(intent, "action")?;
        let target = field(intent, "target")?;
        if !valid_name(target, true) {
            return Err(fail(400, "invalid domain target"));
        }
        let (kind, allowed) = match action {
            "export.set" => ("services", &self.services),
            "peer.suspend" | "peer.resume" => ("peers", &self.peers),
            "policy.quota.set" => ("policies", &self.policies),
            _ => return Err(fail(400, "unsupported action")),
        };
        if !allowed.iter().any(|v| v == target) {
            return Err(fail(404, "target is not configured for this owner API"));
        }
        Ok(format!("{}/{}", self.collection(kind)?, target))
    }
    async fn current(&self, path: &str) -> Result<Value> {
        self.kube(reqwest::Method::GET, path, None).await
    }
    async fn records(&self) -> Result<Vec<(String, Value, BTreeMap<String, Value>)>> {
        let mut result = vec![];
        for (kind, target) in self.targets() {
            let path = format!("{}/{}", self.collection(kind)?, target);
            let value = self.current(&path).await?;
            let records = ledger(&value)?;
            result.push((path, value, records))
        }
        Ok(result)
    }
}
fn desired_patch(intent: &Value, current: &Value) -> Result<Value> {
    keys(intent, &["action", "target", "parameters"])?;
    let params = &intent["parameters"];
    let mut patch = json!({"metadata":{"uid":current["metadata"]["uid"],"resourceVersion":current["metadata"]["resourceVersion"]}});
    match field(intent, "action")? {
        "export.set" => {
            keys(params, &["enabled", "ttlSeconds"])?;
            if params.as_object().unwrap().is_empty() {
                return Err(fail(400, "an export setting is required"));
            }
            if let Some(value) = params.get("enabled") {
                let enabled = value
                    .as_bool()
                    .ok_or(fail(400, "enabled must be boolean"))?;
                patch["metadata"]["labels"]["peering.re8ch.com/advertise"] =
                    if enabled { json!("true") } else { Value::Null }
            }
            if let Some(value) = params.get("ttlSeconds") {
                let ttl = value
                    .as_i64()
                    .filter(|v| (30..=86400).contains(v))
                    .ok_or(fail(400, "ttlSeconds must be between 30 and 86400"))?;
                patch["metadata"]["annotations"]["peering.re8ch.com/ttl-seconds"] =
                    json!(ttl.to_string())
            }
        }
        "peer.suspend" | "peer.resume" => {
            keys(params, &[])?;
            patch["spec"]["suspended"] = json!(intent["action"] == "peer.suspend")
        }
        "policy.quota.set" => {
            keys(params, &["maxAdvertisements"])?;
            let n = params["maxAdvertisements"]
                .as_i64()
                .filter(|v| (0..=10000).contains(v))
                .ok_or(fail(400, "maxAdvertisements must be between 0 and 10000"))?;
            patch["spec"]["maxAdvertisements"] = json!(n)
        }
        _ => return Err(fail(400, "unsupported action")),
    }
    Ok(patch)
}
fn projection(kind: &str, v: &Value) -> Value {
    let mut out = json!({"id":v["metadata"]["name"],"uid":v["metadata"]["uid"],"revision":v["metadata"]["resourceVersion"],"state":v["status"]["state"].as_str()});
    match kind {
        "services" => {
            out["exportEnabled"] =
                json!(v["metadata"]["labels"]["peering.re8ch.com/advertise"] == "true");
            out["ttlSeconds"] = json!(v["metadata"]["annotations"]
                ["peering.re8ch.com/ttl-seconds"]
                .as_str()
                .and_then(|v| v.parse::<u64>().ok()));
        }
        "peers" => out["suspended"] = v["spec"]["suspended"].clone(),
        "policies" => out["maxAdvertisements"] = v["spec"]["maxAdvertisements"].clone(),
        _ => (),
    }
    out
}
async fn status(State(app): State<Arc<App>>) -> Result<Json<Value>> {
    let mut targets = vec![];
    for (kind, name) in app.targets() {
        let v = app
            .current(&format!("{}/{}", app.collection(kind)?, name))
            .await?;
        targets.push(projection(kind, &v))
    }
    Ok(Json(
        json!({"apiVersion":"v1","product":"among","targets":targets,"capabilities":["export.set","peer.suspend","peer.resume","policy.quota.set"],"verification":{"state":"not_run","evidence":[]}}),
    ))
}
async fn resources(State(app): State<Arc<App>>, Path(kind): Path<String>) -> Result<Json<Value>> {
    let v = app
        .kube(reqwest::Method::GET, &app.collection(&kind)?, None)
        .await?;
    let items = v["items"]
        .as_array()
        .ok_or(fail(503, "invalid resource collection"))?
        .iter()
        .filter(|v| match kind.as_str() {
            "services" => app
                .services
                .iter()
                .any(|s| v["metadata"]["name"] == s.as_str()),
            "peers" => app
                .peers
                .iter()
                .any(|s| v["metadata"]["name"] == s.as_str()),
            "policies" => app
                .policies
                .iter()
                .any(|s| v["metadata"]["name"] == s.as_str()),
            _ => true,
        })
        .map(|v| projection(&kind, v))
        .collect::<Vec<_>>();
    Ok(Json(json!({"apiVersion":"v1","kind":kind,"items":items})))
}
async fn plan(
    State(app): State<Arc<App>>,
    body: std::result::Result<Json<Value>, axum::extract::rejection::JsonRejection>,
) -> Result<Json<Value>> {
    let Json(body) = body.map_err(|_| fail(400, "valid JSON body required"))?;
    let path = app.resolve(&body)?;
    let current = app.current(&path).await?;
    let patch = desired_patch(&body, &current)?;
    app.kube(
        reqwest::Method::PATCH,
        &format!("{path}?dryRun=All"),
        Some(&patch),
    )
    .await?;
    let target =
        json!({"uid":current["metadata"]["uid"],"revision":current["metadata"]["resourceVersion"]});
    let expires = now() + app.plan_ttl_seconds;
    let digest = hash(&json!({"intent":body,"target":target,"expiresAt":expires}).to_string());
    let id = format!(
        "plan-{}",
        &hash(&format!(
            "{digest}:{}",
            SystemTime::now()
                .duration_since(UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        ))[..24]
    );
    let value = json!({"planID":id,"planDigest":digest,"target":target,"etag":etag(&current),"delta":{"after":body["parameters"]},"desired":body,"expiresAt":expires});
    let mut plans = app
        .plans
        .lock()
        .map_err(|_| fail(503, "plan store unavailable"))?;
    plans.retain(|_, v| v["expiresAt"].as_u64().unwrap_or(0) > now());
    if plans.len() >= 128 || !within_plan_budget(&plans, &value, app.plan_cache_bytes) {
        return Err(fail(429, "pending plan capacity reached; wait for expiry"));
    }
    plans.insert(id, value.clone());
    Ok(Json(value))
}
async fn authenticate(State(app): State<Arc<App>>, request: Request, next: Next) -> Response {
    let expected = std::fs::read_to_string(&app.auth_file).unwrap_or_default();
    let actual = request
        .headers()
        .get("Authorization")
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.strip_prefix("Bearer "))
        .unwrap_or("");
    let expected = expected.trim().as_bytes();
    let mut mismatch = expected.len() ^ actual.len();
    for (i, c) in actual.bytes().enumerate() {
        mismatch |= (c ^ expected.get(i).copied().unwrap_or(0)) as usize;
    }
    if expected.len() < 32 || mismatch != 0 {
        return fail(401, "product authentication required").into_response();
    }
    next.run(request).await
}
fn within_plan_budget(plans: &HashMap<String, Value>, value: &Value, limit: usize) -> bool {
    plans
        .values()
        .map(|v| v.to_string().len())
        .sum::<usize>()
        .saturating_add(value.to_string().len())
        <= limit
}
fn require_same_target(record: &Value, current: &Value) -> Result<()> {
    if record["targetUID"] != current["metadata"]["uid"] {
        return Err(fail(412, "target identity replaced"));
    }
    Ok(())
}
fn ledger(current: &Value) -> Result<BTreeMap<String, Value>> {
    match current["metadata"]["annotations"]["api.pillars.network/operations"].as_str() {
        Some(s) => {
            serde_json::from_str(s).map_err(|_| fail(503, "invalid durable operation ledger"))
        }
        None => Ok(BTreeMap::new()),
    }
}
async fn execute(
    State(app): State<Arc<App>>,
    headers: HeaderMap,
    body: std::result::Result<Json<Value>, axum::extract::rejection::JsonRejection>,
) -> Result<Response> {
    let Json(body) = body.map_err(|_| fail(400, "valid JSON body required"))?;
    keys(&body, &["planID", "planDigest"])?;
    let id = field(&body, "planID")?;
    let digest = field(&body, "planDigest")?;
    let matched = headers
        .get("If-Match")
        .and_then(|v| v.to_str().ok())
        .ok_or(fail(428, "If-Match required"))?;
    let key = headers
        .get("Idempotency-Key")
        .and_then(|v| v.to_str().ok())
        .filter(|v| {
            v.len() >= 8
                && v.len() <= 128
                && v.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b == b'-' || b == b'_')
        })
        .ok_or(fail(400, "valid Idempotency-Key required"))?;
    let _guard = app.gate.lock().await;
    let key_hash = hash(key);
    for (_, current, records) in app.records().await? {
        if let Some(r) = records.get(&key_hash) {
            if r["acceptedAt"]
                .as_u64()
                .map(|t| t + 86400 <= now())
                .unwrap_or(false)
            {
                continue;
            }
            require_same_target(r, &current)?;
            if r["planID"] != id || r["planDigest"] != digest {
                return Err(fail(
                    409,
                    "idempotency key already accepted for another plan",
                ));
            }
            return Ok((StatusCode::OK, Json(r["operation"].clone())).into_response());
        }
    }
    let p = app
        .plans
        .lock()
        .map_err(|_| fail(503, "plan store unavailable"))?
        .get(id)
        .cloned()
        .ok_or(fail(404, "plan not found; create a fresh preview"))?;
    if p["planDigest"] != digest {
        return Err(fail(409, "plan digest mismatch"));
    }
    if p["expiresAt"].as_u64().unwrap_or(0) <= now() {
        return Err(fail(410, "plan expired"));
    }
    let path = app.resolve(&p["desired"])?;
    let current = app.current(&path).await?;
    if p["etag"] != matched || etag(&current) != matched {
        return Err(fail(412, "target revision changed; create a fresh preview"));
    }
    let mut records = ledger(&current)?;
    records.retain(|_, r| {
        r["acceptedAt"]
            .as_u64()
            .map(|t| t + 86400 > now())
            .unwrap_or(true)
    });
    if records.len() >= 128 {
        return Err(fail(507, "durable idempotency capacity reached"));
    }
    let opid = format!("op-{}", &hash(&format!("{key_hash}:{id}:{digest}"))[..24]);
    let operation = json!({"operationID":opid,"status":"reconciling","delivery":{"state":"persisted","resourceRevision":null},"desired":{"revision":hash(&p["desired"].to_string()),"state":p["desired"]},"observed":{"revision":null,"state":null},"verification":{"state":"not_run","evidence":[]}});
    records.insert(key_hash,json!({"planID":id,"planDigest":digest,"targetUID":current["metadata"]["uid"],"acceptedAt":now(),"operation":operation}));
    let serialized =
        serde_json::to_string(&records).map_err(|_| fail(503, "ledger serialization failed"))?;
    if serialized.len() > 65536 {
        return Err(fail(507, "durable ledger byte capacity reached"));
    }
    let mut patch = desired_patch(&p["desired"], &current)?;
    patch["metadata"]["annotations"]["api.pillars.network/operations"] = json!(serialized);
    app.kube(reqwest::Method::PATCH, &path, Some(&patch))
        .await?;
    Ok((
        StatusCode::CREATED,
        [("Location", format!("/v1/operations/{opid}"))],
        Json(operation),
    )
        .into_response())
}
async fn operation(State(app): State<Arc<App>>, Path(id): Path<String>) -> Result<Json<Value>> {
    for (_, current, records) in app.records().await? {
        for r in records.values() {
            if r["operation"]["operationID"] == id {
                require_same_target(r, &current)?;
                return Ok(Json(r["operation"].clone()));
            }
        }
    }
    Err(fail(404, "operation not found"))
}
async fn openapi() -> impl IntoResponse {
    (
        [("Content-Type", "application/json")],
        include_str!("../../api/openapi.json"),
    )
}
async fn docs() -> Html<&'static str> {
    Html(include_str!("../../api/docs/index.html"))
}
async fn scalar() -> impl IntoResponse {
    (
        [("Content-Type", "application/javascript")],
        include_str!("../../api/docs/scalar-1.87.0.js"),
    )
}
#[tokio::main]
async fn main() -> std::result::Result<(), Box<dyn std::error::Error>> {
    let need = |k: &str| env::var(k).map_err(|_| format!("{k} is required"));
    let client =
        kube_tls::Client::new(need("PRODUCT_KUBE_CA_FILE")?).map_err(std::io::Error::other)?;
    let kube = need("PRODUCT_KUBE_URL")?;
    let u = reqwest::Url::parse(&kube)?;
    if u.scheme() != "https"
        || !u.username().is_empty()
        || u.password().is_some()
        || u.query().is_some()
        || u.fragment().is_some()
    {
        return Err("adapter requires trusted Kubernetes HTTPS endpoint".into());
    }
    let namespace = need("PRODUCT_NAMESPACE")?;
    let service_namespace = need("PRODUCT_SERVICE_NAMESPACE")?;
    if !valid_name(&namespace, false) || !valid_name(&service_namespace, false) {
        return Err("invalid fixed namespace".into());
    }
    let targets = |key: &str| -> std::result::Result<Vec<String>, Box<dyn std::error::Error>> {
        let raw = env::var(key).unwrap_or_default();
        let values = raw
            .split(',')
            .filter(|v| !v.is_empty())
            .map(String::from)
            .collect::<Vec<_>>();
        if values.len() > 8 || values.iter().any(|v| !valid_name(v, true)) {
            return Err("invalid configured owner targets; maximum eight per type".into());
        }
        Ok(values)
    };
    let services = targets("PRODUCT_ALLOWED_SERVICES")?;
    let peers = targets("PRODUCT_ALLOWED_PEERS")?;
    let policies = targets("PRODUCT_ALLOWED_POLICIES")?;
    if services.is_empty()
        && peers.is_empty()
        && policies.is_empty()
        && env::var("PRODUCT_ALLOW_EMPTY_TARGETS").as_deref() != Ok("true")
    {
        return Err("at least one owner target is required".into());
    }
    let app = Arc::new(App {
        client,
        kube: kube.trim_end_matches('/').into(),
        sa_file: need("PRODUCT_SA_TOKEN_FILE")?,
        auth_file: need("PRODUCT_API_TOKEN_FILE")?,
        namespace,
        service_namespace,
        services,
        peers,
        policies,
        plans: Mutex::new(HashMap::new()),
        plan_cache_bytes: env::var("PRODUCT_PLAN_CACHE_BYTES")
            .unwrap_or("8388608".into())
            .parse::<usize>()?
            .clamp(1024, 33554432),
        plan_ttl_seconds: env::var("PRODUCT_PLAN_TTL_SECONDS")
            .unwrap_or("120".into())
            .parse::<u64>()?
            .clamp(1, 300),
        gate: tokio::sync::Mutex::new(()),
    });
    let protected = Router::new()
        .route("/v1/status", get(status))
        .route("/v1/resources/{kind}", get(resources))
        .route("/v1/plans", post(plan))
        .route("/v1/operations", post(execute))
        .route("/v1/operations/{id}", get(operation))
        .route_layer(middleware::from_fn_with_state(app.clone(), authenticate));
    let router = Router::new()
        .merge(protected)
        .route("/openapi.json", get(openapi))
        .route("/docs", get(docs))
        .route("/docs/assets/scalar-1.87.0.js", get(scalar))
        .with_state(app);
    let listen = env::var("PRODUCT_LISTEN").unwrap_or("127.0.0.1:17882".into());
    product_tls::serve(
        &listen,
        env::var("PRODUCT_TLS_CERT_FILE").ok(),
        env::var("PRODUCT_TLS_KEY_FILE").ok(),
        router,
    )
    .await
    .map_err(std::io::Error::other)?;
    Ok(())
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn copied_ledger_target_guard() {
        let record = json!({"targetUID":"old"});
        let current = json!({"metadata":{"uid":"new"}});
        assert!(require_same_target(&record, &current).is_err());
    }
    #[test]
    fn narrow_intent_patches() {
        let c = json!({"metadata":{"uid":"u","resourceVersion":"3"}});
        let p = desired_patch(
            &json!({"action":"policy.quota.set","target":"p","parameters":{"maxAdvertisements":0}}),
            &c,
        )
        .unwrap();
        assert_eq!(p["spec"], json!({"maxAdvertisements":0}));
        assert!(desired_patch(&json!({"action":"policy.quota.set","target":"p","parameters":{"maxAdvertisements":-1}}),&c).is_err());
        assert!(desired_patch(
            &json!({"action":"peer.suspend","target":"p","parameters":{"namespace":"other"}}),
            &c
        )
        .is_err());
    }
    #[test]
    fn bounded_cache() {
        assert!(!within_plan_budget(
            &HashMap::new(),
            &json!({"x":"a".repeat(2048)}),
            1024
        ));
    }
}
