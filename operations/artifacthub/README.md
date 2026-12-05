# Reviewed Artifact Hub chart mirror

This maintenance path copies already-public Helm release manifests and their
layers by digest. It does not build charts, create software versions, deploy
runtime workloads, or merge pending customer runtime changes. The checked-in
plan is the reviewed union of the original release namespaces. Source manifest,
Helm config name/version and current tag must agree; existing destination tags
with different bytes reject the entire preflight. Matching tags are replayed
without copying. The destination is restricted to this product's namespace.

Run only the product-owned repository workflow so newly created packages belong
to the product repository, not a central maintenance repository. The publisher
metadata artifact carries that repository's source annotation and the existing
Artifact Hub repository ID. Destination authentication is never copied to the
anonymous source registry configuration or included in receipts.

1. Review `mirror-plan.json` and accept its file SHA-256. Merge this isolated
   maintenance change after CI; pending runtime/CLI PRs are independent.
2. Dispatch `Reviewed Artifact Hub chart mirror` with `mode=metadata-only` and
   the accepted `sha256:<hex>` value. This only creates/updates the special
   `artifacthub.io` publisher metadata tag, never a Helm version. Confirm the
   package is linked to this product repository and enable public access for
   these already-public contents.
3. Dispatch `mode=preview`, inspect its per-version receipt, then use `mode=apply`
   with the same accepted plan digest. Every copy uses the reviewed source
   manifest digest and must read back identically at the new tag.
4. Confirm all versions and publisher metadata are anonymously readable before
   updating Artifact Hub's existing repository URL. Keep its repository ID;
   do not delete and recreate the registration. Observe an actual tracker pass,
   indexed versions, publisher verification and error fields afterward.

The workflow concurrency group serializes this maintenance path. Pause other
publishers to the same version tags during the run: OCI registries do not offer
a portable conditional tag update. The script rechecks just before copying and
checks the digest afterward, but does not claim a transaction or atomic CAS.
Failure may leave an incomplete mirror; the receipt records completed readbacks,
and replay completes missing identical versions. It never deletes source bytes.

Only chart manifests and reachable layers are copied. Separate historical
cosign signature tags are not reinterpreted as signatures for a new registry
location. Existing original references remain available for original-release
signature verification; this workflow does not claim new release provenance.
The sole intentionally mutable tag is `artifacthub.io` publisher metadata.

The updater accepts no arbitrary registry, image, source tag, destination or
external plan from workflow inputs. Adding releases requires a new reviewed
plan, preserving immutable older digests. Public receipts contain only public
release references and digests; never upload registry authentication files.

See the official [Helm OCI registration and metadata specification](https://artifacthub.io/docs/topics/repositories/helm-charts/).
