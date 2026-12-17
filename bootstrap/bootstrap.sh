#!/usr/bin/env bash
# One-time bootstrap of one cluster of a bank, on OCI (OKE), AWS (EKS), Azure (AKS) or Google Cloud (GKE): the External Secrets
# operator, Argo CD, the cloud vault store and Argo CD's Git and chart registry credentials, then the cluster's
# root Application. From then on Argo CD keeps the cluster in step with the bank's environments repository,
# including the cluster add-ons (Load Balancer Controller on AWS, Temporal, the observability stack); nothing
# pushes to the cluster again.
#
#   bootstrap/bootstrap.sh --env-repo <checkout of sbp-env-<bank>> --cluster <name> --context <kube context> [--yes]
#
# The cluster is an environment's `cluster` in env.yaml (by default the environment's name). Prerequisites per
# cloud are printed before anything changes; docs/clouds.md has them in full. Step 6's Terraform runner will run
# this after an approval; until then a named engineer runs it.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd); root=$(dirname "$here")
repo=""; cluster=""; ctx=""; yes=""
while [[ $# -gt 0 ]]; do case $1 in
  --env-repo) repo=$2; shift 2;; --cluster) cluster=$2; shift 2;; --context) ctx=$2; shift 2;; --yes) yes=1; shift;;
  *) echo "unknown argument $1" >&2; exit 2;; esac; done
[[ -n "$repo" && -n "$cluster" && -n "$ctx" ]] || { sed -n '2,11p' "$0"; exit 2; }
[[ "$cluster" =~ ^[a-z0-9][a-z0-9-]{0,30}$ ]] || { echo "bad cluster name" >&2; exit 2; }
# shellcheck source=/dev/null
source "$here/versions.env"
python3 "$root/generator/generate.py" "$repo" --check
dir="$repo/argocd/clusters/$cluster"
[[ -d "$dir/apps" ]] || { echo "no cluster '$cluster' in $repo/argocd/clusters" >&2; exit 2; }
[[ -f "$dir/bootstrap.yaml" ]] || { echo "no bootstrap.yaml for cluster '$cluster': run the generator" >&2; exit 2; }
cloud=$(python3 -c "import sys,yaml; print(next(d for d in yaml.safe_load_all(open(sys.argv[1])) if d)['metadata']['name'])" "$dir/bootstrap.yaml")
k() { kubectl --context "$ctx" "$@"; }
h() { helm --kube-context "$ctx" "$@"; }

echo "Bootstrapping $(grep -m1 '^bank:' "$repo/bank-profile.yaml"), cluster '$cluster', into context '$ctx'."
echo "  Argo CD chart $ARGOCD_CHART_VERSION, External Secrets chart $EXTERNAL_SECRETS_CHART_VERSION, vault store $cloud"
echo "Before this, the cluster needs (hub Terraform and runbooks):"
case $cloud in
  oci-vault) echo "  - the worker nodes' dynamic group may read the vault (infra/terraform/oci)"
             echo "  - in the vault: pbp-$cluster-sbp-git-read-token, and pbp-$cluster-sbp-registry-username/-token" ;;
  aws-secrets-manager) echo "  - the Pod Identity association external-secrets/external-secrets, with ECR token rights (infra/terraform/aws)"
             echo "  - in Secrets Manager: pbp-$cluster-sbp-git-read-token"
             echo "  - the Load Balancer Controller's role and Pod Identity (infra/terraform/aws, hub PR #48 or later)" ;;
  azure-key-vault) echo "  - the federated identity for external-secrets/external-secrets, with AcrPull (infra/terraform/azure)"
             echo "  - AKS workload identity enabled; in Key Vault: pbp-$cluster-sbp-git-read-token" ;;
  gcp-secret-manager) echo "  - GKE Workload Identity, and the external-secrets service account bound to its Google account (infra/terraform/gcp)"
             echo "  - a value in Secret Manager for pbp-$cluster-sbp-git-read-token (Terraform creates the secret, not its value)" ;;
esac
echo "  - the packaged hub chart pushed to the chart registry (scripts/package-hub-chart.sh)"
if [[ -z "$yes" ]]; then read -r -p "Type the context name to continue: " answer; [[ "$answer" == "$ctx" ]] || exit 1; fi

h repo add argo https://argoproj.github.io/argo-helm >/dev/null
h repo add external-secrets https://charts.external-secrets.io >/dev/null
h repo update argo external-secrets >/dev/null
h upgrade --install external-secrets external-secrets/external-secrets --version "$EXTERNAL_SECRETS_CHART_VERSION" \
  --namespace external-secrets --create-namespace --set installCRDs=true \
  -f "$dir/external-secrets-values.yaml" --wait
h upgrade --install argocd argo/argo-cd --version "$ARGOCD_CHART_VERSION" \
  --namespace argocd --create-namespace -f "$here/argocd-values.yaml" --wait
k apply -f "$dir/bootstrap.yaml"
k apply -f "$dir/apps/"
echo "Done. Argo CD in '$ctx' now follows $dir/apps in Git."
echo "Check: kubectl --context $ctx -n argocd get applications,externalsecrets"
