#!/usr/bin/env python3
"""SBP Deployment Services (SBP-DS): the Terraform runner's checks and its plan summary (step 6).

Terraform builds clusters (the hub's `env` variable names one), and a cluster can hold more than one environment
(OCI: dev and demo in `nonprod`), so the runner works per cluster. Reads, in an environments repository:
  infra/<cluster>/infrastructure.yaml  the hub Terraform a cluster uses: cloud, hub commit, state backend,
                                       non-secret variables, and who the runner signs in as (identifiers only)
  infra/<cluster>/plan.json            the plan summary a person approved (written by the runner, never by hand)

  infra.py check <repo> <cluster> [--github-output]   validate; print what the runner needs
  infra.py prepare <repo> <cluster> <module-dir>      write terraform.tfvars.json and backend.hcl into the module
  infra.py summarize <plan.json> <summary.json> [--markdown <file>]
                                                      from `terraform show -json`: counts, each resource's actions,
                                                      and a fingerprint of the planned changes; no values
  infra.py compare <approved summary.json> <plan.json>
                                                      exit 0 only if a new plan makes exactly the approved changes

Secret variables (passwords, keys) never enter these files: the runner takes them from the repository's GitHub
secrets TF_<CLUSTER>_<NAME>. Standard library plus PyYAML.
"""
import argparse
import hashlib
import json
import os
import pathlib
import re
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import generate as g  # noqa: E402

MODULES = {"oci": "infra/terraform/oci", "aws": "infra/terraform/aws", "azure": "infra/terraform/azure",
           "gcp": "infra/terraform/gcp"}
# The hub modules' sensitive variables: GitHub secrets TF_<CLUSTER>_<NAME>, never infrastructure.yaml.
SECRET_VARIABLES = {
    "oci": ["postgres_password", "webhook_secret", "field_encryption_keys", "streaming_auth_token"],
    "aws": ["postgres_password", "kafka_password", "webhook_secret", "field_encryption_keys"],
    "azure": ["postgres_password", "webhook_secret", "field_encryption_keys"],
    "gcp": ["postgres_password", "webhook_secret", "field_encryption_keys"],
}
BACKEND_KEYS = {
    "oci": {"bucket", "key", "region", "endpoints", "skip_region_validation", "skip_credentials_validation",
            "skip_requesting_account_id", "skip_metadata_api_check", "use_path_style"},
    "aws": {"bucket", "key", "region", "dynamodb_table", "encrypt", "use_lockfile"},
    "azure": {"resource_group_name", "storage_account_name", "container_name", "key", "use_azuread_auth", "use_oidc",
              "subscription_id", "tenant_id", "client_id"},
    "gcp": {"bucket", "prefix"},
}
RUNNER = {
    "aws": {"awsRoleArn": re.compile(r"arn:aws:iam::\d{12}:role/[\w+=,.@/-]+")},
    "azure": {"azureClientId": g.GUID, "azureTenantId": g.GUID, "azureSubscriptionId": g.GUID},
    "gcp": {"gcpWorkloadIdentityProvider": re.compile(
                r"projects/\d+/locations/global/workloadIdentityPools/[a-z0-9-]+/providers/[a-z0-9-]+"),
            "gcpServiceAccount": re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]@[a-z0-9-]+\.iam\.gserviceaccount\.com")},
    "oci": {},
}
# Losing one of these loses data or the platform; a plan that deletes or replaces one needs two approvers.
PROTECTED = re.compile(
    r"(database|db_system|postgresql|rds|sql_database|kafka|stream|msk|eventhub|redis|elasticache|cache|vault|key_vault|"
    r"secret|kms|bucket|s3_bucket|storage_account|storage_container|container_registry|ecr_repository|"
    r"artifact_registry|artifacts_container_repository|cluster|eks|aks|gke|kubernetes|containerengine)")


def need(cond, where, msg):
    g.need(cond, where, msg)


def clusters_of(repo):
    """{cluster: [(environment, env.yaml)]} from environments/*/env.yaml, planned ones included."""
    out = {}
    for f in sorted((pathlib.Path(repo) / "environments").glob("*/env.yaml")):
        e = g.load(f)
        out.setdefault(e.get("cluster", f.parent.name), []).append((f.parent.name, e))
    return out


def load(repo, cluster):
    where = f"infra/{cluster}/infrastructure.yaml"
    doc = g.load(pathlib.Path(repo) / "infra" / cluster / "infrastructure.yaml")
    g.check_kind(doc, "Infrastructure", where)
    need(doc.get("cluster") == cluster, where, f"cluster must be '{cluster}' (its folder name)")
    members = clusters_of(repo).get(cluster)
    need(members, where, f"no environment runs in cluster '{cluster}' (env.yaml cluster, or the environment's name)")
    cloud = doc.get("cloud")
    need(cloud in MODULES, where, f"cloud must be one of {sorted(MODULES)}")
    need(all(e.get("cloud") == cloud for _, e in members), where, "cloud must match the cluster's environments")
    need(isinstance(doc.get("hubCommit"), str) and re.fullmatch(r"[0-9a-f]{7,40}", doc["hubCommit"]), where,
         "hubCommit must be the hub's git SHA whose infra/terraform this cluster uses")
    backend = doc.get("backend") or {}
    need(isinstance(backend, dict) and backend, where, "backend is required (the state store, as in backend.hcl.example)")
    extra = sorted(set(backend) - BACKEND_KEYS[cloud])
    need(not extra, where, f"unknown backend settings {extra} for {cloud}")
    variables = doc.get("variables") or {}
    need(isinstance(variables, dict), where, "variables must be a mapping")
    secret = sorted(k for k in variables if k in SECRET_VARIABLES[cloud] or g.SECRET_WORDS.search(k))
    need(not secret, where, f"variables holds {secret}: secrets never enter Git; set the GitHub secrets "
                            f"{[secret_name(cluster, k) for k in secret]} instead")
    need(variables.get("env", cluster) == cluster, where,
         "variables.env must be the cluster's name: the hub's Terraform names the cluster's resources pbp-<env>")
    runner = doc.get("runner") or {}
    need(isinstance(runner, dict), where, "runner must be a mapping")
    allowed = RUNNER[cloud]
    extra = sorted(set(runner) - set(allowed))
    need(not extra, where, f"unknown runner settings {extra} on {cloud}"
                           + ("" if allowed else ": OCI signs in with the GitHub secrets OCI_<CLUSTER>_*"))
    for k, pattern in allowed.items():
        need(isinstance(runner.get(k), str) and pattern.fullmatch(runner[k]), where,
             f"runner.{k} is required: the runner's identity, created once by the cloud team (docs/terraform-runner.md)")
    return doc


def secret_name(cluster, var):
    return f"TF_{cluster.upper().replace('-', '_')}_{var.upper()}"


def check(repo, cluster):
    doc = load(repo, cluster)
    cloud = doc["cloud"]
    up = cluster.upper().replace("-", "_")
    secrets = [secret_name(cluster, v) for v in SECRET_VARIABLES[cloud]]
    if cloud == "oci":
        secrets += [f"OCI_{up}_{k}" for k in ("USER", "TENANCY", "FINGERPRINT", "KEY")]
        secrets += [f"TF_{up}_STATE_ACCESS_KEY", f"TF_{up}_STATE_SECRET_KEY"]
    out = {"cluster": cluster, "secretPrefix": up, "cloud": cloud, "hubCommit": doc["hubCommit"], "module": MODULES[cloud],
           "region": str((doc.get("variables") or {}).get("region") or (doc.get("variables") or {}).get("location")
                         or doc["backend"].get("region", "")),
           "secretVariables": " ".join(SECRET_VARIABLES[cloud]), "secrets": " ".join(secrets)}
    out.update({k: (doc.get("runner") or {}).get(k, "") for k in
                ("awsRoleArn", "azureClientId", "azureTenantId", "azureSubscriptionId", "gcpWorkloadIdentityProvider",
                 "gcpServiceAccount")})
    return out


def hcl(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{k} = {hcl(v)}" for k, v in value.items()) + " }"
    return json.dumps(str(value))


def prepare(repo, cluster, module_dir):
    doc = load(repo, cluster)
    module = pathlib.Path(module_dir)
    need(module.is_dir(), str(module), "the hub module folder is missing (check out the hub at hubCommit)")
    variables = dict(doc.get("variables") or {})
    variables.setdefault("env", cluster)
    (module / "terraform.tfvars.json").write_text(json.dumps(variables, indent=2, sort_keys=True) + "\n")
    (module / "backend.hcl").write_text("".join(f"{k} = {hcl(v)}\n" for k, v in doc["backend"].items()))
    return [str(module / "terraform.tfvars.json"), str(module / "backend.hcl")]


def masked(value, sensitive):
    """The planned value with every sensitive part replaced, so nothing derived from a secret reaches Git."""
    if sensitive is True:
        return "(sensitive)"
    if isinstance(value, dict):
        s = sensitive if isinstance(sensitive, dict) else {}
        return {k: masked(v, s.get(k)) for k, v in value.items()}
    if isinstance(value, list):
        s = sensitive if isinstance(sensitive, list) else []
        return [masked(v, s[i] if i < len(s) else None) for i, v in enumerate(value)]
    return value


def summarize(plan):
    """What the plan changes, without any value: counts, each resource's actions, and a fingerprint over the
    addresses, actions and planned values (sensitive values masked first, then hashed)."""
    changes = []
    for rc in plan.get("resource_changes") or []:
        change = rc.get("change") or {}
        actions = list(change.get("actions") or [])
        if actions in (["no-op"], ["read"]):
            continue
        changes.append({"address": rc["address"], "type": rc.get("type", ""), "actions": actions,
                        "after": masked(change.get("after"), change.get("after_sensitive")),
                        "after_unknown": change.get("after_unknown")})
    changes.sort(key=lambda c: c["address"])
    fingerprint = hashlib.sha256(json.dumps(
        [[c["address"], c["actions"], c["after"], c["after_unknown"]] for c in changes],
        sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()
    count = {"add": 0, "change": 0, "destroy": 0, "replace": 0}
    protected = []
    for c in changes:
        a = c["actions"]
        if "delete" in a and "create" in a:
            count["replace"] += 1
        elif a == ["create"]:
            count["add"] += 1
        elif a == ["update"]:
            count["change"] += 1
        elif a == ["delete"]:
            count["destroy"] += 1
        if "delete" in a and PROTECTED.search(c["type"]):
            protected.append(c["address"])
    return {"format": 1, "terraformVersion": plan.get("terraform_version"), "fingerprint": fingerprint,
            "counts": count, "destroysOrReplaces": count["destroy"] + count["replace"], "protected": protected,
            "resources": [{"address": c["address"], "actions": c["actions"]} for c in changes]}


def markdown(s, cluster):
    c = s["counts"]
    lines = [f"Terraform plan for cluster **{cluster}**: {c['add']} to add, {c['change']} to change, {c['replace']} to replace, "
             f"{c['destroy']} to destroy.", ""]
    if s["protected"]:
        lines += ["**Deletes or replaces data or platform resources** (two approvers needed):", ""]
        lines += [f"- `{a}`" for a in s["protected"]] + [""]
    if s["resources"]:
        lines += ["| Resource | Actions |", "| --- | --- |"]
        lines += [f"| `{r['address']}` | {', '.join(r['actions'])} |" for r in s["resources"][:200]]
        if len(s["resources"]) > 200:
            lines.append(f"| … {len(s['resources']) - 200} more | |")
    else:
        lines.append("No changes.")
    lines += ["", f"Fingerprint `{s['fingerprint'][:16]}`: the runner applies only a new plan with the same fingerprint."]
    return "\n".join(lines) + "\n"


def compare(approved, plan):
    now = summarize(plan)
    return now["fingerprint"] == approved.get("fingerprint"), now


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("repo")
    c.add_argument("cluster")
    c.add_argument("--github-output", action="store_true")
    p = sub.add_parser("prepare")
    p.add_argument("repo")
    p.add_argument("cluster")
    p.add_argument("module_dir")
    s = sub.add_parser("summarize")
    s.add_argument("plan")
    s.add_argument("summary")
    s.add_argument("--markdown")
    s.add_argument("--cluster", default="")
    m = sub.add_parser("compare")
    m.add_argument("approved")
    m.add_argument("plan")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "check":
            out = check(a.repo, a.cluster)
            print(json.dumps(out, indent=2))
            if a.github_output:
                with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                    f.writelines(f"{k}={v}\n" for k, v in out.items())
        elif a.cmd == "prepare":
            for path in prepare(a.repo, a.cluster, a.module_dir):
                print(f"wrote {path}")
        elif a.cmd == "summarize":
            summary = summarize(json.loads(pathlib.Path(a.plan).read_text()))
            pathlib.Path(a.summary).write_text(json.dumps(summary, indent=2) + "\n")
            if a.markdown:
                pathlib.Path(a.markdown).write_text(markdown(summary, a.cluster))
            print(json.dumps(summary["counts"]))
        else:
            ok, now = compare(json.loads(pathlib.Path(a.approved).read_text()), json.loads(pathlib.Path(a.plan).read_text()))
            if not ok:
                print("error: the plan differs from the approved one: the infrastructure or its inputs changed since it "
                      "was approved. Run a new plan and approve that.", file=sys.stderr)
                return 1
            print(f"plan matches the approved fingerprint {now['fingerprint'][:16]}")
    except g.ProfileError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
