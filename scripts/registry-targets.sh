#!/usr/bin/env bash
# Resolve future publication targets from the repository running this workflow.
# Existing chart/runtime references and historical artifacts are not rewritten.
set -euo pipefail
repository=$(printf '%s' "${GITHUB_REPOSITORY:?GITHUB_REPOSITORY is required}" | tr '[:upper:]' '[:lower:]')
if [[ ! "$repository" =~ ^[a-z0-9][a-z0-9._-]*/[a-z0-9][a-z0-9._-]*$ ]]; then
  echo 'Invalid publication repository' >&2
  exit 1
fi
owner=${repository%%/*}
printf 'image=ghcr.io/%s\ncharts=ghcr.io/%s/charts\n' "$repository" "$owner"
