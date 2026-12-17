# SBP Deployment Services (SBP-DS)

Part of the **Sutherland Banking Platform**. SBP-DS deploys the SBP Integration Hub (SBP-IH), SBP Quality
Assurance (SBP-QA) and SBP O11y Services (SBP-O11y) for any bank, on OCI first and then Azure, AWS and Google Cloud,
through Git and Argo CD, with gates, approvals and an audit trail. Internal.

Design: *SBP Deployment Services (SBP-DS) – Design v0.1*.

## Status

| Step | What | State |
| --- | --- | --- |
| 1 | Environments repository template; generator from bank profile to Helm values for SBP-IH and SBP-O11y | **This repository** |
| 2 | Argo CD ApplicationSet and bootstrap for OCI | Next |
| 3–10 | CLI, control plane, web console, Terraform runner, progressive rollout, other clouds, SBP-QA, DR drills | Not started |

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
python3 -m unittest discover -s tests -v                            # 27 tests
python3 generator/generate.py template/sbp-env-template              # write generated/
python3 generator/generate.py template/sbp-env-template --check      # CI: fail if out of date
SBP_IH_REPO=../sutherland-banking-platform python3 -m unittest discover -s tests   # against the hub itself
```

## What the generator refuses

Secrets in Git; settings SBP-DS derives (market, bank code, partner modes) set by hand; images built for another
market or other modules than the profile; upcoming markets anywhere but simulators in dev and demo; production or
DR without live partners, standard size and two approvers; live partners before SBP-IH has live connectors; a DR
release different from production's.

## Language

The generator is Python with PyYAML, like the hub's other generators (SLO rules, dashboards). The CLI and control
plane (steps 3 and 4) follow the open decision in the design (recommended: Java 21 and Spring Boot, CLI as a
native binary); the generator's rules move with them and these tests stay as the contract.
