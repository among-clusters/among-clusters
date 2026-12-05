# Customer-owned peering acceptance

The Hub and each owner Agent use their own Kubernetes identity and artifact
storage. No service-backend deployment or managed Kubernetes access grant is
required for Service peering. Keep `managedAccess.enabled=false` unless a
separately reviewed managed-access workflow is intended.

Set `publication.enabled=false` on the Hub when an operator-owned HTTPS ingress
exposes `among-clusters-hub:80`. This omits the built-in Certificate, HTTPRoute
and DNS-only Ingress without disabling the Hub. Supply an explicit hostname,
existing admin-token Secret, pinned image digest and an ingress with a trusted
certificate. The default publication path remains unchanged.

Create tenant-scoped, short-lived invitations using the authenticated Hub API.
Pass each invitation through an owner-created Secret; never put the invitation
or admin token in Helm values, plans, logs or Git. Each Agent creates its own
identity Secret. The single-instance Agent uses Recreate updates to avoid
overlapping signing-sequence writers; control renewal can pause during an
upgrade. Exchange only public `bundle.pem` material through an
authenticated owner channel and verify its digest against the registered
ClusterIdentity. Install the remote public bundle as an existing Secret.

Declare a Peer and a narrowly scoped PeerPolicy. Both Agents must send signed
bundle confirmations before the Peer becomes Ready. Configure exact
`gateway.peerIdentities`, public QUIC endpoints and optional persistent sessions.
Do not manually write healthy status fields. The Gateway has no Kubernetes
service-account token and must authenticate the exact remote SPIFFE identity.

For non-broker consumers, set `gateway.importsAllowedFrom` to reviewed native
NetworkPolicy peers. Its default remains the credential-broker namespace.
`gateway.exportEgress` accepts additional native egress rules for reviewed local
Service backends; an HTTP export on port 8080 requires an explicit matching
rule. Do not disable NetworkPolicy to make a test pass. Ports opened for test
imports must remain limited to their intended consumers.

A public `hostPort` requires working CNI support. With Cilium and
`kubeProxyReplacement=false`, install the distribution's pinned portmap plugin
in the CNI binary search path and use `cni.chainingMode=portmap`. Recreate the
Gateway Pods after changing the CNI chain. Confirm actual QUIC traffic; a
Running Pod or a declared hostPort does not establish public reachability.

Acceptance must include independent cluster UIDs and trust roots, actual HTTP
consumers in both directions, incorrect identity and non-exported Service
rejection, local Service continuity during a real transport interruption, and
recovery. Also stop the Hub long enough to distinguish existing-stream draining
from new-stream export lease expiry: the Hub is outside the packet path, but
dynamic export authorization still requires timely Hub-accepted renewals.
Record failures, intervals and resource pressure privately. Single-node clusters
do not establish multi-node or control-plane HA.

## Existing Agent strategy migration

Helm 4 server-side apply retains an older Deployment's default rollingUpdate
fields when changing to Recreate. Before the first upgrade from that layout,
run `operations/migrate-agent-strategy.py` with the customer's explicit
kubeconfig/context, namespace, Helm release name and private receipt path.
Its default is a Kubernetes server dry-run. Review the returned Deployment UID,
then pass `--apply --expected-uid <prepared UID>`. The migration verifies Helm
ownership and fences the atomic merge patch by UID and resourceVersion; it
changes only the strategy and never replaces the identity Secret. Run the
pinned chart upgrade afterward. The script is idempotent for Recreate.

Helm's API-connected dry-run is not a Kubernetes admission dry-run for every
object. The independent API-server CI exercises both CRD admission and this
existing-Deployment migration; live acceptance still remains required.

## Optional namespaced Service inventory

`serviceDiscovery.namespace` on the Agent chart sets `SERVICE_NAMESPACE`. An
empty value preserves the existing cluster-wide Service observer and heartbeat
inventory. A selected namespace limits both discovery and heartbeat counts to
that namespace and renders a Role/RoleBinding there instead of the global
Service observer ClusterRole/ClusterRoleBinding. The Agent ServiceAccount stays
in its own runtime namespace; the selected application namespace must already
exist. Identity and route-state access stays in the Agent runtime namespace.

This option does not make the Hub's global reconciler a multi-tenant namespace
sandbox. Candidate1 still uses the old global inventory behavior. The optional
scoped implementation is introduced separately so deployed candidate1 tags are
not rewritten. A403 inventory failure previously prevented identity heartbeats;
it is not evidence of a working namespaced Agent without this option.

Real fault qualification for the scoped option uses
`delivery/qa/fault_lifecycle.py` in an isolated namespace, with no global Role or
CRD writes. It verifies wrong CA and wrong SAN rejection, corrected trust,
retained signing identity across Agent restarts, frozen accepted heartbeat
generation while the Hub is down, and increasing generation after cold Hub
restart. The fixture's Hub RBAC intentionally disables global reconciliation;
this does not certify general Hub namespace isolation or cross-cluster QUIC.

A live process and persisted `ClusterIdentity.status.state=Ready` are not current
connectivity observations. During the outage the recorded `lastSeenAt` and
accepted generation stop advancing even while that stored state remains Ready.
Consumers must inspect freshness; this change does not add a derived liveness
or data-plane-ready claim.
