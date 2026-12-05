# Native product API candidate

This independently started Rust API and HTTP client do not spawn kubectl or read
kubeconfig. The server directly accesses Kubernetes HTTPS using a rotating scoped
ServiceAccount token file and a trusted CA. The caller uses only the product URL,
product bearer-token file and optional `--ca-file` for a customer CA. Neither side
disables TLS verification or follows redirects. The default bind is loopback; an
external deployment must provide HTTPS termination.

Build with `cargo test --locked && cargo build --locked` in this directory.
The candidate uses Linux amd64 Ubuntu 26.04 native validation; other targets are
not covered by that evidence. Existing stable CLI binaries are unchanged.

Server configuration (file paths contain credentials; values never go in plans):

- PRODUCT_KUBE_URL (HTTPS), PRODUCT_KUBE_CA_FILE, PRODUCT_SA_TOKEN_FILE
- PRODUCT_API_TOKEN_FILE (independent product identity, at least 32 bytes)
- PRODUCT_NAMESPACE and the product-specific owner target configuration
- PRODUCT_LISTEN (loopback default), PRODUCT_PLAN_TTL_SECONDS (default 120)
- PRODUCT_PLAN_CACHE_BYTES (default 8 MiB; capped to 1 KiB–32 MiB)

In a real Deployment use projected ServiceAccount credentials and a separately
mounted product-auth Secret. The host validation harness uses a temporary scoped
TokenRequest identity; it is not a production token-rotation installation. No
container image/release or complete one-command deployment is published here.

The complete operation contract is `../api/openapi.yaml`; its JSON rendering and
offline Scalar assets are embedded in the service. `../api/coverage.json` separates
declared operations, implemented routes, actual business acceptance and unverified
generative/record-replay coverage. Read `../docs/product-api-v1.md` for durable
idempotency, expiry, resource-identity fences and honest convergence states.

The isolated HTTPS adapter fixture in tests is protocol-only. Set
NETWORK_QA_ISOLATED=1, generate a private synthetic CA and supply its cert/key to
kubernetes_fixture.py. It never connects to a real cluster. Synthetic success is
not Kubernetes integration or consumer/data-plane evidence. Do not run mutating
contract fuzzing against an existing customer resource.

## Product configuration and client

Set PRODUCT_NAMESPACE to the owner Hub namespace, PRODUCT_SERVICE_NAMESPACE to
the owner Service namespace, and PRODUCT_ALLOWED_SERVICES/PRODUCT_ALLOWED_PEERS/
PRODUCT_ALLOWED_POLICIES to explicit comma-separated domain IDs (maximum eight
per type). Kubernetes permissions must match these scopes. The HTTP caller cannot
change these namespaces or allowlists.

```sh
among-http --endpoint https://among.example.invalid --token-file /private/product-token --ca-file /private/customer-ca.pem status
among-http --endpoint https://among.example.invalid --token-file /private/product-token plan --request-file /private/intent.json --receipt /private/plan.json
among-http --endpoint https://among.example.invalid --token-file /private/product-token execute --plan-file /private/plan.json --idempotency-key owner-change-unique-key
```

An intent is e.g. {"action":"policy.quota.set","target":"policy-demo",
"parameters":{"maxAdvertisements":2}}. The same protocol covers export.set,
peer.suspend and peer.resume; their HTTP business acceptance is listed separately
in coverage.json rather than inferred from the previous kubectl-based CLI tests.

## Caller authorization boundary

This is a single-tenant operator-token MVP. One bearer token authorizes the
configured product API operations; reader/operator separation, OIDC and
per-caller roles are not implemented. The server ServiceAccount restrictions are
a separate Kubernetes adapter boundary, not product-caller role authorization.
Deploy separate fixed owner scopes rather than claiming this process supplies
multi-tenant access control.
