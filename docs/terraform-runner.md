# The Terraform runner (step 6)

Internal. The runner builds and changes a bank's cloud infrastructure with the hub's Terraform
(`infra/terraform/<cloud>` in `sutherland-banking-platform`), with no one running Terraform on a laptop.

## How it works

1. **Plan.** Someone with `sbp-ds-releaser` asks for a plan of a cluster (`sbp-ds plan-infra <bank> <cluster>`, the
   console's Infrastructure tab, or the Actions tab). The bank's `terraform` workflow checks out the hub's Terraform at
   `hubCommit`, signs in as the runner identity, plans, and opens a pull request with `infra/<cluster>/plan.json`:
   the counts, each resource's actions and a fingerprint. No values: the binary plan and its JSON hold secrets and
   never leave the runner.
2. **Approve.** In SBP-DS, like a release, with stricter gates:

   | Cluster holds | Approval |
   | --- | --- |
   | dev, demo | one person other than the requester (never self-approved, even for dev) |
   | prod or dr (planned or not) | a named approver from those environments' env.yaml `approvers`, not the requester, inside one of their change windows |
   | a plan that deletes or replaces a database, stream, cache, vault, bucket, registry or cluster | two approvers |

3. **Apply.** SBP-DS merges the pull request; the merge runs the `terraform` workflow on main, which plans again and
   applies only if the fingerprint equals the approved one. If anything changed in between (someone else's change,
   drift, a new hub commit), it stops: ask for a new plan.

A cluster is the hub Terraform's `env`: on OCI, dev and demo share `nonprod`; on AWS, Azure and Google Cloud each
environment is its own cluster.

## infra/&lt;cluster&gt;/infrastructure.yaml

| Field | What |
| --- | --- |
| `cluster`, `cloud` | the folder's name; the cloud of the environments in it |
| `hubCommit` | the hub commit whose `infra/terraform/<cloud>` this cluster uses |
| `backend` | the state store, as the module's `backend.hcl.example` (no credentials) |
| `variables` | the module's `terraform.tfvars` without its secret variables; `env` is the cluster's name |
| `runner` | the runner identity: AWS `awsRoleArn`; Azure `azureClientId`, `azureTenantId`, `azureSubscriptionId`; Google Cloud `gcpWorkloadIdentityProvider`, `gcpServiceAccount`; OCI none |

The checks (`generator/infra.py check`) refuse a secret in `variables`, unknown backend settings, a cloud that
differs from the cluster's environments, and a missing runner identity.

## One-time setup per cluster

### GitHub secrets (bank's environments repository)

`SBP_DS_READ_TOKEN` and `SBP_IH_READ_TOKEN` (already there for releases), and the module's secret variables as
`TF_<CLUSTER>_<VARIABLE>` (cluster upper case, hyphens as underscores):

| Cloud | Secrets |
| --- | --- |
| OCI | `TF_<C>_POSTGRES_PASSWORD`, `_WEBHOOK_SECRET`, `_FIELD_ENCRYPTION_KEYS`, `_STREAMING_AUTH_TOKEN`; `OCI_<C>_USER`, `_TENANCY`, `_FINGERPRINT`, `_KEY` (the runner's API key); `TF_<C>_STATE_ACCESS_KEY`, `_STATE_SECRET_KEY` (a Customer Secret Key for the state bucket) |
| AWS | `TF_<C>_POSTGRES_PASSWORD`, `_KAFKA_PASSWORD`, `_WEBHOOK_SECRET`, `_FIELD_ENCRYPTION_KEYS` |
| Azure, Google Cloud | `TF_<C>_POSTGRES_PASSWORD`, `_WEBHOOK_SECRET`, `_FIELD_ENCRYPTION_KEYS` |

Use the same values as the first Terraform run if the cluster exists already: Terraform writes them to the vault.

### The runner identity (the cloud team, once)

An identity that can apply Terraform cannot create itself, so the cloud team makes it once. It trusts only the bank's
environments repository's `main` branch (`repo:<owner>/sbp-env-<bank>:ref:refs/heads/main`). It needs the rights the
hub's Terraform needs: create and change networks, clusters, databases, IAM roles and policies.

**AWS**

```bash
REPO=<owner>/sbp-env-<bank>; C=<cluster>
aws iam list-open-id-connect-providers | grep -q token.actions.githubusercontent.com || \
  aws iam create-open-id-connect-provider --url https://token.actions.githubusercontent.com --client-id-list sts.amazonaws.com
ACCOUNT=$(aws sts get-caller-identity --query Account --output text)
cat > trust.json <<EOF
{"Version":"2012-10-17","Statement":[{"Effect":"Allow",
 "Principal":{"Federated":"arn:aws:iam::$ACCOUNT:oidc-provider/token.actions.githubusercontent.com"},
 "Action":"sts:AssumeRoleWithWebIdentity",
 "Condition":{"StringEquals":{"token.actions.githubusercontent.com:aud":"sts.amazonaws.com",
                              "token.actions.githubusercontent.com:sub":"repo:$REPO:ref:refs/heads/main"}}}]}
EOF
aws iam create-role --role-name pbp-$C-terraform --assume-role-policy-document file://trust.json
aws iam attach-role-policy --role-name pbp-$C-terraform --policy-arn arn:aws:iam::aws:policy/AdministratorAccess
```

The account now has a GitHub OIDC provider: set the hub Terraform's `github_oidc_provider_arn` to it (hub PR #49).

**Azure**

```bash
REPO=<owner>/sbp-env-<bank>; C=<cluster>; SUB=<subscription id>
APP=$(az ad app create --display-name pbp-$C-terraform --query appId -o tsv); az ad sp create --id $APP
az ad app federated-credential create --id $APP --parameters "{\"name\":\"main\",\"issuer\":\"https://token.actions.githubusercontent.com\",\"subject\":\"repo:$REPO:ref:refs/heads/main\",\"audiences\":[\"api://AzureADTokenExchange\"]}"
az role assignment create --assignee $APP --role Owner --scope /subscriptions/$SUB
az role assignment create --assignee $APP --role "Storage Blob Data Contributor" \
  --scope $(az storage account show -n <state account> -g pbp-terraform --query id -o tsv)
```

`runner`: `azureClientId: $APP`, `azureTenantId`, `azureSubscriptionId`. Add `use_oidc: true` to `backend`.

**Google Cloud**

```bash
REPO=<owner>/sbp-env-<bank>; C=<cluster>; P=<project id>; N=$(gcloud projects describe $P --format='value(projectNumber)')
gcloud iam workload-identity-pools create sbp-terraform --project $P --location global
gcloud iam workload-identity-pools providers create-oidc github --project $P --location global --workload-identity-pool sbp-terraform \
  --issuer-uri https://token.actions.githubusercontent.com \
  --attribute-mapping google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.ref=assertion.ref \
  --attribute-condition "assertion.repository == '$REPO' && assertion.ref == 'refs/heads/main'"
gcloud iam service-accounts create pbp-$C-terraform --project $P
gcloud projects add-iam-policy-binding $P --member serviceAccount:pbp-$C-terraform@$P.iam.gserviceaccount.com --role roles/owner
gcloud iam service-accounts add-iam-policy-binding pbp-$C-terraform@$P.iam.gserviceaccount.com --role roles/iam.workloadIdentityUser \
  --member "principalSet://iam.googleapis.com/projects/$N/locations/global/workloadIdentityPools/sbp-terraform/attribute.repository/$REPO"
```

`runner`: `gcpWorkloadIdentityProvider: projects/$N/locations/global/workloadIdentityPools/sbp-terraform/providers/github`,
`gcpServiceAccount: pbp-$C-terraform@$P.iam.gserviceaccount.com`.

**OCI** (no GitHub OIDC: an API key, held only in GitHub secrets)

1. A user `sbp-terraform-<cluster>` in a group `sbp-terraform` with the policies the hub's runbook 01 lists for the
   person running Terraform (manage all-resources in the compartment; tenancy-level dynamic groups and policies).
2. An API signing key for that user: its OCID, fingerprint and private key go to `OCI_<C>_USER`, `_FINGERPRINT`,
   `_KEY`; the tenancy OCID to `OCI_<C>_TENANCY`.
3. A Customer Secret Key for the state bucket: `TF_<C>_STATE_ACCESS_KEY`, `TF_<C>_STATE_SECRET_KEY`.

Rotate the API key every 90 days.

## Not run yet

Tested: the checks and plan summary (13 unit tests, sample plans), the workflow (actionlint), the gates (core
and control plane tests). Never run against a real cloud: the first plan of each cloud will show what to fix.
