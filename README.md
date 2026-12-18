# SBP Deployment Services (SBP-DS)

Part of the **Sutherland Banking Platform**. SBP-DS deploys the SBP Integration Hub (SBP-IH), SBP Quality
Assurance (SBP-QA) and SBP O11y Services (SBP-O11y) for any bank, on OCI first and then Azure, AWS and Google Cloud,
through Git and Argo CD, with gates, approvals and an audit trail. Internal.

Design: *SBP Deployment Services (SBP-DS) – Design v0.1*.

## Status

| Step | What | State |
| --- | --- | --- |
| 1 | Environments repository template; generator from bank profile to Helm values for SBP-IH and SBP-O11y | Done |
| 2 | Argo CD for each bank (generated Applications, projects, root), chart packaging, bootstrap for OCI | Done |
| 8 | AWS, Azure and Google Cloud: each cloud's chart settings and first-time setup; Argo CD per cluster | Done (Google Cloud needs hub PR #47) |
| 4 (part) | Release workflow: build and push only what an environment's registry lacks, then a release pull request; promote and roll back the same way | Done (OIDC push on AWS, Azure, Google Cloud needs hub PR #49) |
| 3, 4 | CLI (`sbp-ds`) and control plane: requests, gates (approvers, four eyes, change windows), merges, audit trail | Done, not yet run against real GitHub ([docs/control-plane.md](docs/control-plane.md)) |
| 5 | Web console (environments, releases waiting, audit trail), served by the control plane; Helm chart for both | Done, not yet run against real GitHub |
| 6 | Terraform runner: plan as a pull request (summary and fingerprint, no values), named approval (two for deletes of data or platform resources), apply exactly the approved plan | Done, not yet run against a real cloud ([docs/terraform-runner.md](docs/terraform-runner.md)) |
| 7 | Progressive rollout: Argo Rollouts canaries over the hub's own Deployments, checked against the service's errors and the journey SLOs between steps; automatic rollback | Done, not yet run on a real cluster ([docs/progressive-rollout.md](docs/progressive-rollout.md)) |
| 9, 10 | SBP-QA, DR drills | Not started |

## Layout

| Path | What | Language |
| --- | --- | --- |
| `generator/` | bank profile to Helm values and Argo CD files; release planner; Terraform runner checks and plan summary | Python (PyYAML) |
| `actions/release/` | the release workflow's steps | GitHub Actions |
| `actions/terraform/` | the Terraform runner's steps | GitHub Actions |
| `core/` | the gates: approvals, change windows, release pull requests | Java 21, JDK only |
| `control-plane/` | requests, approvals, merges, audit; GitHub and Argo CD | Java 21, Spring Boot 3.3, PostgreSQL 16 |
| `cli/` | `sbp-ds`, the command line | Java 21, JDK only |
| `console/` | the web console, served by the control plane | React 18, TypeScript, Vite |
| `deploy/helm/sbp-ds-control-plane/` | the control plane and console, for Argo CD | Helm |
| `template/sbp-env-template/` | each bank's environments repository | YAML |

```bash
./gradlew build                     # core, control plane (needs Docker for its PostgreSQL tests), CLI
```

## The release workflow (step 4, first part)

Each bank's environments repository has a `release` workflow (Actions tab; later the CLI and control plane run it).
It plans from the profile and `env.yaml`, signs in to the environment's registry (OIDC on AWS, Azure and Google
Cloud; OCIR token on OCI), builds and pushes only what is missing (the eleven images for the bank's market and
modules, the chart with its O11y files), writes `release.yaml` and the generated files, and opens a pull request.
Merging it deploys. Promote with `from_environment`; roll back by reverting the pull request, or by releasing an
earlier version (nothing is rebuilt while it is still in the registry). See [docs/release.md](docs/release.md).

## What step 1 gives

- `template/sbp-env-template/`: the repository each bank gets (`sbp-env-<bank>`): its profile, one folder per
  environment (dev, demo, prod, dr), and a check that the generated values are current. Prod and DR are
  `planned` until SBP-IH has live partner connectors.
- `generator/generate.py`: reads the profile, each `env.yaml` and `release.yaml`, refuses anything unsafe, and writes
  `generated/sbp-ih-values.yaml` and `generated/sbp-o11y-values.yaml` for the hub chart. Field reference:
  [docs/bank-profile.md](docs/bank-profile.md).
- `tests/`: the rules, plus the step's proof: for SBP-IH's five CI test banks and four markets, the generated
  values carry the modules, market and bank code CI deploys today, and every key set exists in the hub chart.

```bash
pip install pyyaml
python3 -m unittest discover -s tests -v                            # 84 tests
python3 generator/generate.py template/sbp-env-template              # write generated/
python3 generator/generate.py template/sbp-env-template --check      # CI: fail if out of date
SBP_IH_REPO=../sutherland-banking-platform python3 -m unittest discover -s tests   # against the hub itself
```

## What step 2 adds

- **Argo CD objects per bank**, generated into `argocd/clusters/<cluster>/apps/` (step 8 moved them there from `argocd/generated/`): one Application per environment (the hub's
  packaged chart plus that environment's generated values), two projects that allow only this bank's
  repositories and namespaces, and a root Application that keeps all of them, itself included, in step with Git.
  Applications are generated rather than templated by an ApplicationSet, so each one shows in the pull request that
  changes it.
- **`scripts/package-hub-chart.sh`**: packages the hub chart for a release with its O11y rules and dashboards, as
  the hub's deploy workflow does. Argo CD cannot render the chart straight from Git: those files are copied in at
  packaging time.
- **`bootstrap/bootstrap.sh`** (OCI): installs the External Secrets operator and Argo CD at pinned versions
  (`bootstrap/versions.env`), applies the cluster's `bootstrap.yaml` (the vault store; Argo CD's Git and chart
  registry credentials, read from the vault) and the root Application. Asks for the context name before it acts.
- **CI `argocd-kind`**: in a throwaway kind cluster, Argo CD installed as the bootstrap installs it syncs the
  template bank's dev and demo from Git and the packaged chart, the result is checked against the profile and
  release (market, bank code, image tag, modules, vault store, O11y rules and dashboards), and a change made by
  hand is put back. Pod health is not checked: the hub's images and its database, Kafka and Temporal are not in
  kind (the hub's own CI runs those).

## What step 8 adds (AWS, Azure, Google Cloud)

- **Argo CD per cluster** (`argocd/clusters/<cluster>/`): the hub's Terraform builds one cluster per environment, so
  each cluster's Argo CD deploys only its own environments. On OCI, environments may share a cluster.
- **Each cloud's chart settings** in `env.yaml`, required and checked: on AWS the web host, certificates, WAF and the
  card processor's ranges; on Azure the private IPs, tenant, the operator's identity and the Key Vault.
- **Bootstrap on AWS, Azure and Google Cloud**: the vault store through EKS Pod Identity, AKS workload identity or
  GKE Workload Identity, and chart registry tokens minted by the operator (ECR, ACR, Artifact Registry), so no
  registry key is stored anywhere. Needs hub PRs #46 and #47.
- [docs/clouds.md](docs/clouds.md): the steps and prerequisites per cloud.

## Cluster add-ons (fewer manual steps)

Each cluster's root Application also brings up what the hub needs beside it, as Argo CD Applications at pinned chart
versions (`ADDON_CHARTS` in the generator), in order, before the hub:

| Wave | Add-on | Chart |
| --- | --- | --- |
| -3 | Database setup: the `pbp` database where the cloud did not make it (OCI), replication for the outbox relay (the cloud's SQL), from the vault's password; on OCI also the `ocir` image pull secret and the `ehi-tls` certificate from the vault | raw manifests in `argocd/clusters/<cluster>/platform/` |
| -2 | AWS Load Balancer Controller (AWS) | `aws-load-balancer-controller` 3.8.0 |
| -2 | Prometheus, Grafana and the Prometheus Operator | `kube-prometheus-stack` 96.5.0 |
| -1 | Temporal, creating its own databases and schema, one namespace per environment | `temporal` 1.9.0 |
| -1 | Tempo, Loki, Promtail, and the OpenTelemetry Collector with the hub's configuration | `tempo` 3.2.2, `loki` 7.7.0, `promtail` 6.17.1, `opentelemetry-collector` 0.185.0 |

Defaults: Temporal always; the observability stack with the open-source O11y backend; the Load Balancer Controller on
AWS. `addons:` in `env.yaml` turns any of them off (a bank with its own Temporal or monitoring).

## What the generator refuses

Secrets in Git; settings SBP-DS derives (market, bank code, partner modes) set by hand; images built for another
market or other modules than the profile; upcoming markets anywhere but simulators in dev and demo; production or
DR without live partners, standard size and two approvers; live partners before SBP-IH has live connectors; a DR
release different from production's; a release that is not a chart version; two environments in one namespace;
environments in one cluster on different vaults.

## Language

The generator is Python with PyYAML, like the hub's other generators (SLO rules, dashboards). The CLI and control
plane (steps 3 and 4) follow the open decision in the design (recommended: Java 21 and Spring Boot, CLI as a
native binary); the generator's rules move with them and these tests stay as the contract.
