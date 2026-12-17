#!/usr/bin/env bash
# One-time bootstrap of a bank's cluster on OCI (OKE): Argo CD, the External Secrets operator, the OCI Vault
# store and Argo CD's repository credentials (from the vault), then the bank's root Application. From then on
# Argo CD keeps everything in step with the bank's environments repository; nothing pushes to the cluster again.
#
#   bootstrap/bootstrap.sh --env-repo <checkout of sbp-env-<bank>> --context <kube context> [--yes]
#
# Before: the cluster from the hub's infra/terraform/oci, an OCI workload-identity policy letting the service
# account external-secrets/external-secrets read the vault's secrets, and in the vault: sbp-git-read-token
# (read-only access to the bank's repositories) and, for an OCI chart registry, sbp-registry-username and
# sbp-registry-token. Step 6's Terraform runner will run this after an approval; until then a named engineer runs it.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); root=$(dirname "$here")
repo=""; ctx=""; yes=""
while [[ $# -gt 0 ]]; do case $1 in
  --env-repo) repo=$2; shift 2;; --context) ctx=$2; shift 2;; --yes) yes=1; shift;;
  *) echo "unknown argument $1" >&2; exit 2;; esac; done
[[ -n "$repo" && -n "$ctx" ]] || { sed -n '2,12p' "$0"; exit 2; }
# shellcheck source=/dev/null
source "$here/versions.env"
python3 "$root/generator/generate.py" "$repo" --check
[[ -f "$repo/argocd/bootstrap/oci.yaml" ]] || { echo "no OCI environment in $repo" >&2; exit 2; }
k() { kubectl --context "$ctx" "$@"; }
h() { helm --kube-context "$ctx" "$@"; }
echo "Bootstrapping $(grep -m1 '^bank:' "$repo/bank-profile.yaml") into context '$ctx':"
echo "  Argo CD chart $ARGOCD_CHART_VERSION, External Secrets chart $EXTERNAL_SECRETS_CHART_VERSION"
if [[ -z "$yes" ]]; then read -r -p "Type the context name to continue: " answer; [[ "$answer" == "$ctx" ]] || exit 1; fi
h repo add argo https://argoproj.github.io/argo-helm >/dev/null
h repo add external-secrets https://charts.external-secrets.io >/dev/null
h repo update argo external-secrets >/dev/null
h upgrade --install external-secrets external-secrets/external-secrets --version "$EXTERNAL_SECRETS_CHART_VERSION" \
  --namespace external-secrets --create-namespace --set installCRDs=true --wait
h upgrade --install argocd argo/argo-cd --version "$ARGOCD_CHART_VERSION" \
  --namespace argocd --create-namespace -f "$here/argocd-values.yaml" --wait
k apply -f "$repo/argocd/bootstrap/oci.yaml"
k apply -f "$repo/argocd/generated/"
echo "Done. Argo CD now follows $(grep -m1 'url:' "$repo/sbp-ds.yaml" | awk '{print $2}')."
echo "Check: kubectl --context $ctx -n argocd get applications"
