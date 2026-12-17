# Deploying on each cloud

The same steps on every cloud; only the prerequisites, the `env.yaml` settings and the credentials differ. The hub's
Terraform (`infra/terraform/<cloud>` in `sutherland-banking-platform`) builds one cluster per environment, so on
AWS, Azure and Google Cloud each environment is its own cluster. On OCI, environments may share a cluster (`cluster: nonprod`).

| | OCI (OKE) | AWS (EKS) | Azure (AKS) | Google Cloud (GKE) |
| --- | --- | --- | --- | --- |
| Values and Argo CD Applications | Yes | Yes | Yes | Yes |
| Bootstrap (`bootstrap/bootstrap.sh`) | Yes | Yes | Yes | Yes |
| Vault store | `oci-vault`, instance principal | `aws-secrets-manager`, EKS Pod Identity | `azure-key-vault`, workload identity | `gcp-secret-manager`, GKE Workload Identity |
| Chart registry credentials | Read from the vault | ECR tokens minted by the operator (no stored key) | ACR tokens minted by the operator (no stored key) | Artifact Registry tokens minted by the operator (no stored key) |
| Hub Terraform needed | — | PR #46 | PR #46 | PR #47 |
| Proven in CI | Argo CD in kind (OCI settings) | Generated files tested | Generated files tested | Generated files tested |

## Steps (any cloud)

1. **Infrastructure.** In the hub repository, `infra/terraform/<cloud>`: `terraform plan`, review the plan and its
   cost, a named approval, then `apply`. Then the cloud runbook's manual items (`docs/runbooks/0x-<cloud>.md`,
   last section).
   On AWS, the hub's Terraform also sets cluster access (`cluster_admin_arns`), the Load Balancer Controller's role and,
   with `route53_zone_id`, the ACM certificates (hub PR #48).
2. **Secrets in the vault.** The hub's service secrets (common runbook, section 5) and, for Argo CD,
   `pbp-<cluster>-sbp-git-read-token`: a read-only token on the bank's repositories. On OCI only, also
   `pbp-<cluster>-sbp-registry-username` and `-token` for the chart registry.
3. **Images and chart.** Push the release's images (tagged with the hub commit) to the registry, and the chart:
   `scripts/package-hub-chart.sh <hub checkout> <release> out/` then
   `helm push out/pbp-<release>.tgz oci://<charts_registry>`.
4. **Environment files.** In `sbp-env-<bank>`: the environment's `env.yaml` from `terraform output` (the cloud's
   block below), `charts.url` (in `sbp-ds.yaml`, or per environment in `env.yaml`), then
   `python3 <sbp-deployment-services>/generator/generate.py .` and commit.
5. **Bootstrap.** `bootstrap/bootstrap.sh --env-repo <checkout> --cluster <name> --context <kube context>`. It
   prints the cloud's prerequisites and asks for the context name before it changes anything.
6. **Check.** `kubectl -n argocd get applications,externalsecrets`: the add-on Applications (database setup,
   Temporal, the observability stack, the Load Balancer Controller on AWS) and then the environment's Application are
   Synced and Healthy, the ExternalSecrets are synced. No add-on is installed by hand. Then the hub's checks: runbook section 8, the smoke test and
   `scripts/demo-trace-payment.sh`.

## OCI (`cloud: oci`)

Before the bootstrap: the Streaming user, its group and auth token (Terraform does not create users); an OCIR
repository `sbp-charts/pbp` for the chart; in OCI Vault, besides the hub's secrets: `pbp-<cluster>-sbp-git-read-token`,
`pbp-<cluster>-sbp-registry-username` (`<namespace>/<user>`) and `pbp-<cluster>-sbp-registry-token` (an auth token),
and with a card module `pbp-<env>-ehi-tls-crt` and `pbp-<env>-ehi-tls-key`. SBP-DS turns these into Argo CD's
credentials, the `ocir` image pull secret and the `ehi-tls` certificate in each environment's namespace.

```yaml
cloud: oci
region: uk-london-1
registry: uk-london-1.ocir.io/NAMESPACE/pbp                       # terraform output registry
charts: {url: uk-london-1.ocir.io/NAMESPACE/sbp-charts, oci: true}
secrets:
  vaultId: ocid1.vault.oc1...                                     # terraform output vault_id
oci:
  connectHarnessId: ocid1.connectharness.oc1...                   # terraform output connect_harness_id
config:
  DB_HOST: ...                      # terraform output postgres_endpoint
  KAFKA_BOOTSTRAP: ...              # terraform output kafka_bootstrap
  REDIS_HOST: ...                   # terraform output cache_endpoint
  KEYCLOAK_JWKS: ...                # the identity domain's JWKS URL
ehiSourceRanges: [203.0.113.0/24]   # with a card module: the card processor's ranges (the WAF from Terraform also)
```

## AWS (`cloud: aws`)

Before the bootstrap: hub PRs #46 and #48 or later applied (the operator's ECR token rights, the `sbp-charts/pbp`
repository, the Load Balancer Controller's role, cluster access and, with `route53_zone_id`, the ACM certificates). SBP-DS
installs the controller itself.

```yaml
cloud: aws
region: eu-west-2
registry: 111122223333.dkr.ecr.eu-west-2.amazonaws.com/pbp        # terraform output registry
charts: {url: 111122223333.dkr.ecr.eu-west-2.amazonaws.com/sbp-charts, oci: true}   # terraform output charts_registry
config:
  DB_HOST: ...                      # terraform output postgres_endpoint
  KAFKA_BOOTSTRAP: ...              # terraform output kafka_bootstrap
  REDIS_HOST: ...                   # terraform output cache_endpoint
  KEYCLOAK_JWKS: ...                # Keycloak, or Cognito's JWKS with PBP_AUTH_ROLES_CLAIM: cognito:groups
aws:
  webHost: bank-dev.example.co.uk
  webCertificateArn: arn:aws:acm:...           # the web host's certificate
  ehiCertificateArn: arn:aws:acm:...           # with a card module: the card entry's certificate
  wafAclArn: arn:aws:wafv2:...                 # terraform output waf_acl_arn
  clusterName: pbp-dev                         # terraform output cluster_name (Load Balancer Controller)
  vpcId: vpc-...                               # terraform output vpc_id (Load Balancer Controller)
ehiSourceRanges: [203.0.113.0/24]              # with a card module: the card processor's egress ranges
```

## Azure (`cloud: azure`)

Before the bootstrap: hub PR #46 or later applied (`AcrPull` for the operator's identity); AKS with the OIDC issuer
and workload identity (the hub's Terraform enables both).

```yaml
cloud: azure
region: uksouth
registry: pbpdevxxxxxx.azurecr.io/pbp                                # terraform output registry
charts: {url: pbpdevxxxxxx.azurecr.io/sbp-charts, oci: true}         # terraform output charts_registry
config:
  DB_HOST: ...                      # terraform output postgres_endpoint
  KAFKA_BOOTSTRAP: ...              # terraform output kafka_bootstrap
  REDIS_HOST: ...                   # terraform output cache_endpoint
  KEYCLOAK_JWKS: ...                # Keycloak, or Entra ID's JWKS with PBP_AUTH_ROLES_CLAIM: roles
azure:
  webPrivateIp: 10.40.15.10                    # terraform var web_private_ip
  ehiPrivateIp: 10.40.15.11                    # terraform var ehi_private_ip
  tenantId: <GUID>                             # terraform output tenant_id
  externalSecretsClientId: <GUID>              # terraform output external_secrets_client_id
  keyVaultUri: https://<name>.vault.azure.net/ # terraform output key_vault_uri
```

The Application Gateway (Terraform) is the public entry for web and the card entry on Azure, so `ehiSourceRanges`
is not used there.

## Google Cloud (`cloud: gcp`)

Before the bootstrap: hub PR #47 or later applied (the `sbp-charts` repository, the operator's read access to it,
and the `pbp-<env>-sbp-git-read-token` secret, whose value you add with `gcloud secrets versions add`); GKE with
Workload Identity (the hub's Terraform enables it).

```yaml
cloud: gcp
region: europe-west2
registry: europe-west2-docker.pkg.dev/PROJECT_ID/pbp                  # terraform output registry
charts: {url: europe-west2-docker.pkg.dev/PROJECT_ID/sbp-charts, oci: true}   # terraform output charts_registry
config:
  DB_HOST: ...                      # terraform output postgres_endpoint
  KAFKA_BOOTSTRAP: ...              # terraform output kafka_bootstrap
  REDIS_HOST: ...                   # terraform output cache_endpoint
  KEYCLOAK_JWKS: ...                # Keycloak, brokering to Cloud Identity or the bank's directory
gcp:
  webHost: bank-dev.example.co.uk
  ehiHost: ehi-dev.example.co.uk                # with a card module
  staticIpName: pbp-dev-web                     # terraform output web_ip_name
  certificateName: pbp-dev-web                  # terraform output certificate_name
  securityPolicy: pbp-dev-edge                  # terraform output security_policy_name
  sslPolicy: pbp-dev-tls                        # terraform output ssl_policy_name
  projectId: PROJECT_ID                         # terraform output project_id
  clusterName: pbp-dev                          # terraform output cluster_name
  externalSecretsServiceAccount: pbp-dev-ext-secrets@PROJECT_ID.iam.gserviceaccount.com   # terraform output external_secrets_service_account
```

Cloud Armor (Terraform) restricts the card entry on Google Cloud, so `ehiSourceRanges` is not used there.

## Not yet proven on a real cloud

The CI proof runs Argo CD in kind with the OCI settings. The cloud-specific parts (each vault store, the ECR and
ACR and Artifact Registry token generators, workload identity on AKS and GKE, Pod Identity on EKS) are generated and
tested as files, and have not yet been applied to a real EKS, AKS or GKE cluster.
