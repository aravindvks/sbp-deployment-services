# sbp-env-<bank>: one bank's environments

The desired state of one bank's SBP environments, managed by SBP Deployment Services (SBP-DS). Every change is a
pull request, so this repository's history is the bank's deployment history. Secrets never enter it.

| File | Who writes it |
| --- | --- |
| `bank-profile.yaml` | Delivery, once per bank (SBP-QA and SBP-O11y read it too) |
| `environments/<env>/env.yaml` | Delivery, with addresses from `terraform output` |
| `environments/<env>/release.yaml` | SBP-DS, in promotion pull requests |
| `sbp-ds.yaml` | Delivery, once per bank: where this repository and the chart registry are |
| `environments/<env>/generated/`, `argocd/generated/`, `argocd/bootstrap/` | SBP-DS's generator; do not edit |

Start a bank: copy this template to `sbp-env-<bank>`, edit `bank-profile.yaml`, `sbp-ds.yaml` and each `env.yaml`, then run
`python3 <sbp-deployment-services>/generator/generate.py .` and commit `generated/`.
