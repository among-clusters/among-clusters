# Per-chart exact HTTP Helm channels

The product's standard HTTP distribution contains one repository per chart:

- `https://pillars-infra.github.io/among-clusters/among-clusters`
- `https://pillars-infra.github.io/among-clusters/among-clusters-agent`
- `https://pillars-infra.github.io/among-clusters/among-clusters-hub`
- `https://pillars-infra.github.io/among-clusters/among-clusters-headlamp`

Each subdirectory has its own complete `index.yaml`, original release archives,
and the existing chart-specific Artifact Hub repository ID. Distinct URLs allow
Artifact Hub to retain its existing separate registrations. The reviewed union
covers both original public namespaces without rebuilding a chart or inventing
a version. Original OCI references remain available and are never deleted.

Enable this repository's GitHub Pages workflow builds. Dispatch
`helm-pages.yaml` with `mode=reviewed-history` and the accepted digest of
`mirror-plan.json`. Verify public HTTPS index, metadata and exact archive hashes
before updating an Artifact Hub registration; keep its ID rather than deleting
and recreating it. No new public GHCR package permission is needed for this
standard public-Git/Pages channel, which contains only already-public bytes.

Future releases synchronize **after** publishing immutable OCI artifacts. The
reusable workflow accepts `mode=append-release`, the selected `chart`, `version`
and `expected_manifest_digest`, plus the accepted historical plan digest. It
fetches the exact published new-owner OCI archive, verifies the complete previous
HTTP history across every chart, and preserves old archive bytes and index
entries. Same-version changes reject. Identical replay keeps index bytes stable.
A release publisher can call it as a downstream reusable workflow job; until that
publisher integration is separately reviewed, maintainers use:

```sh
gh workflow run helm-pages.yaml --repo pillars-infra/among-clusters --ref main \
  -f mode=append-release -f chart=<released-chart> -f version=<released-version> \
  -f expected_manifest_digest=sha256:<published-manifest> \
  -f expected_plan_digest=sha256:<accepted-history-plan>
```

No parallel tag workflow repackages archives, and the updater never claims new
runtime or original-release signature provenance. Deployment uses official
GitHub Pages artifact/deployment actions, not an assumption that a token-authored
branch commit automatically rebuilds Pages. Inspect actual Artifact Hub tracking
and publisher verification after each registration change.
