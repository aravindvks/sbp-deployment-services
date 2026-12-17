# Working in this repository

- This is **SBP Deployment Services (SBP-DS)**, part of the Sutherland Banking Platform. Its siblings: SBP Integration
  Hub (SBP-IH, repository `sutherland-banking-platform`), SBP Quality Assurance (SBP-QA, the QA team's tool) and
  SBP O11y Services (SBP-O11y, in the hub under `infra/observability`). Keep "SBP" in names.
- SBP-DS deploys the other three through Git and Argo CD. It never pushes to a cluster and never applies Terraform
  without a named approval. Secrets never enter Git or the control plane.
- The design is "SBP Deployment Services (SBP-DS) – Design v0.1". One pull request per delivery step, additive.
- Markets: uk is built; us, co, jm and ae are upcoming (simulators only, never production). Never call them ready.
- Partner tests use the partner's real sandbox, never simulators passed off as one. Live connectors are not built.
- Card data: tokens and last 4 only. Money as decimal strings.
- Internal: not for sharing with Finastra or other partners.
