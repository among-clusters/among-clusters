# Owner CLI

`amongctl` is the Rust owner CLI in `cli/rust`, using the customer's installed `kubectl`.
It reads an explicit kubeconfig, context and namespace. It does not require a
RE8CH account, service-backend, Hub admin token or managed-access grant.
Build with `cargo build --release --locked` in `cli/rust` and install the reviewed binary as `amongctl` on the owner's workstation or runner.
It inherits only that identity's Kubernetes permissions; no role is created.

```sh
amongctl --kubeconfig owner.yaml --context customer --namespace apps status
amongctl --kubeconfig owner.yaml --context customer --namespace apps \
  --receipt preview.json export web --ttl-seconds 120
amongctl --kubeconfig owner.yaml --context customer --namespace apps \
  --receipt change.json export web --ttl-seconds 120 --apply \
  --expected-cluster-uid '<preview clusterUID>' \
  --expected-service-uid '<preview serviceUID>'
```

Every edit defaults to an actual API-server dry-run. An apply requires both
preview identities and atomically fences the patch using the current Service UID
and resourceVersion. It reads back the changed metadata. A conflict fails rather
than forcing or silently retrying. `--enabled false` withdraws advertisement;
`--enabled true` restores it. The TTL range is the product protocol's 30–86400
seconds. Existing service class, policy and peer annotations remain untouched.
This command does not configure an otherwise incomplete export: use the reviewed
initial product configuration to establish those fields first.

`status --resource services|peers|links|exports` returns JSON with target cluster
UID. Peers, links and exports are Hub resources; select the owner's Hub context
and tenant namespace for those commands. They will fail clearly on an Agent-only
cluster without the Hub CRDs. Receipts are private mode 0600; raw status contains
operational topology and must not be committed publicly.

Metadata readback is delivery evidence, not proof of peering convergence. Verify
Hub acceptance, lease state and actual consumer requests separately. If another
reconciler owns these same Service annotations, coordinate a single writer or it
may restore its configured values. Use this CLI for explicitly owner-operated
metadata; it does not change Helm releases, routes, identities or trust roots.

Live acceptance on two independent customer clusters exercised preview, invalid
input, missing/wrong target identities, TTL adoption by the Hub, withdrawal with
local/reverse Service continuity, and restoration of both directions. Raw
receipts and failure/recovery observations are retained privately.

Resource names and namespaces are validated as Kubernetes DNS names before any
subprocess runs. Option-like names and path traversal are rejected; explicit
kubeconfig/context values use equals-form kubectl flags to preserve their value
boundaries. Numeric-leading Service labels are passed to server validation.

The primary runtime is the Rust single binary in `cli/rust`; see its build and
platform contract in [the native CLI guide](../cli/rust/README.md). Python scripts
remain reference/acceptance tools. `kubectl` is still required.

## Peer and policy daily controls

Select the existing Hub cluster context and owner namespace. These commands edit
one existing resource; they do not create peers, confirmations, identities, trust
roots or policies. Defaults perform real API-server dry-run.

```sh
amongctl --kubeconfig owner.yaml --context hub --namespace peering \
  peer suspend customer-peer
amongctl --kubeconfig owner.yaml --context hub --namespace peering \
  peer suspend customer-peer --apply \
  --expected-cluster-uid '<preview clusterUID>' \
  --expected-peer-uid '<preview peerUID>' \
  --expected-resource-version '<preview resourceVersion>'
# Repeat preview/apply with `peer resume customer-peer` to restore.
amongctl --kubeconfig owner.yaml --context hub --namespace peering \
  policy customer-policy --max-advertisements 2
# Apply requires --expected-cluster-uid, --expected-policy-uid, and exact RV.
```

The atomic patch includes accepted UID and resourceVersion and changes only
`suspended` or `maxAdvertisements`. Wrong identity, stale version and API conflict
fail without force or retry. Review a fresh preview when a controller has advanced
resourceVersion. Peer suspension removes authorization after projection; transport
links may stay connected. New stream rejection and restoration were verified
bidirectionally with local Services continuing. Existing long-lived streams were
not tested.

Quota zero denies new advertisement snapshots; it does not mean unlimited.
Existing advertisements remain usable until their normal lease expires. Live
acceptance verified failed snapshot renewal, eventual cross-cluster rejection,
local continuity and recovery after restoring quota, with identity Secret UIDs
and bundle digests unchanged. A metadata receipt alone does not prove recovery.
