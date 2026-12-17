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
        out, notes = g.plan(self.dir, yaml.safe_load(HUB_DEMO.read_text()))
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


class ArgoCD(unittest.TestCase):
    def files(self, prof=None, envs=None, **settings):
        with Repo(prof, envs) as repo:
            if settings:
                repo.settings(**settings)
            return repo.plan(everything=True)

    def test_one_application_per_environment_from_the_packaged_chart(self):
        files, _ = self.files(envs={"dev": (env(), release()), "demo": (env("demo"), release())})
        for name in ("dev", "demo"):
            app = files[f"argocd/generated/app-{name}-sbp-ih.yaml"][0]
            self.assertEqual(app["metadata"]["name"], f"sample-bank-uk-{name}-sbp-ih")
            chart, envsrc = app["spec"]["sources"]
            self.assertEqual((chart["chart"], chart["targetRevision"]), ("pbp", "2026.12.1"))
            self.assertEqual(chart["helm"]["releaseName"], f"pbp-{name}")
            self.assertEqual(chart["helm"]["valueFiles"], [
                f"$env/environments/{name}/generated/sbp-ih-values.yaml",
                f"$env/environments/{name}/generated/sbp-o11y-values.yaml"])     # OCI: the chart's defaults
            self.assertEqual(envsrc["ref"], "env")
            self.assertEqual(app["spec"]["destination"]["namespace"], f"pbp-{name}")
            self.assertEqual(app["spec"]["syncPolicy"]["automated"], {"prune": True, "selfHeal": True})

    def test_other_clouds_add_the_chart_values_file_first(self):
        files, notes = self.files(envs={"dev": (env(cloud="aws"), release())})
        vf = files["argocd/generated/app-dev-sbp-ih.yaml"][0]["spec"]["sources"][0]["helm"]["valueFiles"]
        self.assertEqual(vf[0], "values-aws.yaml")
        self.assertNotIn("argocd/bootstrap/oci.yaml", files)
        self.assertTrue(any("step 8" in n for n in notes))

    def test_env_repo_path_prefixes_value_files_and_root(self):
        files, _ = self.files(envRepo={"url": "https://github.com/o/r", "revision": "main", "path": "banks/x"})
        app = files["argocd/generated/app-dev-sbp-ih.yaml"][0]
        self.assertTrue(app["spec"]["sources"][0]["helm"]["valueFiles"][0].startswith("$env/banks/x/environments/"))
        self.assertEqual(files["argocd/generated/root.yaml"][0]["spec"]["source"]["path"], "banks/x/argocd/generated")

    def test_projects_allow_only_this_banks_sources_and_namespaces(self):
        files, _ = self.files(envs={"dev": (env(), release()), "demo": (env("demo"), release())})
        bank, root = files["argocd/generated/projects.yaml"]
        self.assertEqual(sorted(d["namespace"] for d in bank["spec"]["destinations"]), ["pbp-demo", "pbp-dev"])
        self.assertEqual(len(bank["spec"]["sourceRepos"]), 2)
        self.assertEqual(bank["spec"]["clusterResourceWhitelist"], [{"group": "", "kind": "Namespace"}])
        self.assertEqual(root["spec"]["destinations"], [{"server": g.IN_CLUSTER, "namespace": "argocd"}])
        self.assertEqual({k["kind"] for k in root["spec"]["namespaceResourceWhitelist"]}, {"Application", "AppProject"})

    def test_root_application_manages_the_generated_folder(self):
        files, _ = self.files()
        root = files["argocd/generated/root.yaml"][0]
        self.assertEqual(root["spec"]["project"], "sbp-sample-bank-uk-root")
        self.assertEqual(root["spec"]["source"]["path"], "argocd/generated")

    def test_oci_bootstrap_reads_credentials_from_the_vault(self):
        files, _ = self.files()
        store, git, chart = files["argocd/bootstrap/oci.yaml"]
        self.assertEqual(store["kind"], "ClusterSecretStore")
        self.assertEqual(store["spec"]["provider"]["oracle"]["principalType"], "InstancePrincipal")
        for es in (git, chart):
            self.assertEqual(es["apiVersion"], "external-secrets.io/v1")
            self.assertTrue(all(d["remoteRef"]["key"].startswith("sbp-") for d in es["spec"]["data"]))
        self.assertEqual(git["spec"]["target"]["template"]["data"]["url"], "https://github.com/aravindvks")
        self.assertEqual(chart["spec"]["target"]["template"]["data"]["enableOCI"], "true")
        text = (TEMPLATE / "argocd/bootstrap/oci.yaml").read_text()
        self.assertNotIn("ghp_", text)                       # no token ever written

    def test_http_chart_repository_needs_no_chart_credentials(self):
        files, _ = self.files(charts={"url": "https://charts.example.com", "oci": False})
        self.assertEqual(len(files["argocd/bootstrap/oci.yaml"]), 2)

    def test_one_vault_per_cluster(self):
        other = env("demo")
        other["secrets"] = {"vaultId": "ocid1.vault.other"}
        with Repo(envs={"dev": (env(), release()), "demo": (other, release())}) as repo:
            with self.assertRaises(g.ProfileError) as ctx:
                repo.plan()
        self.assertIn("share one OCI Vault", str(ctx.exception))

    def test_namespaces_must_differ(self):
        with Repo(envs={"dev": (env(namespace="pbp"), release()), "demo": (env("demo", namespace="pbp"), release())}) as repo:
            with self.assertRaises(g.ProfileError) as ctx:
                repo.plan()
        self.assertIn("different namespaces", str(ctx.exception))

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
        with Repo(envs={"dev": (env(), r)}) as repo:
            with self.assertRaises(g.ProfileError) as ctx:
                repo.plan()
        self.assertIn("no leading zeros", str(ctx.exception))

    def test_files_no_longer_generated_are_removed(self):
        with Repo(envs={"dev": (env(), release()), "demo": (env("demo"), release())}) as repo:
            self.assertEqual(g.main([str(repo.dir)]), 0)
            shutil.rmtree(repo.dir / "environments" / "demo")
            self.assertEqual(g.main([str(repo.dir), "--check"]), 1)      # app-demo is stale
            self.assertEqual(g.main([str(repo.dir)]), 0)
            self.assertFalse((repo.dir / "argocd/generated/app-demo-sbp-ih.yaml").exists())
            self.assertEqual(g.main([str(repo.dir), "--check"]), 0)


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
        hub = yaml.safe_load(HUB_VALUES.read_text())
        with Repo() as repo:
            for path, values in repo.plan()[0].items():
                for key, sub in walk(values):
                    if key[0] == "config" and len(key) == 2:
                        continue                      # free-form ConfigMap entries
                    with self.subTest(file=path, key=".".join(key)):
                        self.assertTrue(has(hub, key), f"{'.'.join(key)} is not in the hub chart's values.yaml")

    def test_small_size_is_the_hub_demo_sizing(self):
        demo = yaml.safe_load(HUB_DEMO.read_text())["services"]
        with Repo() as repo:
            svc = repo.plan()[0]["environments/dev/generated/sbp-ih-values.yaml"]["services"]
        for name, s in demo.items():
            self.assertEqual({k: v for k, v in svc[name].items() if k != "enabled"},
                             {k: v for k, v in s.items() if k != "enabled"})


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
            "argocd/bootstrap/oci.yaml",
            "argocd/generated/app-demo-sbp-ih.yaml", "argocd/generated/app-dev-sbp-ih.yaml",
            "argocd/generated/projects.yaml", "argocd/generated/root.yaml",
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
            e = env(cloud=cloud)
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
                                                  {"dev": (env(cloud=cloud), release())}) as repo:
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
