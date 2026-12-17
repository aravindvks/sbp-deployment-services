# Deploying on each cloud

The same steps on every cloud; only the prerequisites, the `env.yaml` settings and the credentials differ. The hub's
Terraform (`infra/terraform/<cloud>` in `sutherland-banking-platform`) builds one cluster per environment, so on
AWS and Azure each environment is its own cluster. On OCI, environments may share a cluster (`cluster: nonprod`).

| | OCI (OKE) | AWS (EKS) | Azure (AKS) | Google Cloud (GKE) |
| --- | --- | --- | --- | --- |
| Values and Argo CD Applications | Yes | Yes | Yes | Yes |
| Bootstrap (`bootstrap/bootstrap.sh`) | Yes | Yes | Yes | Later in step 8 |
| Vault store | `oci-vault`, instance principal | `aws-secrets-manager`, EKS Pod Identity | `azure-key-vault`, workload identity | — |
| Chart registry credentials | Read from the vault | ECR tokens minted by the operator (no stored key) | ACR tokens minted by the operator (no stored key) | — |
| Proven in CI | Argo CD in kind (OCI settings) | Generated files tested | Generated files tested | Generated files tested |

## Steps (any cloud)

1. **Infrastructure.** In the hub repository, `infra/terraform/<cloud>`: `terraform plan`, review the plan and its
   cost, a named approval, then `apply`. Then the cloud runbook's manual items (`docs/runbooks/0x-<cloud>.md`,
   last section).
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
6. **Check.** `kubectl -n argocd get applications,externalsecrets`: the environment's Application is Synced and
   Healthy, the ExternalSecrets are synced. Then the hub's checks: runbook section 8, the smoke test and
   `scripts/demo-trace-payment.sh`.

## AWS (`cloud: aws`)

Before the bootstrap: hub PR #46 or later applied (the operator's ECR token rights and the `sbp-charts/pbp`
repository); the AWS Load Balancer Controller (runbook 03, section 9); ACM certificates.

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

## Not yet proven on a real cloud

The CI proof runs Argo CD in kind with the OCI settings. The cloud-specific parts (each vault store, the ECR and
ACR token generators, workload identity on AKS, Pod Identity on EKS) are generated and tested as files, and have not
yet been applied to a real EKS or AKS cluster.
