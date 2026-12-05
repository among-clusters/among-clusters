# Component-owned artifact and check status

This component owns its API, offline Scalar assets, OpenAPI, native CLI, charts
and candidate releases. See the pinned release in config.json; network-gitops
consumes those immutable artifacts and never rebuilds or mirrors them.

Run: python delivery/status/check.py --output REPORT_DIR --evidence-url RUN_URL
using delivery/status/requirements.lock. The component-health workflow emits scoped JSON and a short text report as
CI artifacts. Each record carries scope, exact source, evidence, check time and
24-hour expiry. It creates no releases and never changes a product tag.

- artifact checks anonymous published manifest + selected CLI/chart/OpenAPI SHA.
  It does not assert image pulls, signature verification or live API acceptance.
- openapiDocument validates released OpenAPI and exact semantic checkout match.
- apiContract executes the native Rust behavior unit suite at this checkout; it
  does not stand for deployed HTTP, Kubernetes or complete action coverage.
- chartOCI is not measured by the HTTP artifact check and remains unknown;
  successful release chart-tgz download is a different check.
- liveAPI uses TLS1.3 authenticated GET /v1/status only. Configure repository
  secrets COMPONENT_LIVE_API_URL, COMPONENT_LIVE_API_TOKEN and optional public
  COMPONENT_LIVE_API_CA. These are absent from pull-request jobs.
- schemathesis executes generated GET-only response/schema checks on that
  configured API, counts JUnit test cases and never claims write lifecycle or
  complete business coverage. Without live configuration it is skipped.
- artifactHub probes only an explicitly verified Artifact Hub API mapping in
  config.json. Missing mapping is unknown; failure never gates product artifacts.

Private endpoints, response bodies, tokens and raw generated reports are not
published. Missing tools, unavailable probes and zero-case runs cannot become
green contract badges. Scalar runs at the deployed native API /docs; no hosted
playground URL is invented. Existing product release tags are never rewritten.
