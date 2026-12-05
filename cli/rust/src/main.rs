mod common;
use common::*;
use serde_json::{json, Value};
fn resource(k: &str) -> Option<&'static str> {
    match k {
        "services" => Some("services"),
        "peers" => Some("peers.peering.re8ch.com"),
        "policies" => Some("peerpolicies.peering.re8ch.com"),
        "links" => Some("authenticatedlinks.peering.re8ch.com"),
        "exports" => Some("serviceadvertisements.peering.re8ch.com"),
        "imports" => Some("importedservices.peering.re8ch.com"),
        "identities" => Some("clusteridentities.peering.re8ch.com"),
        _ => None,
    }
}
fn run(o: &Opt) -> Result<Value> {
    let command = o.args.first().ok_or("command required")?.as_str();
    let name: &str;
    let mut change = json!({});
    let mut kind = "";
    match command {
        "status" => {
            if o.args.len() != 1 || o.apply {
                return Err("unexpected status arguments".into());
            }
            let key = if o.get("resource").is_empty() {
                "services"
            } else {
                o.get("resource")
            };
            let r = resource(key).ok_or("unsupported resource")?;
            let cluster = o.cluster()?;
            let v = o.get_object(r, "", true)?;
            return Ok(
                json!({"version":1,"context":o.get("context"),"namespace":o.get("namespace"),"clusterUID":cluster,"resource":key,"items":v["items"]}),
            );
        }
        "export" => {
            if o.args.len() != 2 || !dns(&o.args[1], false) {
                return Err("invalid Service name".into());
            }
            name = &o.args[1];
            if o.get("enabled").is_empty() && o.get("ttl-seconds").is_empty() {
                return Err("at least one export change is required".into());
            }
            let mut labels = json!({});
            let mut annotations = json!({});
            if !o.get("enabled").is_empty() {
                match o.get("enabled") {
                    "true" => labels["peering.re8ch.com/advertise"] = json!("true"),
                    "false" => labels["peering.re8ch.com/advertise"] = Value::Null,
                    _ => return Err("enabled must be true or false".into()),
                }
            }
            if !o.get("ttl-seconds").is_empty() {
                annotations["peering.re8ch.com/ttl-seconds"] =
                    json!(number(o, "ttl-seconds", 30, 86400)?.to_string())
            }
            change = json!({"metadata":{"labels":labels,"annotations":annotations}});
            o.require(&["expected-cluster-uid", "expected-service-uid"])?
        }
        "peer" => {
            if o.args.len() != 3 || !["suspend", "resume"].contains(&o.args[1].as_str()) {
                return Err("peer requires suspend/resume NAME".into());
            }
            name = &o.args[2];
            kind = "peer";
            change = json!({"spec":{"suspended":o.args[1]=="suspend"}});
            o.require(&[
                "expected-cluster-uid",
                "expected-peer-uid",
                "expected-resource-version",
            ])?
        }
        "policy" => {
            if o.args.len() != 2 {
                return Err("policy requires NAME --max-advertisements N".into());
            }
            name = &o.args[1];
            kind = "policy";
            change = json!({"spec":{"maxAdvertisements":number(o,"max-advertisements",0,10000)?}});
            o.require(&[
                "expected-cluster-uid",
                "expected-policy-uid",
                "expected-resource-version",
            ])?
        }
        _ => return Err("unsupported command".into()),
    }
    if !dns(name, true) {
        return Err("invalid resource name".into());
    }
    let cluster = o.cluster()?;
    o.fence("expected-cluster-uid", &cluster)?;
    let r = match command {
        "peer" => resource("peers").unwrap(),
        "policy" => resource("policies").unwrap(),
        _ => "service",
    };
    let current = o.get_object(r, name, true)?;
    let uid = text(&current["metadata"]["uid"])?;
    let rv = text(&current["metadata"]["resourceVersion"])?;
    o.fence(
        &format!(
            "expected-{}-uid",
            if command == "export" { "service" } else { kind }
        ),
        uid,
    )?;
    if command != "export" {
        o.fence("expected-resource-version", rv)?
    }
    change["metadata"]["uid"] = json!(uid);
    change["metadata"]["resourceVersion"] = json!(rv);
    let changed = o.patch(r, name, true, &change)?;
    if changed["metadata"]["uid"] != uid {
        return Err("resource UID changed".into());
    }
    let section = if command == "export" {
        "metadata"
    } else {
        "spec"
    };
    if let Some(fields) = change[section].as_object() {
        for (k, v) in fields {
            if command == "export" && (k == "uid" || k == "resourceVersion") {
                continue;
            }
            if command == "export" {
                for (key, value) in v.as_object().ok_or("invalid metadata edit")? {
                    if changed[section][k][key] != *value {
                        return Err("export metadata readback mismatch".into());
                    }
                }
            } else if changed[section][k] != *v {
                return Err("owner spec readback mismatch".into());
            }
        }
    }
    let mut out = json!({"version":1,"context":o.get("context"),"namespace":o.get("namespace"),"clusterUID":cluster,"delivery":if o.apply{"applied"}else{"server-dry-run"},"requestedPatch":change,"functionalVerification":"unverified"});
    if command == "export" {
        out["service"] = json!(name);
        out["serviceUID"] = json!(uid);
        out["previousResourceVersion"] = json!(rv);
        out["observedMetadata"] = changed["metadata"].clone()
    } else {
        out["resource"] = json!(r);
        out["name"] = json!(name);
        out["resourceUID"] = json!(uid);
        out["resourceVersion"] = json!(rv);
        out[format!("{kind}UID")] = json!(uid);
        out["previousSpec"] = current["spec"].clone();
        out["observedSpec"] = changed["spec"].clone()
    }
    Ok(out)
}
fn main() {
    finish("amongctl","{status [--resource services|peers|policies|links|exports|imports|identities]|export SERVICE [--enabled true|false] [--ttl-seconds N]|peer suspend|resume NAME|policy NAME --max-advertisements N}\nMutation defaults to API-server dry-run. --apply requires expected cluster/resource UIDs; peer/policy additionally require --expected-resource-version. No conflict retries. Quota zero denies new advertisements; existing leases expire normally.",&["kubeconfig","context","namespace","receipt","resource","enabled","ttl-seconds","max-advertisements","expected-cluster-uid","expected-service-uid","expected-peer-uid","expected-policy-uid","expected-resource-version"],run)
}
