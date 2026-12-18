"""Tests for the bank profile -> Helm values generator. Run: python3 -m unittest discover -s tests -v

The parity tests are step 1's proof: for the five test banks and four markets in SBP-IH's CI, the values SBP-DS
generates carry the same modules, market and bank code CI deploys today. The hub files they read are copies in
tests/fixtures/hub (SOURCE names the commit); scripts/refresh-hub-fixtures.py updates them, or set SBP_IH_REPO to
a checkout of the hub to test against it directly.
"""
import os
import pathlib
import shutil
import sys
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "generator"))
import generate as g  # noqa: E402

HUB = pathlib.Path(os.environ["SBP_IH_REPO"]) if os.environ.get("SBP_IH_REPO") else None
HUB_VALUES = (HUB / "deploy/helm/pbp/values.yaml") if HUB else ROOT / "tests/fixtures/hub/values.yaml"
HUB_DEMO = (HUB / "deploy/helm/pbp/values-demo.yaml") if HUB else ROOT / "tests/fixtures/hub/values-demo.yaml"
HUB_CI = (HUB / ".github/workflows/build.yml") if HUB else ROOT / "tests/fixtures/hub/build.yml"
TEMPLATE = ROOT / "template/sbp-env-template"


def hub_ci():
    return yaml.safe_load(HUB_CI.read_text())["jobs"]


def profile(**over):
    p = yaml.safe_load((TEMPLATE / "bank-profile.yaml").read_text())
    p.update(over)
    return p


def env(name="dev", **over):
    e = yaml.safe_load((TEMPLATE / "environments/dev/env.yaml").read_text())
    e["environment"] = name
    e.update(over)
    return e


AWS = {"webHost": "bank-dev.example.co.uk",
       "webCertificateArn": "arn:aws:acm:eu-west-2:111122223333:certificate/web",
       "ehiCertificateArn": "arn:aws:acm:eu-west-2:111122223333:certificate/ehi",
       "wafAclArn": "arn:aws:wafv2:eu-west-2:111122223333:regional/webacl/pbp-dev-web/abc"}
AZURE = {"webPrivateIp": "10.40.15.10", "ehiPrivateIp": "10.40.15.11",
         "tenantId": "11111111-2222-3333-4444-555555555555",
         "externalSecretsClientId": "66666666-7777-8888-9999-000000000000",
         "keyVaultUri": "https://pbpdevabc123.vault.azure.net/"}


GCP = {"webHost": "bank-dev.example.co.uk", "ehiHost": "ehi-dev.example.co.uk", "staticIpName": "pbp-dev-web",
       "certificateName": "pbp-dev-web", "securityPolicy": "pbp-dev-edge", "sslPolicy": "pbp-dev-tls",
       "projectId": "sbp-bank-dev", "clusterName": "pbp-dev",
       "externalSecretsServiceAccount": "pbp-dev-ext-secrets@sbp-bank-dev.iam.gserviceaccount.com"}


def cloud_env(cloud, name="dev", **over):
    """A valid environment on any cloud: its own cluster, the cloud's own settings."""
    e = env(name)
    e.pop("cluster", None)
    e["cloud"] = cloud
    if cloud != "oci":
        e.pop("oci", None)
    if cloud == "aws":
        e.update(region="eu-west-2", registry="111122223333.dkr.ecr.eu-west-2.amazonaws.com/pbp",
                 aws=dict(AWS, clusterName="pbp-dev", vpcId="vpc-0abc123"), ehiSourceRanges=["203.0.113.0/24"])
        e.pop("secrets")
    if cloud == "azure":
        e.update(region="uksouth", registry="pbpdevabc123.azurecr.io/pbp", azure=dict(AZURE))
        e.pop("secrets")
    if cloud == "gcp":
        e.update(region="europe-west2", registry="europe-west2-docker.pkg.dev/sbp-bank-dev/pbp", gcp=dict(GCP))
        e.pop("secrets")
    e.update(over)
    return e


def release(market="uk", modules=None):
    r = yaml.safe_load((TEMPLATE / "environments/dev/release.yaml").read_text())
    r["products"]["sbp-ih"]["builtFor"] = {"market": market, "modules": modules or g.MODULES}
    return r


class Repo:
    """A temporary environments repository built from the template."""

    def __init__(self, prof=None, envs=None):
        self.dir = pathlib.Path(tempfile.mkdtemp())
        shutil.copytree(TEMPLATE, self.dir, dirs_exist_ok=True)
        shutil.rmtree(self.dir / "environments")
        (self.dir / "bank-profile.yaml").write_text(yaml.safe_dump(prof or profile()))
        for name, (e, r) in (envs or {"dev": (env(), release())}).items():
            d = self.dir / "environments" / name
            d.mkdir(parents=True)
            (d / "env.yaml").write_text(yaml.safe_dump(e))
            (d / "release.yaml").write_text(yaml.safe_dump(r))

    def plan(self, everything=False):
        """Generated values files by path (and, with everything, every file as a list of documents)."""
        out, notes = g.plan(self.dir, yaml.safe_load(HUB_DEMO.read_text()),
                            yaml.safe_load((HUB_VALUES.parent.parent.parent.parent / "infra/observability/otel-collector.yaml").read_text())
                            if HUB else None)
        files = {str(p.relative_to(self.dir)): [d for d in yaml.safe_load_all(t) if d] for p, t in out.items()}
        if everything:
            return files, notes
        return {k: v[0] for k, v in files.items() if k.startswith("environments/")}, notes

    def settings(self, **over):
        st = yaml.safe_load((self.dir / "sbp-ds.yaml").read_text())
        st.update(over)
        (self.dir / "sbp-ds.yaml").write_text(yaml.safe_dump(st))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        shutil.rmtree(self.dir)


NONPROD = "argocd/clusters/nonprod"


class ArgoCD(unittest.TestCase):
    def files(self, prof=None, envs=None, **settings):
        with Repo(prof, envs) as repo:
            if settings:
                repo.settings(**settings)
            return repo.plan(everything=True)

    def two(self):
        return {"dev": (env(), release()), "demo": (env("demo"), release())}

    def test_one_application_per_environment_from_the_packaged_chart(self):
        files, _ = self.files(envs=self.two())
        for name in ("dev", "demo"):
            app = files[f"{NONPROD}/apps/app-{name}-sbp-ih.yaml"][0]
            self.assertEqual(app["metadata"]["name"], f"sample-bank-uk-{name}-sbp-ih")
            self.assertEqual(app["spec"]["project"], "sbp-sample-bank-uk-nonprod")
            chart, envsrc = app["spec"]["sources"]
            self.assertEqual((chart["chart"], chart["targetRevision"]), ("pbp", "2026.12.1"))
            self.assertEqual(chart["helm"]["releaseName"], f"pbp-{name}")
            self.assertEqual(chart["helm"]["valueFiles"], [
                f"$env/environments/{name}/generated/sbp-ih-values.yaml",
                f"$env/environments/{name}/generated/sbp-o11y-values.yaml"])     # OCI: the chart's defaults
            self.assertEqual(envsrc["ref"], "env")
            self.assertEqual(app["spec"]["destination"]["namespace"], f"pbp-{name}")
            self.assertEqual(app["spec"]["syncPolicy"]["automated"], {"prune": True, "selfHeal": True})

    def test_each_environment_its_own_cluster_by_default(self):
        files, _ = self.files(envs={"dev": (cloud_env("oci"), release()), "demo": (cloud_env("oci", "demo"), release())})
        self.assertIn("argocd/clusters/dev/apps/app-dev-sbp-ih.yaml", files)
        self.assertIn("argocd/clusters/demo/apps/app-demo-sbp-ih.yaml", files)
        self.assertNotIn("argocd/clusters/dev/apps/app-demo-sbp-ih.yaml", files)   # a cluster deploys only its own
        self.assertEqual(files["argocd/clusters/demo/apps/root.yaml"][0]["spec"]["source"]["path"],
                         "argocd/clusters/demo/apps")

    def test_other_clouds_add_the_chart_values_file_first(self):
        files, _ = self.files(envs={"dev": (cloud_env("aws"), release())})
        vf = files["argocd/clusters/dev/apps/app-dev-sbp-ih.yaml"][0]["spec"]["sources"][0]["helm"]["valueFiles"]
        self.assertEqual(vf[0], "values-aws.yaml")

    def test_env_repo_path_prefixes_value_files_and_root(self):
        files, _ = self.files(envRepo={"url": "https://github.com/o/r", "revision": "main", "path": "banks/x"})
        app = files[f"{NONPROD}/apps/app-dev-sbp-ih.yaml"][0]
        self.assertTrue(app["spec"]["sources"][0]["helm"]["valueFiles"][0].startswith("$env/banks/x/environments/"))
        self.assertEqual(files[f"{NONPROD}/apps/root.yaml"][0]["spec"]["source"]["path"],
                         "banks/x/argocd/clusters/nonprod/apps")

    def test_projects_allow_only_this_banks_sources_and_namespaces(self):
        files, _ = self.files(envs=self.two())
        bank, root, platform = files[f"{NONPROD}/apps/projects.yaml"]
        self.assertEqual(sorted(d["namespace"] for d in bank["spec"]["destinations"]), ["pbp-demo", "pbp-dev"])
        self.assertEqual(len(bank["spec"]["sourceRepos"]), 2)
        self.assertEqual(bank["spec"]["clusterResourceWhitelist"], [{"group": "", "kind": "Namespace"}])
        self.assertEqual(root["spec"]["destinations"], [{"server": g.IN_CLUSTER, "namespace": "argocd"}])
        self.assertEqual({k["kind"] for k in root["spec"]["namespaceResourceWhitelist"]}, {"Application", "AppProject"})

    def test_root_application_manages_its_clusters_folder(self):
        files, _ = self.files()
        root = files[f"{NONPROD}/apps/root.yaml"][0]
        self.assertEqual(root["metadata"]["name"], "sample-bank-uk-nonprod-root")
        self.assertEqual(root["spec"]["project"], "sbp-sample-bank-uk-nonprod-root")
        self.assertEqual(root["spec"]["source"]["path"], f"{NONPROD}/apps")

    def test_oci_bootstrap_reads_credentials_from_the_vault(self):
        files, _ = self.files()
        store, git, chart = files[f"{NONPROD}/bootstrap.yaml"]
        self.assertEqual(store["kind"], "ClusterSecretStore")
        self.assertEqual(store["metadata"]["name"], "oci-vault")
        self.assertEqual(store["spec"]["provider"]["oracle"]["principalType"], "InstancePrincipal")
        for es in (git, chart):
            self.assertEqual(es["apiVersion"], "external-secrets.io/v1")
            self.assertTrue(all(d["remoteRef"]["key"].startswith("pbp-nonprod-sbp-") for d in es["spec"]["data"]))
        self.assertEqual(git["spec"]["target"]["template"]["data"]["url"], "https://github.com/aravindvks")
        self.assertEqual(chart["spec"]["target"]["template"]["data"]["enableOCI"], "true")
        self.assertNotIn("ghp_", (TEMPLATE / NONPROD / "bootstrap.yaml").read_text())   # no token ever written

    def test_http_chart_repository_needs_no_chart_credentials(self):
        files, _ = self.files(charts={"url": "https://charts.example.com", "oci": False})
        self.assertEqual(len(files[f"{NONPROD}/bootstrap.yaml"]), 2)

    def test_one_vault_per_cluster(self):
        other = env("demo")
        other["secrets"] = {"vaultId": "ocid1.vault.other"}
        self.assertRefusedPlan("share one OCI Vault", {"dev": (env(), release()), "demo": (other, release())})

    def test_one_cloud_per_cluster(self):
        self.assertRefusedPlan("one cloud", {"dev": (env(cluster="demo"), release()),
                                             "demo": (cloud_env("gcp", "demo"), release())})

    def test_namespaces_must_differ(self):
        self.assertRefusedPlan("different namespaces", {"dev": (env(namespace="pbp"), release()),
                                                        "demo": (env("demo", namespace="pbp"), release())})

    def test_settings_are_checked(self):
        for bad, fragment in [({"charts": {"url": "oci://x/y", "oci": True}}, "without a scheme"),
                              ({"charts": {"url": "x/y", "oci": False}}, "http(s) Helm repository"),
                              ({"envRepo": {"url": "git@github.com:o/r", "revision": "main"}}, "https address"),
                              ({"envRepo": {"url": "https://g/o/r", "revision": "main", "path": "../x"}}, "inside")]:
            with self.subTest(bad=bad), Repo() as repo:
                repo.settings(**bad)
                with self.assertRaises(g.ProfileError) as ctx:
                    repo.plan()
                self.assertIn(fragment, str(ctx.exception))

    def test_release_is_a_chart_version(self):
        r = release()
        r["release"] = "2026.01.3"
        self.assertRefusedPlan("no leading zeros", {"dev": (env(), r)})

    def test_files_no_longer_generated_are_removed(self):
        with Repo(envs=self.two()) as repo:
            self.assertEqual(g.main([str(repo.dir)]), 0)
            shutil.rmtree(repo.dir / "environments" / "demo")
            self.assertEqual(g.main([str(repo.dir), "--check"]), 1)      # app-demo is stale
            self.assertEqual(g.main([str(repo.dir)]), 0)
            self.assertFalse((repo.dir / NONPROD / "apps/app-demo-sbp-ih.yaml").exists())
            self.assertEqual(g.main([str(repo.dir), "--check"]), 0)

    def assertRefusedPlan(self, fragment, envs, prof=None):
        with Repo(prof, envs) as repo:
            with self.assertRaises(g.ProfileError) as ctx:
                repo.plan()
        self.assertIn(fragment, str(ctx.exception))


class Clouds(unittest.TestCase):
    def plan(self, e, prof=None, **settings):
        with Repo(prof, {e["environment"]: (e, release())}) as repo:
            if settings:
                repo.settings(**settings)
            return repo.plan(everything=True)

    def refused(self, fragment, e, prof=None):
        with Repo(prof, {e["environment"]: (e, release())}) as repo:
            with self.assertRaises(g.ProfileError) as ctx:
                repo.plan()
        self.assertIn(fragment, str(ctx.exception))

    # ---- AWS
    def test_aws_values_carry_the_chart_settings(self):
        files, _ = self.plan(cloud_env("aws"))
        ih = files["environments/dev/generated/sbp-ih-values.yaml"][0]
        self.assertEqual(ih["aws"], AWS)
        self.assertEqual(ih["ehiLoadBalancer"], {"sourceRanges": ["203.0.113.0/24"]})
        self.assertEqual(ih["externalSecrets"]["secretStore"], "aws-secrets-manager")

    def test_aws_bootstrap_uses_pod_identity_and_ecr_tokens(self):
        files, _ = self.plan(cloud_env("aws"),
                             charts={"url": "111122223333.dkr.ecr.eu-west-2.amazonaws.com/sbp-charts", "oci": True})
        store, git, gen, chart = files["argocd/clusters/dev/bootstrap.yaml"]
        self.assertEqual(store["spec"]["provider"], {"aws": {"service": "SecretsManager", "region": "eu-west-2"}})
        self.assertEqual(git["spec"]["data"][0]["remoteRef"]["key"], "pbp-dev-sbp-git-read-token")   # pbp-<env>-*
        self.assertEqual((gen["kind"], gen["spec"]["region"]), ("ECRAuthorizationToken", "eu-west-2"))
        self.assertEqual(chart["spec"]["dataFrom"][0]["sourceRef"]["generatorRef"]["name"], "sbp-ecr-token")
        self.assertNotIn("secretStoreRef", chart["spec"])
        self.assertEqual(files["argocd/clusters/dev/external-secrets-values.yaml"][0],
                         {"serviceAccount": {"name": "external-secrets"}})

    def test_aws_settings_are_required_and_checked(self):
        for key, bad, fragment in [("webHost", "not a host", "webHost"),
                                   ("webCertificateArn", "arn:aws:iam::1:role/x", "ACM certificate"),
                                   ("wafAclArn", "", "WAF web ACL"),
                                   ("ehiCertificateArn", None, "card entry")]:
            e = cloud_env("aws")
            if bad is None:
                del e["aws"][key]
            else:
                e["aws"][key] = bad
            with self.subTest(key=key):
                self.refused(fragment, e)

    def test_aws_card_entry_needs_source_ranges(self):
        e = cloud_env("aws")
        del e["ehiSourceRanges"]
        self.refused("ehiSourceRanges is required", e)

    def test_aws_without_cards_needs_no_card_entry(self):
        mods = ["onboarding", "payments", "compliance"]
        prof = profile(modules=mods, partners={"core": "finastra-essence", "kyc": "atfinity"})
        e = cloud_env("aws")
        del e["aws"]["ehiCertificateArn"], e["ehiSourceRanges"]
        with Repo(prof, {"dev": (e, release(modules=mods))}) as repo:
            ih = repo.plan()[0]["environments/dev/generated/sbp-ih-values.yaml"]
        self.assertNotIn("ehiLoadBalancer", ih)

    def test_aws_one_environment_per_cluster(self):
        self.refused("one environment", cloud_env("aws", cluster="nonprod"))

    # ---- Azure
    def test_azure_values_carry_the_private_ips_only(self):
        files, _ = self.plan(cloud_env("azure"))
        ih = files["environments/dev/generated/sbp-ih-values.yaml"][0]
        self.assertEqual(ih["azure"], {"webPrivateIp": "10.40.15.10", "ehiPrivateIp": "10.40.15.11"})
        self.assertNotIn("ehiLoadBalancer", ih)

    def test_azure_bootstrap_uses_workload_identity_and_acr_tokens(self):
        files, _ = self.plan(cloud_env("azure"), charts={"url": "pbpdevabc123.azurecr.io/sbp-charts", "oci": True})
        store, git, gen, chart = files["argocd/clusters/dev/bootstrap.yaml"]
        kv = store["spec"]["provider"]["azurekv"]
        self.assertEqual((kv["authType"], kv["vaultUrl"], kv["tenantId"]),
                         ("WorkloadIdentity", AZURE["keyVaultUri"], AZURE["tenantId"]))
        self.assertEqual(kv["serviceAccountRef"], {"name": "external-secrets", "namespace": "external-secrets"})
        self.assertEqual((gen["kind"], gen["spec"]["registry"]), ("ACRAccessToken", "pbpdevabc123.azurecr.io"))
        self.assertIn("workloadIdentity", gen["spec"]["auth"])
        values = files["argocd/clusters/dev/external-secrets-values.yaml"][0]
        self.assertEqual(values["serviceAccount"]["annotations"]["azure.workload.identity/client-id"],
                         AZURE["externalSecretsClientId"])
        self.assertEqual(values["podLabels"], {"azure.workload.identity/use": "true"})

    def test_azure_settings_are_required_and_checked(self):
        for key, bad, fragment in [("webPrivateIp", "10.40.15", "IPv4"), ("tenantId", "abc", "GUID"),
                                   ("externalSecretsClientId", None, "GUID"),
                                   ("keyVaultUri", "https://example.com/", "vault.azure.net")]:
            e = cloud_env("azure")
            if bad is None:
                del e["azure"][key]
            else:
                e["azure"][key] = bad
            with self.subTest(key=key):
                self.refused(fragment, e)

    def test_azure_refuses_source_ranges(self):
        self.refused("Application Gateway", cloud_env("azure", ehiSourceRanges=["203.0.113.0/24"]))

    def test_a_cloud_block_on_the_wrong_cloud(self):
        self.refused("an 'aws' block", cloud_env("azure", aws=dict(AWS)))

    # ---- every cloud
    def test_addresses_are_required(self):
        e = cloud_env("aws")
        del e["config"]["DB_HOST"]
        self.refused("DB_HOST", e)

    def test_chart_registry_per_environment(self):
        e = cloud_env("aws", charts={"url": "111122223333.dkr.ecr.eu-west-2.amazonaws.com/sbp-charts", "oci": True})
        files, _ = self.plan(e)
        app = files["argocd/clusters/dev/apps/app-dev-sbp-ih.yaml"][0]
        self.assertEqual(app["spec"]["sources"][0]["repoURL"], e["charts"]["url"])

    # ---- Google Cloud
    def test_gcp_values_carry_the_chart_settings_only(self):
        files, _ = self.plan(cloud_env("gcp"))
        ih = files["environments/dev/generated/sbp-ih-values.yaml"][0]
        self.assertEqual(set(ih["gcp"]), {"webHost", "ehiHost", "staticIpName", "certificateName", "securityPolicy",
                                          "sslPolicy"})
        self.assertEqual(ih["externalSecrets"]["secretStore"], "gcp-secret-manager")
        self.assertNotIn("ehiLoadBalancer", ih)

    def test_gcp_bootstrap_uses_workload_identity_and_registry_tokens(self):
        files, _ = self.plan(cloud_env("gcp"), charts={"url": "europe-west2-docker.pkg.dev/sbp-bank-dev/sbp-charts",
                                                       "oci": True})
        store, git, gen, chart = files["argocd/clusters/dev/bootstrap.yaml"]
        sm = store["spec"]["provider"]["gcpsm"]
        self.assertEqual(sm["projectID"], "sbp-bank-dev")
        wi = sm["auth"]["workloadIdentity"]
        self.assertEqual((wi["clusterLocation"], wi["clusterName"], wi["clusterProjectID"]),
                         ("europe-west2", "pbp-dev", "sbp-bank-dev"))
        self.assertEqual(git["spec"]["data"][0]["remoteRef"]["key"], "pbp-dev-sbp-git-read-token")
        self.assertEqual((gen["kind"], gen["spec"]["projectID"]), ("GCRAccessToken", "sbp-bank-dev"))
        self.assertEqual(chart["spec"]["dataFrom"][0]["sourceRef"]["generatorRef"]["name"], "sbp-gar-token")
        values = files["argocd/clusters/dev/external-secrets-values.yaml"][0]
        self.assertEqual(values["serviceAccount"]["annotations"]["iam.gke.io/gcp-service-account"],
                         GCP["externalSecretsServiceAccount"])

    def test_gcp_settings_are_required_and_checked(self):
        for key, bad, fragment in [("webHost", "x", "host name"), ("ehiHost", None, "card entry"),
                                   ("securityPolicy", "Bad_Name", "security_policy_name"),
                                   ("projectId", "1abc", "project ID"),
                                   ("externalSecretsServiceAccount", "eso@example.com", "service account")]:
            e = cloud_env("gcp")
            if bad is None:
                del e["gcp"][key]
            else:
                e["gcp"][key] = bad
            with self.subTest(key=key):
                self.refused(fragment, e)

    def test_gcp_refuses_source_ranges(self):
        self.refused("Cloud Armor", cloud_env("gcp", ehiSourceRanges=["203.0.113.0/24"]))

class Addons(unittest.TestCase):
    def files(self, envs, prof=None):
        with Repo(prof, envs) as repo:
            return repo.plan(everything=True)[0]

    def apps(self, files, cluster):
        return {a["metadata"]["labels"]["sbp.sutherland/addon"]: a for a in files[f"argocd/clusters/{cluster}/apps/addons.yaml"]}

    def test_aws_cluster_gets_every_addon_pinned_and_ordered(self):
        apps = self.apps(self.files({"dev": (cloud_env("aws"), release())}), "dev")
        self.assertEqual(set(apps), {"aws-load-balancer-controller", "temporal", "platform-setup", "kube-prometheus-stack",
                                     "tempo", "loki", "promtail", "otel-collector"})
        for name, app in apps.items():
            src = app["spec"]["source"]
            if name != "platform-setup":
                self.assertEqual(src["targetRevision"], g.ADDON_CHARTS[name][2])       # pinned
            self.assertEqual(app["spec"]["project"], "sbp-sample-bank-uk-dev-platform")
        wave = lambda n: int(apps[n]["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"])
        self.assertLess(wave("platform-setup"), wave("temporal"))
        self.assertLess(wave("kube-prometheus-stack"), wave("otel-collector"))
        self.assertLess(max(wave(n) for n in apps), 0)                                  # all before the hub (wave 0)
        lbc = apps["aws-load-balancer-controller"]["spec"]["source"]["helm"]["valuesObject"]
        self.assertEqual((lbc["clusterName"], lbc["vpcId"], lbc["region"]), ("pbp-dev", "vpc-0abc123", "eu-west-2"))

    def test_temporal_creates_its_databases_and_a_namespace_per_environment(self):
        apps = self.apps(self.files({"dev": (env(), release()), "demo": (env("demo"), release())}), "nonprod")
        t = apps["temporal"]
        self.assertEqual((t["spec"]["destination"]["namespace"], t["spec"]["source"]["helm"]["releaseName"]),
                         ("temporal", "temporal"))                                       # temporal-frontend.temporal
        cfg = t["spec"]["source"]["helm"]["valuesObject"]["server"]["config"]
        default = cfg["persistence"]["datastores"]["default"]["sql"]
        self.assertTrue(default["createDatabase"] and default["manageSchema"])
        self.assertEqual(default["connectAddr"], "10.20.20.10:5432")
        self.assertEqual(default["existingSecret"], "db-demo")      # the cluster's first environment by name
        self.assertEqual(cfg["persistence"]["datastores"]["visibility"]["sql"]["databaseName"], "temporal_visibility")
        self.assertEqual([n["name"] for n in cfg["namespaces"]["namespace"]], ["pbp-demo", "pbp-dev"])

    def test_database_setup_job_per_environment_with_the_clouds_grant(self):
        for cloud, grant in g.REPLICATION_SQL.items():
            with self.subTest(cloud=cloud):
                files = self.files({"dev": (cloud_env(cloud), release())})
                secret, job = files["argocd/clusters/dev/platform/setup.yaml"][:2]
                self.assertEqual(secret["spec"]["data"][0]["remoteRef"]["key"], "pbp-dev-db-password")
                self.assertEqual(secret["spec"]["secretStoreRef"]["name"], g.SECRET_STORES[cloud])
                cmd = job["spec"]["template"]["spec"]["containers"][0]["command"]
                self.assertEqual(cmd[:2], ["sh", "-c"])
                self.assertIn(grant, cmd[2])
                self.assertIn("sslmode=require", cmd[2])
                self.assertIn("CREATE DATABASE pbp", cmd[2])          # OCI's PostgreSQL does not create it
                self.assertEqual(job["metadata"]["annotations"]["argocd.argoproj.io/hook"], "Sync")

    def test_o11y_stack_uses_the_hubs_collector_config_and_dashboard_ids(self):
        apps = self.apps(self.files({"dev": (env(), release())}), "nonprod")
        otel = apps["otel-collector"]["spec"]["source"]["helm"]["valuesObject"]
        self.assertEqual(otel["fullnameOverride"], "otel-collector")       # the hub sends to otel-collector.observability
        self.assertIn("tail_sampling", otel["config"]["processors"])
        kps = apps["kube-prometheus-stack"]["spec"]["source"]["helm"]["valuesObject"]
        self.assertEqual({d["uid"] for d in kps["grafana"]["additionalDataSources"]}, {"tempo", "loki"})

    def test_cloud_native_o11y_skips_the_in_cluster_stack(self):
        apps = self.apps(self.files({"dev": (env(), release())}, prof=profile(o11y={"backend": "cloud-native"})), "nonprod")
        self.assertNotIn("kube-prometheus-stack", apps)
        self.assertIn("temporal", apps)

    def test_oci_gets_its_connect_configuration_pull_secret_and_card_certificate(self):
        files = self.files({"dev": (cloud_env("oci"), release())})
        ih = files["environments/dev/generated/sbp-ih-values.yaml"][0]
        self.assertTrue(ih["connect"]["ociConnectHarnessId"].startswith("ocid1.connectharness."))
        docs = files["argocd/clusters/dev/platform/setup.yaml"]
        by = {(d["kind"], d["metadata"]["name"]): d for d in docs}
        self.assertIn(("Namespace", "pbp-dev"), by)
        pull = by[("ExternalSecret", "ocir")]
        self.assertEqual(pull["metadata"]["namespace"], "pbp-dev")
        self.assertEqual(pull["spec"]["target"]["template"]["type"], "kubernetes.io/dockerconfigjson")
        self.assertIn("uk-london-1.ocir.io", pull["spec"]["target"]["template"]["data"][".dockerconfigjson"])
        self.assertEqual([d["remoteRef"]["key"] for d in pull["spec"]["data"]],
                         ["pbp-dev-sbp-registry-username", "pbp-dev-sbp-registry-token"])
        tls = by[("ExternalSecret", "ehi-tls")]
        self.assertEqual(tls["spec"]["target"]["template"]["type"], "kubernetes.io/tls")
        platform = files["argocd/clusters/dev/apps/projects.yaml"][2]
        self.assertIn("pbp-dev", {d["namespace"] for d in platform["spec"]["destinations"]})

    def test_oci_needs_its_connect_configuration(self):
        e = cloud_env("oci")
        del e["oci"]
        with Repo(envs={"dev": (e, release())}) as repo:
            with self.assertRaises(g.ProfileError) as ctx:
                repo.plan()
        self.assertIn("connect_harness_id", str(ctx.exception))

    def test_oci_without_temporal_still_gets_its_secrets(self):
        files = self.files({"dev": (cloud_env("oci", addons={"temporal": False}), release())})
        kinds = [(d["kind"], d["metadata"]["name"]) for d in files["argocd/clusters/dev/platform/setup.yaml"]]
        self.assertNotIn(("Job", "db-setup-dev"), kinds)
        self.assertIn(("ExternalSecret", "ocir"), kinds)

    def test_addons_can_be_turned_off(self):
        e = cloud_env("aws", addons={"temporal": False, "o11yStack": False, "loadBalancerController": False})
        del e["aws"]["clusterName"], e["aws"]["vpcId"]
        files = self.files({"dev": (e, release())})
        self.assertNotIn("argocd/clusters/dev/apps/addons.yaml", files)
        self.assertNotIn("argocd/clusters/dev/platform/setup.yaml", files)
        self.assertEqual(len(files["argocd/clusters/dev/apps/projects.yaml"]), 2)

    def test_addon_settings_are_checked(self):
        for e, fragment in [(cloud_env("oci", addons={"vault": True}), "addons takes"),
                            (cloud_env("oci", addons={"loadBalancerController": True}), "is for AWS")]:
            with self.subTest(fragment=fragment), Repo(envs={"dev": (e, release())}) as repo:
                with self.assertRaises(g.ProfileError) as ctx:
                    repo.plan()
                self.assertIn(fragment, str(ctx.exception))
        e = cloud_env("aws")
        del e["aws"]["vpcId"]
        with Repo(envs={"dev": (e, release())}) as repo:
            with self.assertRaises(g.ProfileError) as ctx:
                repo.plan()
        self.assertIn("vpc_id", str(ctx.exception))

    def test_platform_project_allows_the_addon_charts_only(self):
        files = self.files({"dev": (cloud_env("aws"), release())})
        platform = files["argocd/clusters/dev/apps/projects.yaml"][2]
        self.assertEqual(set(platform["spec"]["sourceRepos"]),
                         {r for n, (r, _, _) in g.ADDON_CHARTS.items() if n != "argo-rollouts"}
                         | {"https://github.com/aravindvks/sbp-env-sample-bank-uk"})
        self.assertEqual({d["namespace"] for d in platform["spec"]["destinations"]}, {"kube-system", "temporal", "observability", "pbp-dev"})


class ParityWithHubCI(unittest.TestCase):
    def test_five_test_banks_get_the_modules_ci_deploys(self):
        banks = hub_ci()["e2e"]["strategy"]["matrix"]["include"]
        self.assertEqual(len(banks), 5)
        for bank in banks:
            mods = bank["modules"].split(",")
            with self.subTest(bank=bank["set"]):
                prof = profile(bank=bank["set"], modules=mods,
                               partners={k: v for k, v in profile()["partners"].items()
                                         if not g.PARTNERS[k][2] or any(m in mods for m in g.PARTNERS[k][2])})
                with Repo(prof, {"dev": (env(), release(modules=mods))}) as repo:
                    values = repo.plan()[0]["environments/dev/generated/sbp-ih-values.yaml"]
                self.assertEqual(",".join(values["modules"]), bank["modules"])
                # partner modes only for the roles the modules use, as the hub's adapters expect
                self.assertEqual("THREDD_MODE" in values["config"], "cards" in mods or "creditcards" in mods)
                self.assertEqual("CREDIT_MODE" in values["config"], "creditcards" in mods)

    def test_four_markets_get_the_market_and_bank_code_ci_deploys(self):
        markets = hub_ci()["e2e-market"]["strategy"]["matrix"]["include"]
        self.assertEqual(sorted(m["market"] for m in markets), sorted(g.UPCOMING_MARKETS))
        for m in markets:
            with self.subTest(market=m["market"]):
                prof = profile(market=m["market"], bankCode=str(m["bank-code"]))
                with Repo(prof, {"dev": (env(), release(market=m["market"]))}) as repo:
                    values, notes = repo.plan()
                cfg = values["environments/dev/generated/sbp-ih-values.yaml"]["config"]
                self.assertEqual(cfg["PBP_MARKET"], m["market"])
                self.assertEqual(cfg["PBP_BANK_CODE"], str(m["bank-code"]))
                self.assertTrue(any("upcoming" in n for n in notes))

    def test_every_key_set_exists_in_the_hub_chart(self):
        for cloud in ("oci", "aws", "azure", "gcp"):
            hub = yaml.safe_load(HUB_VALUES.read_text())
            if cloud != "oci":
                merge(hub, yaml.safe_load((HUB_VALUES.parent / f"values-{cloud}.yaml").read_text()))
            with Repo(envs={"dev": (cloud_env(cloud), release())}) as repo:
                for path, values in repo.plan()[0].items():
                    for key, sub in walk(values):
                        if key[0] == "config" and len(key) == 2:
                            continue                      # free-form ConfigMap entries
                        with self.subTest(cloud=cloud, file=path, key=".".join(key)):
                            self.assertTrue(has(hub, key), f"{'.'.join(key)} is not in the hub chart's values")

    def test_small_size_is_the_hub_demo_sizing(self):
        demo = yaml.safe_load(HUB_DEMO.read_text())["services"]
        with Repo() as repo:
            svc = repo.plan()[0]["environments/dev/generated/sbp-ih-values.yaml"]["services"]
        for name, s in demo.items():
            self.assertEqual({k: v for k, v in svc[name].items() if k != "enabled"},
                             {k: v for k, v in s.items() if k != "enabled"})


def merge(a, b):
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(a.get(k), dict):
            merge(a[k], v)
        else:
            a[k] = v


def walk(d, prefix=()):
    for k, v in d.items():
        if isinstance(v, dict) and v:
            yield from walk(v, prefix + (k,))
        else:
            yield prefix + (k,), v


def has(d, key):
    for k in key[:-1]:
        if not isinstance(d, dict) or k not in d:
            return False
        d = d[k]
    return isinstance(d, dict) and key[-1] in d


class Rules(unittest.TestCase):
    def assertRefused(self, fragment, prof=None, envs=None):
        with Repo(prof, envs) as repo:
            with self.assertRaises(g.ProfileError) as ctx:
                repo.plan()
        self.assertIn(fragment, str(ctx.exception))

    def test_template_generates_dev_and_demo_and_skips_planned(self):
        out, notes = g.plan(TEMPLATE, yaml.safe_load(HUB_DEMO.read_text()))
        self.assertEqual(sorted(str(p.relative_to(TEMPLATE)) for p in out), [
            f"{NONPROD}/apps/addons.yaml",
            f"{NONPROD}/apps/app-demo-sbp-ih.yaml", f"{NONPROD}/apps/app-dev-sbp-ih.yaml",
            f"{NONPROD}/apps/projects.yaml", f"{NONPROD}/apps/rollouts-demo.yaml", f"{NONPROD}/apps/root.yaml",
            f"{NONPROD}/bootstrap.yaml", f"{NONPROD}/external-secrets-values.yaml",
            f"{NONPROD}/platform/setup.yaml", f"{NONPROD}/rollouts/demo/rollouts.yaml",
            "environments/demo/generated/sbp-ih-values.yaml", "environments/demo/generated/sbp-o11y-values.yaml",
            "environments/dev/generated/sbp-ih-values.yaml", "environments/dev/generated/sbp-o11y-values.yaml"])
        self.assertIn("prod: planned, nothing generated", notes)

    def test_template_generated_files_are_committed_and_current(self):
        self.assertEqual(g.main([str(TEMPLATE), "--check"]), 0)

    def test_secrets_never_in_config(self):
        self.assertRefused("secrets never enter Git", envs={"dev": (env(config={"DB_PASSWORD": "x"}), release())})

    def test_profile_owned_settings_not_in_config(self):
        self.assertRefused("derives from the profile", envs={"dev": (env(config={"PBP_MARKET": "us"}), release())})

    def test_unknown_module(self):
        self.assertRefused("unknown modules", prof=profile(modules=g.ALWAYS_ON + ["crypto"]))

    def test_always_on_modules(self):
        self.assertRefused("always on", prof=profile(modules=["onboarding", "payments"]))

    def test_cards_need_a_card_partner(self):
        p = profile()
        del p["partners"]["cards"]
        self.assertRefused("partners.cards", prof=p)

    def test_bank_code_must_be_a_string(self):
        self.assertRefused("quoted string", prof=profile(bankCode=200001))

    def test_images_built_for_another_market(self):
        self.assertRefused("a build carries exactly one market", envs={"dev": (env(), release(market="us"))})

    def test_images_built_for_other_modules(self):
        self.assertRefused("different modules", envs={"dev": (env(), release(modules=g.ALWAYS_ON))})

    def test_upcoming_market_simulators_only(self):
        self.assertRefused("simulators only", prof=profile(market="us", bankCode="026009593"),
                           envs={"dev": (env(partnerTargets="sandbox"), release(market="us"))})

    def test_upcoming_market_never_production(self):
        e = env("prod", size="standard", partnerTargets="live", approvers=["a", "b"])
        self.assertRefused("not in production", prof=profile(market="us", bankCode="026009593"),
                           envs={"prod": (e, release(market="us"))})

    def test_production_needs_two_approvers(self):
        e = env("prod", size="standard", partnerTargets="live", approvers=["a"])
        self.assertRefused("two named approvers", envs={"prod": (e, release())})

    def test_production_needs_live_partners(self):
        e = env("prod", size="standard", partnerTargets="simulator", approvers=["a", "b"])
        self.assertRefused("live services", envs={"prod": (e, release())})

    def test_live_connectors_not_built_yet(self):
        e = env("prod", size="standard", partnerTargets="live", approvers=["a", "b"])
        self.assertRefused("not built in SBP-IH yet", envs={"prod": (e, release())})

    def test_sandbox_noted_and_simulator_off(self):
        with Repo(envs={"dev": (env(partnerTargets="sandbox"), release())}) as repo:
            values, notes = repo.plan()
        ih = values["environments/dev/generated/sbp-ih-values.yaml"]
        self.assertFalse(ih["services"]["vendor-simulator"]["enabled"])
        self.assertEqual(ih["config"]["ESSENCE_MODE"], "sandbox")
        self.assertTrue(any("API specifications" in n for n in notes))

    def test_standard_size_keeps_hub_defaults(self):
        with Repo(envs={"dev": (env(size="standard"), release())}) as repo:
            svc = repo.plan()[0]["environments/dev/generated/sbp-ih-values.yaml"]["services"]
        self.assertEqual(svc, {"vendor-simulator": {"enabled": True}})

    def test_each_cloud_secret_store(self):
        for cloud, store in g.SECRET_STORES.items():
            e = cloud_env(cloud)
            with self.subTest(cloud=cloud), Repo(envs={"dev": (e, release())}) as repo:
                ih = repo.plan()[0]["environments/dev/generated/sbp-ih-values.yaml"]
                self.assertEqual(ih["externalSecrets"]["secretStore"], store)
                self.assertEqual(ih["cloud"], cloud)

    def test_oci_needs_a_vault(self):
        e = env()
        del e["secrets"]
        self.assertRefused("vaultId", envs={"dev": (e, release())})

    def test_cloud_native_o11y(self):
        for cloud, apm, gmp in [("oci", True, False), ("gcp", False, True), ("aws", False, False)]:
            with self.subTest(cloud=cloud), Repo(profile(o11y={"backend": "cloud-native"}),
                                                  {"dev": (cloud_env(cloud), release())}) as repo:
                o = repo.plan()[0]["environments/dev/generated/sbp-o11y-values.yaml"]["observability"]
                self.assertEqual((o["ociApm"]["enabled"], o["googleManagedPrometheus"]["enabled"]), (apm, gmp))

    def test_check_mode_reports_stale_files(self):
        with Repo() as repo:
            self.assertEqual(g.main([str(repo.dir), "--check"]), 1)
            self.assertEqual(g.main([str(repo.dir)]), 0)
            self.assertEqual(g.main([str(repo.dir), "--check"]), 0)

    def test_output_is_stable(self):
        with Repo() as repo:
            a = g.plan(repo.dir, yaml.safe_load(HUB_DEMO.read_text()))[0]
            b = g.plan(repo.dir, yaml.safe_load(HUB_DEMO.read_text()))[0]
        self.assertEqual(a, b)

    def test_prod_and_dr_hold_the_same_release(self):
        planned = dict(planned=True, size="standard", partnerTargets="live", approvers=["a", "b"])
        newer = release()
        newer["release"] = "2026.12.2"
        self.assertRefused("same release", envs={"prod": (env("prod", **planned), release()),
                                                 "dr": (env("dr", **planned), newer)})

if __name__ == "__main__":
    unittest.main()
