#!/usr/bin/env bash
# Package the hub chart for one release, the way the hub's deploy workflow prepares it: the chart plus
# infra/observability copied into files/ (alert and SLO rules, dashboards), versioned as the release.
#
#   scripts/package-hub-chart.sh <hub checkout at the release commit> <release, e.g. 2026.12.1> <out dir>
#
# Then push it to the bank's registry, for example:  helm push <out dir>/pbp-<release>.tgz oci://<registry>/sbp-charts
# (SBP-DS's release workflow, actions/release, does both for any cloud.)
set -euo pipefail
hub=${1:?hub checkout}; version=${2:?release}; out=${3:?out dir}
[[ "$version" =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || { echo "release must be like 2026.12.1" >&2; exit 2; }
commit=$(git -C "$hub" rev-parse HEAD)
work=$(mktemp -d); trap 'rm -rf "$work"' EXIT
cp -r "$hub/deploy/helm/pbp" "$work/pbp"
mkdir -p "$work/pbp/files" && cp -r "$hub/infra/observability" "$work/pbp/files/"
for f in prometheus/alerts.yml prometheus/slo-rules.yml; do
  [[ -s "$work/pbp/files/observability/$f" ]] || { echo "missing $f in the hub checkout" >&2; exit 1; }
done
mkdir -p "$out"
helm package "$work/pbp" --version "$version" --app-version "$commit" --destination "$out" >/dev/null
echo "$out/pbp-$version.tgz (hub $commit)"
