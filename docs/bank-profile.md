# Bank profile, environment and release files

All three files carry `apiVersion: sbp.sutherland/v1`. The generator refuses anything it does not recognise,
and says why.

## bank-profile.yaml (kind: BankProfile)

| Field | Meaning | Rules |
| --- | --- | --- |
| `bank` | Short name; the repository is `sbp-env-<bank>` | lower case, digits, hyphens |
| `name` | Display name | required |
| `market` | Market pack | `uk` built; `us`, `co`, `jm`, `ae` upcoming: simulators in dev and demo only |
| `bankCode` | The bank's code in its market (UK sort code, US routing number…) | quoted digits |
| `modules` | What the bank runs | from onboarding, payments, compliance (always on), cards, creditcards, recon |
| `partners` | Vendor per role | core `finastra-essence`, kyc `atfinity`; cards `thredd` with a card module; credit `to-be-chosen` with creditcards |
| `o11y.backend` | SBP-O11y backend | `open-source` (default) or `cloud-native` (OCI APM on OCI, Google Managed Prometheus on Google Cloud) |

## sbp-ds.yaml (kind: DeploymentSettings)

| Field | Meaning | Rules |
| --- | --- | --- |
| `envRepo.url`, `revision`, `path` | This repository, the branch Argo CD follows, and where the bank's files sit in it | https; path relative |
| `charts.url`, `charts.oci` | The registry holding the hub's packaged chart | OCI registry without a scheme (`oci: true`), or an http(s) Helm repository |

## environments/&lt;env&gt;/env.yaml (kind: Environment)

| Field | Meaning | Rules |
| --- | --- | --- |
| `environment` | `dev`, `demo`, `prod` or `dr` | must match the folder |
| `planned` | Not deployable yet; nothing generated | prod and dr until live connectors exist |
| `cloud`, `region` | Where it runs | `oci`, `azure`, `aws`, `gcp` |
| `size` | `small` (the hub's demo sizing) or `standard` (the hub's defaults) | production and DR: `standard` |
| `partnerTargets` | `simulator`, `sandbox` or `live` | production and DR: `live`; `live` refused until SBP-IH has live connectors |
| `registry` | Image registry | from `terraform output` |
| `secrets.vaultId` | OCI Vault OCID | required on OCI; one vault per cluster; the secrets stay in the vault |
| `config` | Non-secret addresses for the hub's ConfigMap | no key that looks like a credential; not the keys SBP-DS derives |
| `cluster` | The cluster it runs in | default the environment's name; on AWS, Azure and Google Cloud it must be (one cluster per environment) |
| `namespace` | Kubernetes namespace | default `pbp-<env>`; different per environment in one cluster |
| `config` `DB_HOST`, `KAFKA_BOOTSTRAP`, `REDIS_HOST`, `KEYCLOAK_JWKS` | Addresses the chart only has placeholders for | required on every cloud |
| `oci` | `connectHarnessId`: the Streaming Connect configuration's OCID (terraform output `connect_harness_id`) | OCI only, required |
| `aws` | `webHost`, `webCertificateArn`, `wafAclArn`, and `ehiCertificateArn` with a card module; `clusterName` and `vpcId` for the Load Balancer Controller | AWS only; see [clouds.md](clouds.md) |
| `addons` | `temporal`, `o11yStack`, `loadBalancerController`: true or false | defaults: Temporal on, the stack with the open-source O11y backend, the controller on AWS; one set per cluster |
| `azure` | `webPrivateIp`, `ehiPrivateIp`, `tenantId`, `externalSecretsClientId`, `keyVaultUri` | Azure only; see [clouds.md](clouds.md) |
| `gcp` | `webHost`, `ehiHost` with a card module, `staticIpName`, `certificateName`, `securityPolicy`, `sslPolicy`, `projectId`, `clusterName`, `externalSecretsServiceAccount` | Google Cloud only; see [clouds.md](clouds.md) |
| `ehiSourceRanges` | The card processor's egress CIDRs, for the card entry | required on AWS with a card module; not on Azure or Google Cloud |
| `charts` | This environment's chart registry, in place of `sbp-ds.yaml`'s | same rules; one per cluster |
| `ci` | Who the release workflow pushes images and the chart as: AWS `awsRoleArn`; Azure `azureClientId`, `azureSubscriptionId`; Google Cloud `gcpWorkloadIdentityProvider`, `gcpServiceAccount` | identifiers from the hub's Terraform (`release_github_repository`), never credentials; needed to release on AWS, Azure and Google Cloud; not on OCI (secrets `OCIR_USERNAME`, `OCIR_TOKEN`); see [release.md](release.md) |
| `web` | `identityUrl`, `grafanaUrl`: the sign-in and Grafana addresses built into the web image | default the dev port-forwards (`http://localhost:8180`, `:3001`); https in production and DR; equal for environments sharing a registry |
| `rollout` | Progressive rollout (step 7): `services` (hub services released step by step), `steps` (default `[20, 50]` per cent), `pauseMinutes` (default 5), `maxErrorRatio` (default 0.02) | needs the in-cluster observability stack; services must be deployed for the bank's modules; see [progressive-rollout.md](progressive-rollout.md) |
| `approvers`, `changeWindows` | Production gates | two or more approvers for production and DR; windows used from step 4 |

## environments/&lt;env&gt;/release.yaml (kind: Release)

`release` is the hub chart's version (like `2026.12.1`, no leading zeros). `products.sbp-ih.commit` is the SHA the images were built from (their tag). `builtFor` records the market and
modules of that build and must equal the profile's: a build carries exactly one market's rules. Production and DR
must hold identical release files. `sbp-o11y` is recorded (it ships in the hub chart today); `sbp-qa` is recorded
and deployed once the QA team provides its chart.

## What is generated

| Hub chart value | From |
| --- | --- |
| `cloud`, `env` | env.yaml |
| `image.registry`, `image.tag` | env.yaml `registry`, release.yaml commit |
| `modules` | profile |
| `config.PBP_MARKET`, `config.PBP_BANK_CODE` | profile |
| `config.ESSENCE_MODE`, `ATFINITY_MODE`, `THREDD_MODE`, `CREDIT_MODE` | `partnerTargets`, for the roles the modules use |
| other `config` | env.yaml `config` |
| `services` | `size`; the vendor simulator only with `partnerTargets: simulator` |
| `externalSecrets` | the cloud's vault: OCI Vault, Azure Key Vault, AWS Secrets Manager, Google Secret Manager |
| `aws.*`, `azure.*`, `gcp.*` | env.yaml's cloud block (Azure: the two private IPs; Google Cloud: the load balancer's settings) |
| `ehiLoadBalancer.sourceRanges` | env.yaml `ehiSourceRanges` |
| `observability.*` | profile `o11y.backend` and the cloud |

Not yet in the profile: per-bank SLO targets and impact tolerances. SBP-O11y's chart uses the platform's targets
for every bank today; per-bank targets need a hub change first.
