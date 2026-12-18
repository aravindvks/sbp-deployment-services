# Infrastructure

One folder per cluster (`infra/<cluster>/`), for the hub's `infra/terraform/<cloud>` module. The cluster is the
hub's `env` variable: on OCI dev and demo share `nonprod`; on AWS, Azure and Google Cloud each environment is its
own cluster, named after it.

- `infrastructure.yaml`: cloud, hub commit, state backend, non-secret variables, the runner's identity (identifiers).
- `plan.json`: the plan summary a person approved. The Terraform runner writes it; never edit it by hand.

The runner (`.github/workflows/terraform.yml`, SBP-DS step 6) plans and opens a pull request with the summary; SBP-DS
merges it only after a named approval (two when it deletes or replaces data or platform resources); merging applies
exactly the approved plan. Nothing is applied by hand. Secrets never live here: see SBP-DS `docs/terraform-runner.md`.
