# Terraform variables for OCI

One `<environment>.tfvars` per environment, for the hub's `infra/terraform/oci` module. The Terraform runner
(SBP-DS step 6) plans, prices and, after a named approval, applies exactly the stored plan. Nothing is applied
from here by hand. Credentials never live in this repository: the runner uses OCI workload identity.
