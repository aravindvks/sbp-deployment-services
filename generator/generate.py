#!/usr/bin/env python3
"""SBP Deployment Services (SBP-DS): bank profile -> Helm values, for one bank's environments repository.

Reads, in an environments repository (sbp-env-<bank>):
  bank-profile.yaml                     the bank: market, bank code, modules, partners, O11y backend
  sbp-ds.yaml                           where this repository and the hub's packaged chart live, for Argo CD
  environments/<env>/env.yaml           the environment: cloud, region, size, partner targets, addresses
  environments/<env>/release.yaml       the product versions this environment runs

Writes, for every environment that is not marked planned:
  environments/<env>/generated/sbp-ih-values.yaml     values for the hub chart (deploy/helm/pbp)
  environments/<env>/generated/sbp-o11y-values.yaml   the O11y switches of the same chart
and for each cluster (an environment's `cluster`, by default its own name: the hub's Terraform builds one per
environment):
  argocd/clusters/<cluster>/apps/     Argo CD for that cluster: its projects, one Application per environment in
                                      it, and the root Application that keeps them (and itself) in step with Git
  argocd/clusters/<cluster>/bootstrap.yaml
                                      what the one-time bootstrap applies: the cloud vault store and Argo CD's
                                      Git and chart registry credentials (OCI, AWS, Azure, Google Cloud)
  argocd/clusters/<cluster>/external-secrets-values.yaml
                                      the External Secrets operator's Helm values (Azure, Google Cloud: workload identity)
  argocd/clusters/<cluster>/apps/addons.yaml, platform/
                                      the cluster add-ons as Argo CD Applications at pinned versions (AWS Load Balancer
                                      Controller, Temporal, the observability stack) and the database setup job

Argo CD renders the hub's packaged chart with values-<cloud>.yaml from the chart, then the two generated files.

  python3 generator/generate.py <repo>            write generated/ for every environment
  python3 generator/generate.py <repo> --check    write nothing; exit 1 if generated/ is missing or out of date

Standard library plus PyYAML. Secrets never enter these files: env.yaml may name addresses, never credentials.
"""
import argparse
import ipaddress
import pathlib
import re
import sys

import yaml

API_VERSION = "sbp.sutherland/v1"

# What SBP-IH can run today. Keep in step with the hub repository.
MODULES = ["onboarding", "payments", "compliance", "cards", "creditcards", "recon"]
ALWAYS_ON = ["onboarding", "payments", "compliance"]
BUILT_MARKETS = ["uk"]                         # market packs built in SBP-IH
UPCOMING_MARKETS = ["us", "co", "jm", "ae"]    # designed, upcoming: simulators only, never production
CLOUDS = ["oci", "azure", "aws", "gcp"]
SECRET_STORES = {"oci": "oci-vault", "azure": "azure-key-vault", "aws": "aws-secrets-manager",
                 "gcp": "gcp-secret-manager"}
ENVIRONMENTS = ["dev", "demo", "prod", "dr"]
PRODUCTION = ["prod", "dr"]
SIZES = ["small", "standard"]
CARD_MODULES = ["cards", "creditcards"]
# The chart's own values-<cloud>.yaml holds placeholders for these: every environment must set them.
REQUIRED_CONFIG = ["DB_HOST", "KAFKA_BOOTSTRAP", "REDIS_HOST", "KEYCLOAK_JWKS"]
BOOTSTRAP_CLOUDS = ["oci", "aws", "azure", "gcp"]
GCP_NAME = re.compile(r"[a-z]([-a-z0-9]{0,61}[a-z0-9])?")      # Google Cloud resource names
GUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
HOSTNAME = re.compile(r"(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}")
ESO = {"name": "external-secrets", "namespace": "external-secrets"}      # the operator's service account
GENERATORS = "generators.external-secrets.io/v1alpha1"
DB_ADMIN = "pbpadmin"          # the database admin the hub's Terraform creates on every cloud
# The outbox relay (Debezium) reads the database's change stream: the grant each cloud's managed PostgreSQL needs
# (hub runbooks, section 4).
REPLICATION_SQL = {"oci": f"ALTER ROLE {DB_ADMIN} WITH REPLICATION;", "aws": f"GRANT rds_replication TO {DB_ADMIN};",
                   "azure": f"ALTER ROLE {DB_ADMIN} WITH REPLICATION;", "gcp": f"ALTER USER {DB_ADMIN} WITH REPLICATION;"}
# Cluster add-ons, pinned: change a version only in a reviewed pull request. Versions read from each chart's
# Chart.yaml on 17 Dec 2026.
ADDON_CHARTS = {
    "aws-load-balancer-controller": ("https://aws.github.io/eks-charts", "aws-load-balancer-controller", "3.8.0"),
    "temporal": ("https://go.temporal.io/helm-charts", "temporal", "1.9.0"),
    "kube-prometheus-stack": ("https://prometheus-community.github.io/helm-charts", "kube-prometheus-stack", "96.5.0"),
    "tempo": ("https://grafana-community.github.io/helm-charts", "tempo", "3.2.2"),
    "loki": ("https://grafana.github.io/helm-charts", "loki", "7.7.0"),
    "promtail": ("https://grafana.github.io/helm-charts", "promtail", "6.17.1"),
    "otel-collector": ("https://open-telemetry.github.io/opentelemetry-helm-charts", "opentelemetry-collector", "0.185.0"),
    "argo-rollouts": ("https://argoproj.github.io/argo-helm", "argo-rollouts", "2.44.1"),
}
ADDON_KEYS = ["temporal", "o11yStack", "loadBalancerController"]
IN_CLUSTER = "https://kubernetes.default.svc"
SEMVER = re.compile(r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)")   # Helm chart versions: no leading zeros

# Partner role -> (vendors SBP-IH has an adapter for, the hub setting that picks simulator or sandbox,
#                  the modules that need the role; empty = always)
PARTNERS = {
    "core":   (["finastra-essence"], "ESSENCE_MODE", []),
    "kyc":    (["atfinity"], "ATFINITY_MODE", []),
    "cards":  (["thredd"], "THREDD_MODE", ["cards", "creditcards"]),
    "credit": (["to-be-chosen"], "CREDIT_MODE", ["creditcards"]),
}
# simulator: the hub's vendor simulator. sandbox: the partner's own sandbox (SBP-IH's sandbox connectors wait for
# the partners' API specifications). live: production connectors, not built yet.
TARGETS = ["simulator", "sandbox", "live"]

SECRET_WORDS = re.compile(r"PASSWORD|SECRET|TOKEN|CREDENTIAL|PRIVATE|JAAS|API_KEY|ENCRYPTION_KEY", re.I)
HEADER = ("# Generated by SBP Deployment Services from bank-profile.yaml, env.yaml and release.yaml.\n"
          "# Do not edit: change those files and run generator/generate.py.\n")


class ProfileError(Exception):
    pass


def load(path):
    try:
        with open(path) as f:
            data = yaml.safe_load(f)
    except FileNotFoundError:
        raise ProfileError(f"{path}: missing")
    if not isinstance(data, dict):
        raise ProfileError(f"{path}: expected a mapping")
    return data


def need(cond, where, msg):
    if not cond:
        raise ProfileError(f"{where}: {msg}")


def check_kind(doc, kind, where):
    need(doc.get("apiVersion") == API_VERSION, where, f"apiVersion must be {API_VERSION}")
    need(doc.get("kind") == kind, where, f"kind must be {kind}")


def validate_profile(p, where="bank-profile.yaml"):
    check_kind(p, "BankProfile", where)
    need(isinstance(p.get("bank"), str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{1,40}", p["bank"]), where,
         "bank must be lower-case letters, digits and hyphens (it names the repository sbp-env-<bank>)")
    need(isinstance(p.get("name"), str) and p["name"].strip(), where, "name is required")
    market = p.get("market")
    need(market in BUILT_MARKETS + UPCOMING_MARKETS, where,
         f"market must be one of {BUILT_MARKETS + UPCOMING_MARKETS}")
    need(isinstance(p.get("bankCode"), str) and re.fullmatch(r"\d{1,12}", p["bankCode"]), where,
         "bankCode must be a quoted string of digits (leading zeros matter)")
    mods = p.get("modules")
    need(isinstance(mods, list) and mods, where, "modules is required")
    unknown = [m for m in mods if m not in MODULES]
    need(not unknown, where, f"unknown modules {unknown}; SBP-IH has {MODULES}")
    need(len(set(mods)) == len(mods), where, "modules has duplicates")
    missing = [m for m in ALWAYS_ON if m not in mods]
    need(not missing, where, f"{missing} are always on in SBP-IH and must be listed")
    partners = p.get("partners") or {}
    need(isinstance(partners, dict), where, "partners must be a mapping")
    for role, (vendors, _, needed_by) in PARTNERS.items():
        used = not needed_by or any(m in mods for m in needed_by)
        if used:
            need(partners.get(role) in vendors, where, f"partners.{role} must be one of {vendors}")
    extra = [r for r in partners if r not in PARTNERS]
    need(not extra, where, f"unknown partner roles {extra}")
    o11y = p.get("o11y") or {}
    need(o11y.get("backend", "open-source") in ("open-source", "cloud-native"), where,
         "o11y.backend must be open-source or cloud-native")


def validate_env(e, name, profile, where):
    check_kind(e, "Environment", where)
    need(e.get("environment") == name, where, f"environment must be '{name}' (its folder name)")
    need(name in ENVIRONMENTS, where, f"environment must be one of {ENVIRONMENTS}")
    need(e.get("cloud") in CLOUDS, where, f"cloud must be one of {CLOUDS}")
    need(isinstance(e.get("region"), str) and e["region"], where, "region is required")
    need(e.get("size") in SIZES, where, f"size must be one of {SIZES}")
    target = e.get("partnerTargets")
    need(target in TARGETS, where, f"partnerTargets must be one of {TARGETS}")
    need(isinstance(e.get("registry"), str) and e["registry"], where, "registry is required (terraform output)")
    config = e.get("config") or {}
    need(isinstance(config, dict), where, "config must be a mapping")
    secret_like = sorted(k for k in config if SECRET_WORDS.search(k))
    need(not secret_like, where, f"config holds {secret_like}: secrets never enter Git; "
                                 "the cloud vault provides them through External Secrets")
    owned = sorted(k for k in config if k in ("PBP_MARKET", "PBP_BANK_CODE")
                   or k in [v[1] for v in PARTNERS.values()])
    need(not owned, where, f"config sets {owned}, which SBP-DS derives from the profile and partnerTargets")
    missing = [k for k in REQUIRED_CONFIG if not str(config.get(k) or "").strip()]
    need(not missing, where, f"config needs {missing} (from terraform output and the identity provider): "
                             "the chart's values for these are placeholders")
    cluster = e.get("cluster", name)
    need(isinstance(cluster, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,30}", cluster), where,
         "cluster must be lower-case letters, digits and hyphens")
    validate_cloud(e, name, profile, where)
    if "charts" in e:
        validate_charts(e["charts"], where)
    if name in PRODUCTION:
        need(target == "live", where, "production and DR use the partners' live services")
        need(e["size"] == "standard", where, "production and DR use size standard")
        need(len(set(e.get("approvers") or [])) >= 2, where,
             "production and DR need at least two named approvers (requester and approver differ)")
        need(profile["market"] in BUILT_MARKETS, where,
             f"market '{profile['market']}' is upcoming: it can run on simulators in dev and demo, not in production")
    need(target != "live", where,
         "live partner connectors are not built in SBP-IH yet; mark this environment 'planned: true' until they are")
    if profile["market"] in UPCOMING_MARKETS:
        need(target == "simulator", where, f"market '{profile['market']}' is upcoming: simulators only")
    validate_release_settings(e, name, where)
    validate_rollout(e, profile, where)


# The release workflow's push identity, per cloud: identifiers from the hub's Terraform, never credentials.
# OCI has no GitHub OIDC; its release workflow uses the repository secrets OCIR_USERNAME and OCIR_TOKEN.
CI_SETTINGS = {
    "aws": {"awsRoleArn": (re.compile(r"arn:aws:iam::\d{12}:role/[\w+=,.@/-]+"), "terraform output release_role_arn")},
    "azure": {"azureClientId": (GUID, "terraform output release_client_id"),
              "azureSubscriptionId": (GUID, "terraform output subscription_id")},
    "gcp": {"gcpWorkloadIdentityProvider": (
                re.compile(r"projects/\d+/locations/global/workloadIdentityPools/[a-z0-9-]+/providers/[a-z0-9-]+"),
                "terraform output release_workload_identity_provider"),
            "gcpServiceAccount": (re.compile(r"[a-z][a-z0-9-]{4,28}[a-z0-9]@[a-z0-9-]+\.iam\.gserviceaccount\.com"),
                                  "terraform output release_service_account")},
    "oci": {},
}
WEB_DEFAULTS = {"identityUrl": "http://localhost:8180", "grafanaUrl": "http://localhost:3001"}   # dev port-forwards


def validate_release_settings(e, name, where):
    """env.yaml's optional `ci` (who the release workflow pushes as) and `web` (addresses built into the web image)."""
    ci = e.get("ci") or {}
    need(isinstance(ci, dict), where, "ci must be a mapping")
    allowed = CI_SETTINGS[e["cloud"]]
    extra = sorted(set(ci) - set(allowed))
    need(not extra, where, f"unknown ci settings {extra} on {e['cloud']}"
                           + ("" if allowed else ": OCI uses the repository secrets OCIR_USERNAME and OCIR_TOKEN"))
    if ci:
        for k, (pattern, source) in allowed.items():
            need(isinstance(ci.get(k), str) and pattern.fullmatch(ci[k]), where, f"ci.{k} must be the {source}")
    web = e.get("web") or {}
    need(isinstance(web, dict) and not set(web) - set(WEB_DEFAULTS), where,
         f"web takes {sorted(WEB_DEFAULTS)}: the sign-in and Grafana addresses built into the web image")
    for k, v in web.items():
        need(isinstance(v, str) and re.fullmatch(r"https?://[^\s/]+(/[^\s]*)?", v), where, f"web.{k} must be a URL")
    if name in PRODUCTION:
        for k in WEB_DEFAULTS:
            need(str(web.get(k, "")).startswith("https://"), where,
                 f"production and DR need web.{k} on https (the default is a dev port-forward)")


# Progressive rollout (step 7): the hub services a release reaches step by step, the steps, and the checks.
ROLLOUT_SERVICES = ["bff", "orchestrator", "mapping-service", "ehi-responder", "essence-adapter", "thredd-adapter",
                    "atfinity-adapter", "credit-adapter", "recon-service", "web"]
SERVICE_MODULES = {"credit-adapter": ["creditcards"], "recon-service": ["recon"],
                   "thredd-adapter": ["cards", "creditcards"], "ehi-responder": ["cards", "creditcards"]}
ROLLOUT_DEFAULTS = {"steps": [20, 50], "pauseMinutes": 5, "maxErrorRatio": 0.02}
PROMETHEUS = "http://kube-prometheus-stack-prometheus.observability:9090"


def rollout_of(e):
    r = e.get("rollout")
    return None if not r else {**ROLLOUT_DEFAULTS, **r}


def validate_rollout(e, profile, where):
    r = e.get("rollout")
    if r is None:
        return
    need(isinstance(r, dict), where, "rollout must be a mapping")
    extra = sorted(set(r) - {"services", "steps", "pauseMinutes", "maxErrorRatio"})
    need(not extra, where, f"unknown rollout settings {extra}")
    svcs = r.get("services")
    need(isinstance(svcs, list) and svcs and len(set(svcs)) == len(svcs), where,
         "rollout.services must list the hub services to release step by step, each once")
    unknown = [x for x in svcs if x not in ROLLOUT_SERVICES]
    need(not unknown, where, f"rollout.services: unknown {unknown}; the hub's are {ROLLOUT_SERVICES}")
    off = [x for x in svcs if x in SERVICE_MODULES and not any(m in profile["modules"] for m in SERVICE_MODULES[x])]
    need(not off, where, f"rollout.services: {off} are not deployed for this bank's modules")
    steps = r.get("steps", ROLLOUT_DEFAULTS["steps"])
    need(isinstance(steps, list) and steps and all(isinstance(x, int) and 0 < x < 100 for x in steps)
         and steps == sorted(set(steps)), where, "rollout.steps must be rising percentages between 1 and 99, like [20, 50]")
    pause = r.get("pauseMinutes", ROLLOUT_DEFAULTS["pauseMinutes"])
    need(isinstance(pause, int) and 1 <= pause <= 60, where, "rollout.pauseMinutes must be 1 to 60")
    ratio = r.get("maxErrorRatio", ROLLOUT_DEFAULTS["maxErrorRatio"])
    need(isinstance(ratio, (int, float)) and 0 < ratio < 1, where, "rollout.maxErrorRatio must be between 0 and 1, like 0.02")
    need(addons_of(e, profile)["o11yStack"], where,
         "rollout needs the in-cluster observability stack (addons.o11yStack): its checks read the cluster's Prometheus")


def web_urls(e):
    return {**WEB_DEFAULTS, **(e.get("web") or {})}


def is_ipv4(v):
    try:
        return isinstance(v, str) and isinstance(ipaddress.ip_address(v), ipaddress.IPv4Address)
    except ValueError:
        return False


def is_cidr(v):
    try:
        return isinstance(v, str) and "/" in v and bool(ipaddress.ip_network(v, strict=False))
    except ValueError:
        return False


def addons_of(e, profile):
    """Which cluster add-ons SBP-DS deploys for this environment's cluster. Defaults: Temporal on; the in-cluster
    observability stack with the open-source O11y backend; the Load Balancer Controller on AWS."""
    given = e.get("addons") or {}
    return {"temporal": given.get("temporal", True),
            "o11yStack": given.get("o11yStack", (profile.get("o11y") or {}).get("backend", "open-source") == "open-source"),
            "loadBalancerController": given.get("loadBalancerController", e.get("cloud") == "aws")}


def validate_cloud(e, name, profile, where):
    cloud = e["cloud"]
    given = e.get("addons") or {}
    need(isinstance(given, dict) and all(k in ADDON_KEYS and isinstance(v, bool) for k, v in given.items()), where,
         f"addons takes {ADDON_KEYS}, each true or false")
    need(not given.get("loadBalancerController") or cloud == "aws", where, "addons.loadBalancerController is for AWS")
    cards = any(m in CARD_MODULES for m in profile["modules"])
    for other in ("oci", "aws", "azure", "gcp"):
        need(other == cloud or other not in e, where, f"an '{other}' block on a {cloud} environment")
    ranges = e.get("ehiSourceRanges")
    if ranges is not None:
        need(cloud not in ("azure", "gcp"), where, "on Azure (Application Gateway) and Google Cloud (Cloud Armor), "
                                                   "Terraform restricts the card entry; leave ehiSourceRanges out")
        need(isinstance(ranges, list) and ranges and all(is_cidr(r) for r in ranges), where,
             "ehiSourceRanges must be a list of CIDRs (the card processor's egress ranges)")
    if cloud == "oci":
        need(isinstance((e.get("secrets") or {}).get("vaultId"), str), where,
             "secrets.vaultId (the OCI Vault OCID) is required on OCI")
        o = e.get("oci") or {}
        need(isinstance(o.get("connectHarnessId"), str) and o["connectHarnessId"].startswith("ocid1.connectharness."), where,
             "oci.connectHarnessId must be the Streaming Connect configuration's OCID (terraform output connect_harness_id)")
        extra = sorted(set(o) - {"connectHarnessId"})
        need(not extra, where, f"unknown oci settings {extra}")
    if cloud in ("aws", "azure", "gcp"):
        need(e.get("cluster", name) == name, where,
             f"on {cloud}, a cluster holds one environment and is named after it: the hub's Terraform builds one "
             "cluster per environment, and the secrets operator may read only pbp-<env>-* secrets")
    if cloud == "aws":
        a = e.get("aws") or {}
        need(isinstance(a.get("webHost"), str) and HOSTNAME.fullmatch(a["webHost"]), where,
             "aws.webHost must be the web app's host name")
        need(str(a.get("webCertificateArn", "")).startswith("arn:aws:acm:"), where,
             "aws.webCertificateArn must be an ACM certificate ARN")
        need(str(a.get("wafAclArn", "")).startswith("arn:aws:wafv2:"), where,
             "aws.wafAclArn must be a WAF web ACL ARN (terraform output waf_acl_arn)")
        if cards:
            need(str(a.get("ehiCertificateArn", "")).startswith("arn:aws:acm:"), where,
                 "with a card module, aws.ehiCertificateArn (the card entry's ACM certificate) is required")
            need(ranges, where, "with a card module on AWS, ehiSourceRanges is required: only the card processor's "
                                "ranges may reach the card entry")
        if addons_of(e, profile)["loadBalancerController"]:
            need(isinstance(a.get("clusterName"), str) and a["clusterName"], where,
                 "aws.clusterName is required for the Load Balancer Controller (terraform output cluster_name)")
            need(isinstance(a.get("vpcId"), str) and a["vpcId"].startswith("vpc-"), where,
                 "aws.vpcId is required for the Load Balancer Controller (terraform output vpc_id)")
        extra = sorted(set(a) - {"webHost", "webCertificateArn", "ehiCertificateArn", "wafAclArn", "clusterName", "vpcId"})
        need(not extra, where, f"unknown aws settings {extra}")
    if cloud == "azure":
        z = e.get("azure") or {}
        for k in ("webPrivateIp", "ehiPrivateIp"):
            need(is_ipv4(z.get(k)), where, f"azure.{k} must be an IPv4 address (terraform var {k[:3]}_private_ip)")
        for k in ("tenantId", "externalSecretsClientId"):
            need(isinstance(z.get(k), str) and GUID.fullmatch(z[k]), where,
                 f"azure.{k} must be a GUID (terraform output {'tenant_id' if k == 'tenantId' else 'external_secrets_client_id'})")
        need(isinstance(z.get("keyVaultUri"), str) and re.fullmatch(r"https://[a-z0-9-]+\.vault\.azure\.net/?", z["keyVaultUri"]),
             where, "azure.keyVaultUri must be the vault's https://<name>.vault.azure.net/ (terraform output key_vault_uri)")
        extra = sorted(set(z) - {"webPrivateIp", "ehiPrivateIp", "tenantId", "externalSecretsClientId", "keyVaultUri"})
        need(not extra, where, f"unknown azure settings {extra}")
    if cloud == "gcp":
        c = e.get("gcp") or {}
        hosts = ["webHost"] + (["ehiHost"] if cards else [])
        for k in hosts:
            need(isinstance(c.get(k), str) and HOSTNAME.fullmatch(c[k]), where,
                 f"gcp.{k} must be a host name" + (" (with a card module: the card entry's host)" if k == "ehiHost" else ""))
        for k, out in (("staticIpName", "web_ip_name"), ("certificateName", "certificate_name"),
                       ("securityPolicy", "security_policy_name"), ("sslPolicy", "ssl_policy_name"),
                       ("clusterName", "cluster_name")):
            need(isinstance(c.get(k), str) and GCP_NAME.fullmatch(c[k]), where, f"gcp.{k} must be a name (terraform output {out})")
        need(isinstance(c.get("projectId"), str) and re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", c["projectId"]), where,
             "gcp.projectId must be the project ID (terraform output project_id)")
        need(isinstance(c.get("externalSecretsServiceAccount"), str)
             and c["externalSecretsServiceAccount"].endswith(".iam.gserviceaccount.com"), where,
             "gcp.externalSecretsServiceAccount must be the service account e-mail (terraform output external_secrets_service_account)")
        extra = sorted(set(c) - {"webHost", "ehiHost", "staticIpName", "certificateName", "securityPolicy", "sslPolicy",
                                 "projectId", "clusterName", "externalSecretsServiceAccount"})
        need(not extra, where, f"unknown gcp settings {extra}")


def validate_release(r, profile, where):
    check_kind(r, "Release", where)
    need(isinstance(r.get("release"), str) and SEMVER.fullmatch(r["release"]), where,
         "release must be a quoted version like \"2026.12.1\" (no leading zeros): it is the hub chart's version")
    ih = (r.get("products") or {}).get("sbp-ih")
    need(isinstance(ih, dict), where, "products.sbp-ih is required")
    need(isinstance(ih.get("commit"), str) and re.fullmatch(r"[0-9a-f]{7,40}", ih["commit"]), where,
         "products.sbp-ih.commit must be the git SHA the images were built from (their tag)")
    built = ih.get("builtFor") or {}
    need(built.get("market") == profile["market"], where,
         f"images built for market '{built.get('market')}', bank is '{profile['market']}': "
         "a build carries exactly one market's rules")
    need(sorted(built.get("modules") or []) == sorted(profile["modules"]), where,
         "images built for different modules than the profile lists; the chart's modules must match the build")


def size_overrides(size, hub_values_demo):
    if size == "small":
        return {k: dict(v) for k, v in hub_values_demo["services"].items()}
    return {}


def service_sizes(size, hub_values, hub_values_demo):
    """Each hub service's min, max and CPU target for this size: the chart's defaults, then the demo sizing if small."""
    out = {k: dict(v) for k, v in (hub_values.get("services") or {}).items()}
    if size == "small":
        for k, v in (hub_values_demo.get("services") or {}).items():
            out.setdefault(k, {}).update(v)
    return out


def ih_values(profile, env, release, hub_values_demo, hub_values=None):
    target = env["partnerTargets"]
    config = {"PBP_MARKET": profile["market"], "PBP_BANK_CODE": profile["bankCode"]}
    for role, (_, setting, needed_by) in PARTNERS.items():
        if not needed_by or any(m in profile["modules"] for m in needed_by):
            config[setting] = target
    config.update({k: str(v) for k, v in (env.get("config") or {}).items()})
    services = size_overrides(env["size"], hub_values_demo)
    r = rollout_of(env)
    if r:
        # Argo Rollouts scales these: the chart's autoscaler would fight it, so SBP-DS makes one for the Rollout.
        sizes = service_sizes(env["size"], hub_values or default_hub_values(), hub_values_demo)
        for svc in r["services"]:
            services.setdefault(svc, {})
            services[svc]["max"] = sizes.get(svc, {}).get("min", 1)
    services.setdefault("vendor-simulator", {})
    services["vendor-simulator"]["enabled"] = target == "simulator"
    externals = {"enabled": True, "secretStore": SECRET_STORES[env["cloud"]]}
    if env["cloud"] == "oci":
        externals["vaultId"] = env["secrets"]["vaultId"]
    values = {
        "cloud": env["cloud"],
        "env": env["environment"],
        "image": {"registry": env["registry"], "tag": release["products"]["sbp-ih"]["commit"]},
        "modules": [m for m in MODULES if m in profile["modules"]],
        "config": dict(sorted(config.items())),
        "services": services,
        "externalSecrets": externals,
    }
    if env["cloud"] == "oci":
        values["connect"] = {"ociConnectHarnessId": env["oci"]["connectHarnessId"]}
    if env["cloud"] == "aws":
        values["aws"] = {k: v for k, v in env["aws"].items()
                         if k in ("webHost", "webCertificateArn", "ehiCertificateArn", "wafAclArn")}
    if env["cloud"] == "azure":
        values["azure"] = {k: env["azure"][k] for k in ("webPrivateIp", "ehiPrivateIp")}
    if env["cloud"] == "gcp":
        values["gcp"] = {k: v for k, v in env["gcp"].items()
                         if k in ("webHost", "ehiHost", "staticIpName", "certificateName", "securityPolicy", "sslPolicy")}
    if env.get("ehiSourceRanges"):
        values["ehiLoadBalancer"] = {"sourceRanges": list(env["ehiSourceRanges"])}
    return values


def o11y_values(profile, env):
    native = (profile.get("o11y") or {}).get("backend") == "cloud-native"
    return {"observability": {
        "enabled": True,
        "ociApm": {"enabled": native and env["cloud"] == "oci"},
        "googleManagedPrometheus": {"enabled": native and env["cloud"] == "gcp"},
    }}


def validate_settings(st, where="sbp-ds.yaml"):
    check_kind(st, "DeploymentSettings", where)
    repo = st.get("envRepo") or {}
    need(isinstance(repo.get("url"), str) and repo["url"].startswith("https://"), where,
         "envRepo.url must be the https address of this repository")
    need(isinstance(repo.get("revision"), str) and repo["revision"], where, "envRepo.revision is required (a branch)")
    path = repo.get("path", ".")
    need(isinstance(path, str) and not path.startswith("/") and ".." not in path.split("/"), where,
         "envRepo.path must be relative, inside the repository")
    validate_charts(st.get("charts"), where)


def validate_charts(charts, where):
    charts = charts or {}
    need(isinstance(charts.get("url"), str) and charts["url"], where,
         "charts.url is required: the registry holding the hub's packaged chart")
    need(isinstance(charts.get("oci"), bool), where, "charts.oci must be true (an OCI registry) or false")
    if charts["oci"]:
        need("://" not in charts["url"], where, "with charts.oci, give charts.url without a scheme (Argo CD's form)")
    else:
        need(charts["url"].startswith(("https://", "http://")), where, "charts.url must be an http(s) Helm repository")


def env_charts(settings, env):
    """The chart registry this environment pulls from: its own (charts in env.yaml) or the bank's."""
    return env.get("charts") or settings["charts"]


def env_cluster(env):
    return env.get("cluster") or env["environment"]


def in_repo(settings, *parts):
    """A path inside the environments repository, as Argo CD sees it."""
    base = (settings["envRepo"].get("path") or ".").strip("/")
    return "/".join(([] if base in ("", ".") else [base]) + list(parts))


def labels(profile, **more):
    return {"app.kubernetes.io/part-of": "sbp", "sbp.sutherland/bank": profile["bank"], **more}


def argocd_application(profile, settings, env, release):
    name = env["environment"]
    gen = in_repo(settings, "environments", name, "generated")
    value_files = ([] if env["cloud"] == "oci" else [f"values-{env['cloud']}.yaml"]) + [
        f"$env/{gen}/sbp-ih-values.yaml", f"$env/{gen}/sbp-o11y-values.yaml"]
    return {
        "apiVersion": "argoproj.io/v1alpha1",
        "kind": "Application",
        "metadata": {
            "name": f"{profile['bank']}-{name}-sbp-ih",
            "namespace": "argocd",
            "labels": labels(profile, **{"sbp.sutherland/environment": name, "sbp.sutherland/product": "sbp-ih"}),
            "annotations": {"sbp.sutherland/release": release["release"],
                            "sbp.sutherland/sbp-ih-commit": release["products"]["sbp-ih"]["commit"]},
        },
        "spec": {
            "project": f"sbp-{profile['bank']}-{env_cluster(env)}",
            "destination": {"server": IN_CLUSTER, "namespace": env_namespace(env)},
            "sources": [
                {"repoURL": env_charts(settings, env)["url"], "chart": "pbp", "targetRevision": release["release"],
                 "helm": {"releaseName": f"pbp-{name}", "valueFiles": value_files}},
                {"repoURL": settings["envRepo"]["url"], "targetRevision": settings["envRepo"]["revision"],
                 "ref": "env"},
            ],
            "syncPolicy": {
                "automated": {"prune": True, "selfHeal": True},
                "syncOptions": ["CreateNamespace=true", "ServerSideApply=true"]
                + (["RespectIgnoreDifferences=true"] if rollout_of(env) else []),
                "retry": {"limit": 5, "backoff": {"duration": "30s", "factor": 2, "maxDuration": "10m"}},
            },
            # Argo Rollouts scales the hub's Deployments down as their Rollouts take over: Git does not own replicas.
            **({"ignoreDifferences": [{"group": "apps", "kind": "Deployment", "jsonPointers": ["/spec/replicas"]}]}
               if rollout_of(env) else {}),
        },
    }


def rollouts_app(profile, settings, env):
    """The Argo CD Application for one environment's Rollouts, after the hub's own (sync wave 1)."""
    name = env["environment"]
    return {
        "apiVersion": "argoproj.io/v1alpha1", "kind": "Application",
        "metadata": {"name": f"{profile['bank']}-{name}-rollouts", "namespace": "argocd",
                     "labels": labels(profile, **{"sbp.sutherland/environment": name, "sbp.sutherland/product": "rollouts"}),
                     "annotations": {"argocd.argoproj.io/sync-wave": "1"}},
        "spec": {
            "project": f"sbp-{profile['bank']}-{env_cluster(env)}",
            "destination": {"server": IN_CLUSTER, "namespace": env_namespace(env)},
            "source": {"repoURL": settings["envRepo"]["url"], "targetRevision": settings["envRepo"]["revision"],
                       "path": in_repo(settings, "argocd", "clusters", env_cluster(env), "rollouts", name)},
            "syncPolicy": {"automated": {"prune": True, "selfHeal": True}, "syncOptions": ["ServerSideApply=true"]},
        },
    }


def rollout_manifests(profile, env, hub_values, hub_values_demo):
    """Rollouts that take over the hub's Deployments (workloadRef) and release them step by step, the checks between
    steps (the service's error ratio in this namespace, and the journeys' SLO burn), and autoscalers for the Rollouts.
    A failed check aborts the Rollout: Argo Rollouts goes back to the stable version by itself."""
    r = rollout_of(env)
    ns = env_namespace(env)
    sizes = service_sizes(env["size"], hub_values, hub_values_demo)
    meta = lambda name: {"name": name, "namespace": ns, "labels": labels(profile, **{"sbp.sutherland/environment": env["environment"]})}
    steps = []
    for w in r["steps"]:
        steps += [{"setWeight": w}, {"pause": {"duration": f"{r['pauseMinutes']}m"}}]
    errors = ('(sum(rate(http_server_requests_seconds_count{namespace="%s",application="{{args.service}}",status=~"5.."}[2m]))'
              ' / clamp_min(sum(rate(http_server_requests_seconds_count{namespace="%s",application="{{args.service}}"}[2m])), 0.000001))'
              ' or vector(0)') % (ns, ns)
    # 14.4 times the 0.5% error budget: the hub's fast-burn alert (slo-rules.yml). NaN (no traffic) is dropped.
    burn = "max(slo:error_ratio:rate5m >= 0) or vector(0)"
    docs = [{
        "apiVersion": "argoproj.io/v1alpha1", "kind": "AnalysisTemplate", "metadata": meta("sbp-canary"),
        "spec": {"args": [{"name": "service"}], "metrics": [
            {"name": "http-error-ratio", "interval": "1m", "failureLimit": 1,
             "successCondition": f"result[0] < {r['maxErrorRatio']}", "provider": {"prometheus": {"address": PROMETHEUS, "query": errors}}},
            {"name": "journey-slo-fast-burn", "interval": "1m", "failureLimit": 1,
             "successCondition": "result[0] < 0.072", "provider": {"prometheus": {"address": PROMETHEUS, "query": burn}}},
        ]},
    }]
    for svc in r["services"]:
        size = sizes.get(svc, {})
        lo, hi = int(size.get("min", 1)), int(size.get("max", size.get("min", 1)))
        docs.append({
            "apiVersion": "argoproj.io/v1alpha1", "kind": "Rollout", "metadata": meta(svc),
            "spec": {"replicas": lo, "revisionHistoryLimit": 3,
                     "selector": {"matchLabels": {"app.kubernetes.io/name": svc}},
                     "workloadRef": {"apiVersion": "apps/v1", "kind": "Deployment", "name": svc, "scaleDown": "progressively"},
                     "strategy": {"canary": {"steps": steps, "analysis": {
                         "templates": [{"templateName": "sbp-canary"}], "startingStep": 1,
                         "args": [{"name": "service", "value": svc}]}}}},
        })
        if hi > lo:
            docs.append({
                "apiVersion": "autoscaling/v2", "kind": "HorizontalPodAutoscaler", "metadata": meta(f"{svc}-rollout"),
                "spec": {"scaleTargetRef": {"apiVersion": "argoproj.io/v1alpha1", "kind": "Rollout", "name": svc},
                         "minReplicas": lo, "maxReplicas": hi,
                         "metrics": [{"type": "Resource", "resource": {"name": "cpu", "target": {
                             "type": "Utilization", "averageUtilization": int(size.get("scaleCpu", 70))}}}]},
            })
    return docs


def env_namespace(env):
    return env.get("namespace") or f"pbp-{env['environment']}"


def argocd_projects(profile, settings, cluster, envs):
    bank = profile["bank"]
    return [
        {"apiVersion": "argoproj.io/v1alpha1", "kind": "AppProject",
         "metadata": {"name": f"sbp-{bank}-{cluster}", "namespace": "argocd", "labels": labels(profile)},
         "spec": {
             "description": f"SBP for {profile['name']}, cluster {cluster}: the hub chart, from this bank's "
                            "repositories only",
             "sourceRepos": sorted({env_charts(settings, envs[0])["url"], settings["envRepo"]["url"]}),
             "destinations": [{"server": IN_CLUSTER, "namespace": env_namespace(e)} for e in envs],
             "clusterResourceWhitelist": [{"group": "", "kind": "Namespace"}],
             "orphanedResources": {"warn": True},
         }},
        {"apiVersion": "argoproj.io/v1alpha1", "kind": "AppProject",
         "metadata": {"name": f"sbp-{bank}-{cluster}-root", "namespace": "argocd", "labels": labels(profile)},
         "spec": {
             "description": f"SBP for {profile['name']}, cluster {cluster}: Argo CD's own objects, from the "
                            "environments repository",
             "sourceRepos": [settings["envRepo"]["url"]],
             "destinations": [{"server": IN_CLUSTER, "namespace": "argocd"}],
             "clusterResourceWhitelist": [],
             "namespaceResourceWhitelist": [{"group": "argoproj.io", "kind": "Application"},
                                            {"group": "argoproj.io", "kind": "AppProject"}],
         }},
    ]


def argocd_root(profile, settings, cluster):
    bank = profile["bank"]
    return {
        "apiVersion": "argoproj.io/v1alpha1", "kind": "Application",
        "metadata": {"name": f"{bank}-{cluster}-root", "namespace": "argocd", "labels": labels(profile)},
        "spec": {
            "project": f"sbp-{bank}-{cluster}-root",
            "destination": {"server": IN_CLUSTER, "namespace": "argocd"},
            "source": {"repoURL": settings["envRepo"]["url"], "targetRevision": settings["envRepo"]["revision"],
                       "path": in_repo(settings, "argocd", "clusters", cluster, "apps")},
            "syncPolicy": {"automated": {"prune": True, "selfHeal": True}},
        },
    }


def cluster_store(cloud, env):
    """The ClusterSecretStore through which the cluster reads its cloud vault, with no key in the cluster."""
    if cloud == "oci":
        # Instance principal: the hub's infra/terraform/oci lets the worker nodes' dynamic group read the vault.
        # Moving to workload identity (only the operator's service account) needs a hub Terraform change.
        provider = {"oracle": {"vault": env["secrets"]["vaultId"], "region": env["region"],
                               "principalType": "InstancePrincipal"}}
    elif cloud == "aws":
        # EKS Pod Identity: the hub's Terraform associates the operator's service account with a role that reads
        # pbp-<env>-* secrets. No auth block: the operator uses that role.
        provider = {"aws": {"service": "SecretsManager", "region": env["region"]}}
    elif cloud == "azure":
        z = env["azure"]
        provider = {"azurekv": {"authType": "WorkloadIdentity", "vaultUrl": z["keyVaultUri"],
                                "tenantId": z["tenantId"], "serviceAccountRef": dict(ESO)}}
    else:
        # GKE Workload Identity: the operator's Kubernetes service account acts as the Google service account the
        # hub's Terraform gives Secret Manager access (pbp-<env>-* secrets, one by one).
        provider = {"gcpsm": {"projectID": env["gcp"]["projectId"], "auth": gke_identity(env)}}
    return {"apiVersion": "external-secrets.io/v1", "kind": "ClusterSecretStore",
            "metadata": {"name": SECRET_STORES[cloud]}, "spec": {"provider": provider}}


def gke_identity(env):
    c = env["gcp"]
    return {"workloadIdentity": {"clusterLocation": env["region"], "clusterName": c["clusterName"],
                                 "clusterProjectID": c["projectId"], "serviceAccountRef": dict(ESO)}}


def registry_host(url):
    return url.split("/", 1)[0]


def cluster_bootstrap(profile, settings, cluster, envs):
    cloud, env = envs[0]["cloud"], envs[0]
    store = cluster_store(cloud, env)
    store["metadata"]["labels"] = labels(profile)
    owner = settings["envRepo"]["url"].rstrip("/").rsplit("/", 1)[0]     # credentials for every repository of that owner
    prefix = f"pbp-{cluster}-sbp"

    def from_vault(name, kind, data, keys):
        return {"apiVersion": "external-secrets.io/v1", "kind": "ExternalSecret",
                "metadata": {"name": name, "namespace": "argocd", "labels": labels(profile)},
                "spec": {"refreshInterval": "1h",
                         "secretStoreRef": {"kind": "ClusterSecretStore", "name": SECRET_STORES[cloud]},
                         "target": {"name": name, "template": {
                             "metadata": {"labels": {"argocd.argoproj.io/secret-type": kind}}, "data": data}},
                         "data": [{"secretKey": k, "remoteRef": {"key": v}} for k, v in keys.items()]}}

    def from_generator(name, data, gen_kind, gen_name, refresh):
        return {"apiVersion": "external-secrets.io/v1", "kind": "ExternalSecret",
                "metadata": {"name": name, "namespace": "argocd", "labels": labels(profile)},
                "spec": {"refreshInterval": refresh,
                         "target": {"name": name, "template": {
                             "metadata": {"labels": {"argocd.argoproj.io/secret-type": "repository"}}, "data": data}},
                         "dataFrom": [{"sourceRef": {"generatorRef": {
                             "apiVersion": GENERATORS, "kind": gen_kind, "name": gen_name}}}]}}

    docs = [store, from_vault("sbp-git-credentials", "repo-creds",
                              {"type": "git", "url": owner, "username": "sbp-ds", "password": "{{ .token }}"},
                              {"token": f"{prefix}-git-read-token"})]
    charts = env_charts(settings, env)
    if charts["oci"]:
        repo_data = {"type": "helm", "name": "sbp-charts", "url": charts["url"], "enableOCI": "true",
                     "username": "{{ .username }}", "password": "{{ .password }}"}
        host = registry_host(charts["url"])
        if cloud == "aws" and ".dkr.ecr." in host:
            # Short-lived ECR tokens minted with the operator's Pod Identity role (ECR tokens last 12 hours).
            docs += [{"apiVersion": GENERATORS, "kind": "ECRAuthorizationToken",
                      "metadata": {"name": "sbp-ecr-token", "namespace": "argocd", "labels": labels(profile)},
                      "spec": {"region": host.split(".")[3]}},
                     from_generator("sbp-chart-credentials", repo_data, "ECRAuthorizationToken", "sbp-ecr-token", "6h")]
        elif cloud == "azure" and host.endswith(".azurecr.io"):
            # Short-lived ACR tokens through the operator's workload identity (AcrPull, hub Terraform).
            docs += [{"apiVersion": GENERATORS, "kind": "ACRAccessToken",
                      "metadata": {"name": "sbp-acr-token", "namespace": "argocd", "labels": labels(profile)},
                      "spec": {"registry": host, "tenantId": env["azure"]["tenantId"],
                               "auth": {"workloadIdentity": {"serviceAccountRef": dict(ESO)}}}},
                     from_generator("sbp-chart-credentials", repo_data, "ACRAccessToken", "sbp-acr-token", "1h")]
        elif cloud == "gcp" and host.endswith("-docker.pkg.dev"):
            # Short-lived Artifact Registry tokens through the operator's Workload Identity (reader, hub Terraform).
            docs += [{"apiVersion": GENERATORS, "kind": "GCRAccessToken",
                      "metadata": {"name": "sbp-gar-token", "namespace": "argocd", "labels": labels(profile)},
                      "spec": {"projectID": env["gcp"]["projectId"], "auth": gke_identity(env)}},
                     from_generator("sbp-chart-credentials", repo_data, "GCRAccessToken", "sbp-gar-token", "30m")]
        else:
            docs.append(from_vault("sbp-chart-credentials", "repository", repo_data,
                                   {"username": f"{prefix}-registry-username", "password": f"{prefix}-registry-token"}))
    return docs


def eso_values(cloud, env):
    """Helm values for the External Secrets operator in this cluster."""
    if cloud == "azure":
        z = env["azure"]
        return {"serviceAccount": {"name": ESO["name"], "annotations": {
                    "azure.workload.identity/client-id": z["externalSecretsClientId"],
                    "azure.workload.identity/tenant-id": z["tenantId"]}},
                "podLabels": {"azure.workload.identity/use": "true"}}
    if cloud == "gcp":
        return {"serviceAccount": {"name": ESO["name"], "annotations": {
                    "iam.gke.io/gcp-service-account": env["gcp"]["externalSecretsServiceAccount"]}}}
    # OCI: instance principal; AWS: Pod Identity association on this service account, from the hub's Terraform.
    return {"serviceAccount": {"name": ESO["name"]}}


def helm_app(profile, cluster, name, namespace, values, wave, release=None):
    repo, chart, version = ADDON_CHARTS[name]
    return {
        "apiVersion": "argoproj.io/v1alpha1", "kind": "Application",
        "metadata": {"name": f"{profile['bank']}-{cluster}-{name}", "namespace": "argocd",
                     "labels": labels(profile, **{"sbp.sutherland/addon": name}),
                     "annotations": {"argocd.argoproj.io/sync-wave": str(wave)}},
        "spec": {
            "project": f"sbp-{profile['bank']}-{cluster}-platform",
            "destination": {"server": IN_CLUSTER, "namespace": namespace},
            "source": {"repoURL": repo, "chart": chart, "targetRevision": version,
                       "helm": {"releaseName": release or name, "valuesObject": values}},
            "syncPolicy": {"automated": {"prune": True, "selfHeal": True},
                           "syncOptions": ["CreateNamespace=true", "ServerSideApply=true"],
                           "retry": {"limit": 10, "backoff": {"duration": "30s", "factor": 2, "maxDuration": "10m"}}},
        },
    }


def temporal_values(primary, envs):
    def store(db, conns):
        return {"sql": {"createDatabase": True, "manageSchema": True, "defaultDb": "postgres",
                        "pluginName": "postgres12", "driverName": "postgres12", "databaseName": db,
                        "connectAddr": f"{primary['config']['DB_HOST']}:5432", "connectProtocol": "tcp",
                        "user": DB_ADMIN, "existingSecret": f"db-{primary['environment']}", "secretKey": "password",
                        "maxConns": conns, "maxIdleConns": conns, "maxConnLifetime": "1h",
                        "tls": {"enabled": True, "enableHostVerification": False}}}
    return {"server": {"config": {
        "persistence": {"defaultStore": "default", "visibilityStore": "visibility", "numHistoryShards": 512,
                        "datastores": {"default": store("temporal", 20), "visibility": store("temporal_visibility", 10)}},
        "namespaces": {"create": True,
                       "namespace": [{"name": f"pbp-{e['environment']}", "retention": "7d"} for e in envs]}}}}


def o11y_stack(profile, cluster, otel_config):
    kps = {"prometheus": {"prometheusSpec": {"podMonitorSelectorNilUsesHelmValues": False,
                                             "ruleSelectorNilUsesHelmValues": False,
                                             "serviceMonitorSelectorNilUsesHelmValues": False}},
           "grafana": {"sidecar": {"dashboards": {"enabled": True, "label": "grafana_dashboard", "searchNamespace": "ALL"}},
                       "additionalDataSources": [
                           {"name": "Tempo", "uid": "tempo", "type": "tempo", "url": "http://tempo.observability:3200"},
                           {"name": "Loki", "uid": "loki", "type": "loki", "url": "http://loki.observability:3100"}]}}
    loki = {"deploymentMode": "SingleBinary",
            "loki": {"auth_enabled": False, "commonConfig": {"replication_factor": 1}, "storage": {"type": "filesystem"},
                     "schemaConfig": {"configs": [{"from": "2024-01-01", "store": "tsdb", "object_store": "filesystem",
                                                   "schema": "v13", "index": {"prefix": "loki_index_", "period": "24h"}}]}},
            "singleBinary": {"replicas": 1}, "read": {"replicas": 0}, "write": {"replicas": 0},
            "backend": {"replicas": 0}, "chunksCache": {"enabled": False}, "resultsCache": {"enabled": False}}
    promtail = {"config": {"clients": [{"url": "http://loki.observability:3100/loki/api/v1/push"}]}}
    # The hub's own collector configuration: card and personal data removed, failed and slow traces kept.
    otel = {"mode": "deployment", "fullnameOverride": "otel-collector",
            "image": {"repository": "otel/opentelemetry-collector-contrib"}, "config": otel_config}
    return [helm_app(profile, cluster, "kube-prometheus-stack", "observability", kps, -2),
            helm_app(profile, cluster, "tempo", "observability", {}, -1),
            helm_app(profile, cluster, "loki", "observability", loki, -1),
            helm_app(profile, cluster, "promtail", "observability", promtail, -1),
            helm_app(profile, cluster, "otel-collector", "observability", otel, -1)]


def db_setup_script(cloud):
    """Idempotent: create the services' database where the cloud did not (OCI), give the admin replication for the
    outbox relay, and print wal_level (it must be logical)."""
    return ("set -eu\n"
            "psql \"host=$DB_HOST user=" + DB_ADMIN + " dbname=postgres sslmode=require\" -v ON_ERROR_STOP=1 <<'SQL'\n"
            "SELECT 'CREATE DATABASE pbp' WHERE NOT EXISTS (SELECT FROM pg_database WHERE datname = 'pbp')\\gexec\n"
            + REPLICATION_SQL[cloud] + "\n"
            "SHOW wal_level;\n"
            "SQL\n")


def vault_secret(profile, cloud, name, namespace, secret_type, data, keys, wave="0"):
    return {"apiVersion": "external-secrets.io/v1", "kind": "ExternalSecret",
            "metadata": {"name": name, "namespace": namespace, "labels": labels(profile),
                         "annotations": {"argocd.argoproj.io/sync-wave": wave}},
            "spec": {"refreshInterval": "1h",
                     "secretStoreRef": {"kind": "ClusterSecretStore", "name": SECRET_STORES[cloud]},
                     "target": {"name": name, **({"template": {"type": secret_type, "data": data}} if secret_type else {})},
                     "data": [{"secretKey": k, "remoteRef": {"key": v}} for k, v in keys.items()]}}


def platform_setup(profile, cluster, envs, with_db):
    """Raw manifests (argocd/clusters/<cluster>/platform/), deployed by the cluster's platform-setup Application:
    - with Temporal: per environment, the database admin password from the vault and a job that creates the services'
      database where needed and gives the admin replication for the outbox relay. Temporal keeps its own databases on
      the cluster's first environment's database server (first by name), with a namespace per environment.
    - on OCI: per environment, the `ocir` image pull secret and, with a card module, the card entry's `ehi-tls`
      certificate, both from the vault, in the environment's namespace."""
    cloud = envs[0]["cloud"]
    cards = any(m in CARD_MODULES for m in profile["modules"])
    docs = []
    for e in envs:
        name = e["environment"]
        if with_db:
            docs.append(vault_secret(profile, cloud, f"db-{name}", "temporal", None, None,
                                     {"password": f"pbp-{name}-db-password"}))
            docs.append({"apiVersion": "batch/v1", "kind": "Job",
                         "metadata": {"name": f"db-setup-{name}", "namespace": "temporal", "labels": labels(profile),
                                      "annotations": {"argocd.argoproj.io/hook": "Sync",
                                                      "argocd.argoproj.io/hook-delete-policy": "BeforeHookCreation",
                                                      "argocd.argoproj.io/sync-wave": "1"}},
                         "spec": {"backoffLimit": 10, "ttlSecondsAfterFinished": 86400, "template": {"spec": {
                             "restartPolicy": "OnFailure",
                             "containers": [{"name": "psql", "image": "postgres:16-alpine",
                                             "env": [{"name": "PGPASSWORD", "valueFrom": {"secretKeyRef": {
                                                         "name": f"db-{name}", "key": "password"}}},
                                                     {"name": "DB_HOST", "value": e["config"]["DB_HOST"]}],
                                             "command": ["sh", "-c", db_setup_script(cloud)]}]}}}})
        if cloud == "oci":
            ns = env_namespace(e)
            host = registry_host(e["registry"])
            docs.append({"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": ns, "labels": labels(profile)}})
            auth = ('{"auths":{"' + host + '":{"username":"{{ .username }}","password":"{{ .password }}",'
                    '"auth":"{{ printf "%s:%s" .username .password | b64enc }}"}}}')
            docs.append(vault_secret(profile, cloud, "ocir", ns, "kubernetes.io/dockerconfigjson",
                                     {".dockerconfigjson": auth},
                                     {"username": f"pbp-{cluster}-sbp-registry-username",
                                      "password": f"pbp-{cluster}-sbp-registry-token"}))
            if cards:
                docs.append(vault_secret(profile, cloud, "ehi-tls", ns, "kubernetes.io/tls",
                                         {"tls.crt": "{{ .crt }}", "tls.key": "{{ .key }}"},
                                         {"crt": f"pbp-{name}-ehi-tls-crt", "key": f"pbp-{name}-ehi-tls-key"}))
    return docs


def platform_app(profile, settings, cluster):
    return {
        "apiVersion": "argoproj.io/v1alpha1", "kind": "Application",
        "metadata": {"name": f"{profile['bank']}-{cluster}-platform-setup", "namespace": "argocd",
                     "labels": labels(profile, **{"sbp.sutherland/addon": "platform-setup"}),
                     "annotations": {"argocd.argoproj.io/sync-wave": "-3"}},
        "spec": {
            "project": f"sbp-{profile['bank']}-{cluster}-platform",
            "destination": {"server": IN_CLUSTER, "namespace": "temporal"},
            "source": {"repoURL": settings["envRepo"]["url"], "targetRevision": settings["envRepo"]["revision"],
                       "path": in_repo(settings, "argocd", "clusters", cluster, "platform")},
            "syncPolicy": {"automated": {"prune": True, "selfHeal": True}, "syncOptions": ["CreateNamespace=true"],
                           "retry": {"limit": 10, "backoff": {"duration": "30s", "factor": 2, "maxDuration": "10m"}}},
        },
    }


def platform_project(profile, settings, envs):
    def project(cluster):
        return {"apiVersion": "argoproj.io/v1alpha1", "kind": "AppProject",
                "metadata": {"name": f"sbp-{profile['bank']}-{cluster}-platform", "namespace": "argocd",
                             "labels": labels(profile)},
                "spec": {"description": f"SBP for {profile['name']}, cluster {cluster}: the cluster add-ons, at the "
                                        "pinned chart versions SBP-DS generates",
                         "sourceRepos": sorted({r for n, (r, _, _) in ADDON_CHARTS.items()
                                                if n != "argo-rollouts" or any(rollout_of(e) for e in envs)}
                                               | {settings["envRepo"]["url"]}),
                         "destinations": [{"server": IN_CLUSTER, "namespace": ns}
                                          for ns in ["kube-system", "temporal", "observability"]
                                          + (["argo-rollouts"] if any(rollout_of(e) for e in envs) else [])
                                          + [env_namespace(e) for e in envs]],
                         # Charts with CRDs, cluster roles and webhooks (the Prometheus Operator, the controller).
                         "clusterResourceWhitelist": [{"group": "*", "kind": "*"}]}}
    return project


def cluster_addons(profile, settings, cluster, envs, otel_config):
    """The add-on Applications for one cluster, and the raw platform manifests (empty when none is on)."""
    on = addons_of(envs[0], profile)
    apps, platform = [], []
    if on["loadBalancerController"]:
        a = envs[0]["aws"]
        apps.append(helm_app(profile, cluster, "aws-load-balancer-controller", "kube-system",
                             {"clusterName": a["clusterName"], "region": envs[0]["region"], "vpcId": a["vpcId"],
                              "serviceAccount": {"name": "aws-load-balancer-controller"}}, -2))
    if on["temporal"]:
        apps.append(helm_app(profile, cluster, "temporal", "temporal", temporal_values(envs[0], envs), -1))
    platform = platform_setup(profile, cluster, envs, with_db=on["temporal"])
    if platform:
        apps.append(platform_app(profile, settings, cluster))
    if on["o11yStack"]:
        apps += o11y_stack(profile, cluster, otel_config)
    if any(rollout_of(e) for e in envs):
        apps.append(helm_app(profile, cluster, "argo-rollouts", "argo-rollouts", {"dashboard": {"enabled": False}}, -2))
    return apps, platform


def render_all(docs):
    return HEADER + "---\n".join(yaml.safe_dump(d, sort_keys=False, default_flow_style=False) for d in docs)


def render(values):
    return HEADER + yaml.safe_dump(values, sort_keys=True, default_flow_style=False)


def json_key(d):
    return tuple(sorted(d.items()))


def default_otel_config():
    here = pathlib.Path(__file__).resolve().parent.parent
    return load(here / "tests" / "fixtures" / "hub" / "otel-collector.yaml")


def plan(repo, hub_values_demo, otel_config=None, hub_values=None):
    """Every file generator would write, as {path: text}, plus notes. Raises ProfileError on a bad input."""
    repo = pathlib.Path(repo)
    profile = load(repo / "bank-profile.yaml")
    validate_profile(profile)
    otel_config = otel_config if otel_config is not None else default_otel_config()
    hub_values = hub_values if hub_values is not None else default_hub_values()
    settings = load(repo / "sbp-ds.yaml")
    validate_settings(settings)
    out, notes, releases, deployed = {}, [], {}, []
    env_root = repo / "environments"
    need(env_root.is_dir(), str(env_root), "missing")
    for d in sorted(p for p in env_root.iterdir() if p.is_dir()):
        where = f"environments/{d.name}/env.yaml"
        env = load(d / "env.yaml")
        if d.name in PRODUCTION and (d / "release.yaml").exists():
            releases[d.name] = load(d / "release.yaml")      # held equal even while planned
        if env.get("planned"):
            notes.append(f"{d.name}: planned, nothing generated")
            continue
        validate_env(env, d.name, profile, where)
        rel = load(d / "release.yaml")
        validate_release(rel, profile, f"environments/{d.name}/release.yaml")
        releases[d.name] = rel
        if env["partnerTargets"] == "sandbox":
            notes.append(f"{d.name}: sandbox targets; SBP-IH's sandbox connectors wait for the partners' API "
                         "specifications and refuse calls until then")
        if profile["market"] in UPCOMING_MARKETS:
            notes.append(f"{d.name}: market '{profile['market']}' is upcoming, on simulators")
        gen = d / "generated"
        out[gen / "sbp-ih-values.yaml"] = render(ih_values(profile, env, rel, hub_values_demo, hub_values))
        out[gen / "sbp-o11y-values.yaml"] = render(o11y_values(profile, env))
        deployed.append(env)
        if "sbp-qa" in (rel.get("products") or {}):
            notes.append(f"{d.name}: sbp-qa version recorded; deployed once the QA team provides its chart")
    if "prod" in releases and "dr" in releases:
        need(releases["prod"] == releases["dr"], "environments/dr/release.yaml",
             "production and DR must hold the same release, so failover never lands on an older version")
    registries = {}
    for e in deployed:
        registries.setdefault(e["registry"], []).append(e)
    for reg, envs in sorted(registries.items()):
        need(len({json_key(web_urls(e)) for e in envs}) == 1, f"environments/*/env.yaml (registry {reg})",
             "environments sharing a registry share the web image, so their web addresses must be the same")
    clusters = {}
    for e in deployed:
        clusters.setdefault(env_cluster(e), []).append(e)
    for cluster, envs in sorted(clusters.items()):
        where = f"environments/*/env.yaml (cluster {cluster})"
        need(len({e["cloud"] for e in envs}) == 1, where, "a cluster's environments must be on one cloud")
        need(len({e["region"] for e in envs}) == 1, where, "a cluster's environments must be in one region")
        need(len({str(env_charts(settings, e)) for e in envs}) == 1, where,
             "a cluster's environments must pull the chart from one registry")
        if envs[0]["cloud"] == "oci":
            need(len({e["secrets"]["vaultId"] for e in envs}) == 1, where,
                 "environments in one cluster share one OCI Vault (one ClusterSecretStore)")
        namespaces = [env_namespace(e) for e in envs]
        need(len(set(namespaces)) == len(namespaces), where, "two environments in one cluster need different namespaces")
        base = repo / "argocd" / "clusters" / cluster
        for e in envs:
            if rollout_of(e):
                out[base / "apps" / f"rollouts-{e['environment']}.yaml"] = render_all([rollouts_app(profile, settings, e)])
                out[base / "rollouts" / e["environment"] / "rollouts.yaml"] = render_all(
                    rollout_manifests(profile, e, hub_values, hub_values_demo))
            out[base / "apps" / f"app-{e['environment']}-sbp-ih.yaml"] = render_all(
                [argocd_application(profile, settings, e, releases[e["environment"]] if e["environment"] in releases
                                    else load(repo / "environments" / e["environment"] / "release.yaml"))])
        need(len({json_key(addons_of(e, profile)) for e in envs}) == 1, where,
             "a cluster's environments must ask for the same add-ons")
        apps, platform = cluster_addons(profile, settings, cluster, envs, otel_config)
        projects = argocd_projects(profile, settings, cluster, envs)
        if apps:
            projects.append(platform_project(profile, settings, envs)(cluster))
            out[base / "apps" / "addons.yaml"] = render_all(apps)
        if platform:
            out[base / "platform" / "setup.yaml"] = render_all(platform)
        out[base / "apps" / "projects.yaml"] = render_all(projects)
        out[base / "apps" / "root.yaml"] = render_all([argocd_root(profile, settings, cluster)])
        cloud = envs[0]["cloud"]
        if cloud in BOOTSTRAP_CLOUDS:
            out[base / "bootstrap.yaml"] = render_all(cluster_bootstrap(profile, settings, cluster, envs))
            out[base / "external-secrets-values.yaml"] = render(eso_values(cloud, envs[0]))
        else:
            notes.append(f"cluster {cluster}: bootstrap for {cloud} comes later in step 8; values and "
                         "Applications are generated")
    return out, notes


def no_longer_generated(repo, out):
    """Files under argocd/ and environments/*/generated/ that this plan no longer writes."""
    produced = {p.resolve() for p in out}
    candidates = sorted([*repo.glob("argocd/**/*.yaml"), *repo.glob("environments/*/generated/*.yaml")])
    return [f for f in candidates if f.resolve() not in produced]


def default_hub_values():
    here = pathlib.Path(__file__).resolve().parent.parent
    return load(here / "tests" / "fixtures" / "hub" / "values.yaml")


def default_hub_values_demo():
    here = pathlib.Path(__file__).resolve().parent.parent
    return load(here / "tests" / "fixtures" / "hub" / "values-demo.yaml")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("repo", help="an environments repository (sbp-env-<bank>)")
    ap.add_argument("--check", action="store_true", help="write nothing; fail if generated/ is out of date")
    ap.add_argument("--hub-values-demo", help="the hub chart's values-demo.yaml (default: the fixture copy)")
    a = ap.parse_args(argv)
    hub_demo = load(a.hub_values_demo) if a.hub_values_demo else default_hub_values_demo()
    try:
        out, notes = plan(a.repo, hub_demo)
    except ProfileError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    stale = []
    repo = pathlib.Path(a.repo)
    for f in no_longer_generated(repo, out):
        if a.check:
            stale.append(f"{f} (no longer generated: delete it)")
        else:
            f.unlink()
            print(f"removed {f}")
    for path, text in out.items():
        current = path.read_text() if path.exists() else None
        if current == text:
            continue
        if a.check:
            stale.append(str(path))
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            print(f"wrote {path}")
    for n in notes:
        print(f"note: {n}")
    if stale:
        print("out of date (run generator/generate.py):\n  " + "\n  ".join(stale), file=sys.stderr)
        return 1
    print(f"ok: {len(out)} files {'checked' if a.check else 'up to date'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
