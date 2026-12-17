# Releasing with SBP-DS

Internal. The release workflow replaces the runbooks' Phase 3 (building and pushing images and the chart by hand)
and the hand-edited `release.yaml`.

## What runs where

| Piece | Where | Does |
| --- | --- | --- |
| `.github/workflows/release.yml` | the bank's `sbp-env-<bank>` (from the template) | inputs, then opens the release pull request |
| `actions/release/action.yml` | SBP-DS, checked out by the workflow | plan, sign in, build and push what is missing, write the files |
| `generator/release.py` | SBP-DS | `plan`, `set`, `current`: the checks and the files, shared with the CLI and control plane |

The workflow never touches a cluster. Merging its pull request is the deployment: Argo CD syncs from main.

## One-time setup per bank

1. Copy `.github/workflows/release.yml` from the template if the repository predates it.
2. Repository secrets: `SBP_DS_READ_TOKEN` (already there for the check), `SBP_IH_READ_TOKEN` (read the hub; used
   only when something must be built). Optional `SBP_RELEASE_TOKEN` (fine-grained, contents and pull requests:
   write on this repository): pull requests it opens run the check workflow. Without it, turn on *Settings >
   Actions > General > Allow GitHub Actions to create and approve pull requests*; the release run validates the
   files itself, but the check workflow does not start on pull requests opened with the built-in token.
3. The push identity, per environment:

| Cloud | Hub Terraform | env.yaml |
| --- | --- | --- |
| AWS | `release_github_repository = "<owner>/sbp-env-<bank>"` (and `github_oidc_provider_arn` if the account has one) | `ci: {awsRoleArn: <release_role_arn>}` |
| Azure | `release_github_repository` | `ci: {azureClientId: <release_client_id>, azureSubscriptionId: <subscription_id>}` |
| Google Cloud | `release_github_repository` | `ci: {gcpWorkloadIdentityProvider: <release_workload_identity_provider>, gcpServiceAccount: <release_service_account>}` |
| OCI | none (no GitHub OIDC) | none; secrets `OCIR_USERNAME` (`<namespace>/<user>`) and `OCIR_TOKEN` |

The identities can push to the image and chart repositories only, and only from the repository's `main` branch.

4. For anything but a dev test, `web: {identityUrl, grafanaUrl}` in env.yaml: they are built into the web image.

## Use

| To | Inputs |
| --- | --- |
| Release a hub commit | `environment`, `release` (new chart version), `hub_commit` |
| Promote | `environment`, `from_environment` |
| Roll back | revert the release pull request; or `environment`, an earlier `release` and its `hub_commit` |

A release version is never reused for another commit: the run stops if the registry already holds that chart
version from a different commit. Releasing `prod` sets `dr` to the same release in the same pull request.

## Not run yet

Never run against a real registry. Tested: the planner and the files (unit tests), the workflows (actionlint).
