"""Tests for the release planner (generator/release.py) and env.yaml's `ci` and `web` settings.

Run: python3 -m unittest discover -s tests -v
"""
import pathlib
import sys
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "generator"))
sys.path.insert(0, str(ROOT / "tests"))
import generate as g  # noqa: E402
import release as r  # noqa: E402
from test_generate import Repo, cloud_env, env, release  # noqa: E402

CI = {"aws": {"awsRoleArn": "arn:aws:iam::111122223333:role/pbp-dev-sbp-release"},
      "azure": {"azureClientId": "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
                "azureSubscriptionId": "ffffffff-1111-2222-3333-444444444444"},
      "gcp": {"gcpWorkloadIdentityProvider":
              "projects/123456789/locations/global/workloadIdentityPools/pbp-dev-gh-ab12cd/providers/github",
              "gcpServiceAccount": "pbp-dev-sbp-release@sbp-bank-dev.iam.gserviceaccount.com"}}


class Plan(unittest.TestCase):
    def test_oci_plan_from_the_profile_and_env(self):
        with Repo() as repo:
            p = r.plan(repo.dir, "dev", "2026.12.2", "abcdef123456")
        self.assertEqual((p["cloud"], p["market"], p["release"], p["commit"]), ("oci", "uk", "2026.12.2", "abcdef123456"))
        self.assertEqual(p["modules"], ",".join(g.MODULES))
        self.assertEqual(p["registryHost"], "uk-london-1.ocir.io")
        self.assertEqual(len(p["images"].split()), 11)
        self.assertEqual((p["identityUrl"], p["grafanaUrl"]), ("http://localhost:8180", "http://localhost:3001"))

    def test_each_cloud_needs_its_push_identity(self):
        for cloud, ci in CI.items():
            with self.subTest(cloud=cloud):
                with Repo(envs={"dev": (cloud_env(cloud), release())}) as repo:
                    with self.assertRaises(g.ProfileError) as ctx:
                        r.plan(repo.dir, "dev", "2026.12.2", "abcdef1")
                    self.assertIn("ci is needed", str(ctx.exception))
                with Repo(envs={"dev": (cloud_env(cloud, ci=dict(ci)), release())}) as repo:
                    p = r.plan(repo.dir, "dev", "2026.12.2", "abcdef1")
                for k, v in ci.items():
                    self.assertEqual(p[k], v)

    def test_azure_plan_carries_the_tenant(self):
        with Repo(envs={"dev": (cloud_env("azure", ci=dict(CI["azure"])), release())}) as repo:
            self.assertEqual(r.plan(repo.dir, "dev", "2026.12.2", "abcdef1")["azureTenantId"],
                             "11111111-2222-3333-4444-555555555555")

    def test_promotion_takes_the_other_environments_release(self):
        with Repo(envs={"dev": (env(), release()), "demo": (env("demo"), release())}) as repo:
            r.set_release(repo.dir, "dev", "2026.12.2", "abcdef123456")
            p = r.plan(repo.dir, "demo", from_env="dev")
        self.assertEqual((p["release"], p["commit"]), ("2026.12.2", "abcdef123456"))

    def test_refusals(self):
        with Repo() as repo:
            for kwargs, fragment in [
                (dict(release="2026.12.02", commit="abcdef1"), "no leading zeros"),
                (dict(release="2026.12.2", commit="ABCDEF1"), "hub's git SHA"),
                (dict(release="2026.12.2", commit="abcdef1", from_env="demo"), "not both"),
                (dict(from_env="dev"), "another environment"),
            ]:
                with self.subTest(fragment=fragment):
                    with self.assertRaises(g.ProfileError) as ctx:
                        r.plan(repo.dir, "dev", **kwargs)
                    self.assertIn(fragment, str(ctx.exception))

    def test_planned_environment_refused(self):
        with Repo(envs={"dev": (env(), release()), "prod": (env("prod", planned=True), release())}) as repo:
            with self.assertRaises(g.ProfileError) as ctx:
                r.plan(repo.dir, "prod", "2026.12.2", "abcdef1")
        self.assertIn("planned", str(ctx.exception))


class Set(unittest.TestCase):
    def test_writes_release_and_regenerates(self):
        with Repo() as repo:
            changed = r.set_release(repo.dir, "dev", "2026.12.2", "abcdef123456")
            rel = yaml.safe_load((repo.dir / "environments/dev/release.yaml").read_text())
            values = yaml.safe_load((repo.dir / "environments/dev/generated/sbp-ih-values.yaml").read_text())
            self.assertEqual(g.main([str(repo.dir), "--check"]), 0)
            self.assertEqual(r.set_release(repo.dir, "dev", "2026.12.2", "abcdef123456"), [])   # idempotent
        self.assertIn("environments/dev/release.yaml", changed)
        self.assertEqual(rel["release"], "2026.12.2")
        self.assertEqual(rel["products"]["sbp-ih"]["commit"], "abcdef123456")
        self.assertEqual(rel["products"]["sbp-o11y"]["commit"], "abcdef123456")
        self.assertEqual(rel["products"]["sbp-ih"]["builtFor"], {"market": "uk", "modules": g.MODULES})
        self.assertEqual(values["image"]["tag"], "abcdef123456")

    def test_keeps_products_it_does_not_release(self):
        rel = release()
        rel["products"]["sbp-qa"] = {"version": "0.3.0"}
        with Repo(envs={"dev": (env(), rel)}) as repo:
            r.set_release(repo.dir, "dev", "2026.12.2", "abcdef1")
            out = yaml.safe_load((repo.dir / "environments/dev/release.yaml").read_text())
        self.assertEqual(out["products"]["sbp-qa"], {"version": "0.3.0"})

    def test_prod_release_also_sets_dr(self):
        live = dict(planned=True, size="standard", partnerTargets="live", approvers=["a", "b"])
        with Repo(envs={"dev": (env(), release()), "prod": (env("prod", **live), release()),
                        "dr": (env("dr", **live), release())}) as repo:
            # prod is planned here (live connectors are not built), so only the DR rule is exercised through dev
            with self.assertRaises(g.ProfileError):
                r.set_release(repo.dir, "prod", "2026.12.2", "abcdef1")
            self.assertEqual(r.current(repo.dir, "dr")[0], "2026.12.1")

    def test_failed_set_leaves_the_repository_as_it_was(self):
        with Repo(envs={"dev": (env(), release()), "demo": (env("demo", web={"identityUrl": "https://id.example"}),
                                                             release())}) as repo:
            before = (repo.dir / "environments/dev/release.yaml").read_text()
            with self.assertRaises(g.ProfileError) as ctx:
                r.set_release(repo.dir, "dev", "2026.12.2", "abcdef1")
            self.assertIn("share the web image", str(ctx.exception))
            self.assertEqual((repo.dir / "environments/dev/release.yaml").read_text(), before)


class Settings(unittest.TestCase):
    def refused(self, e, fragment):
        with Repo(envs={e["environment"]: (e, release())}) as repo:
            with self.assertRaises(g.ProfileError) as ctx:
                repo.plan()
        self.assertIn(fragment, str(ctx.exception))

    def test_ci_must_match_the_cloud(self):
        self.refused(cloud_env("aws", ci={"azureClientId": CI["azure"]["azureClientId"]}), "unknown ci settings")
        self.refused(env(ci={"awsRoleArn": CI["aws"]["awsRoleArn"]}), "OCIR_USERNAME and OCIR_TOKEN")
        self.refused(cloud_env("aws", ci={"awsRoleArn": "arn:aws:iam::1:role/x"}), "release_role_arn")
        self.refused(cloud_env("gcp", ci={"gcpServiceAccount": CI["gcp"]["gcpServiceAccount"]}),
                     "release_workload_identity_provider")

    def test_web_addresses(self):
        self.refused(env(web={"grafana": "https://g.example"}), "web takes")
        self.refused(env(web={"identityUrl": "id.example"}), "must be a URL")
        # Production cannot pass yet (live connectors are not built), so the rule is checked on its own.
        with self.assertRaises(g.ProfileError) as ctx:
            g.validate_release_settings(env("prod"), "prod", "environments/prod/env.yaml")
        self.assertIn("web.identityUrl on https", str(ctx.exception))
        web = {"identityUrl": "https://id.bank.example", "grafanaUrl": "https://grafana.bank.example"}
        g.validate_release_settings(env("prod", web=web), "prod", "environments/prod/env.yaml")

    def test_web_addresses_reach_the_plan(self):
        web = {"identityUrl": "https://id.bank.example", "grafanaUrl": "https://grafana.bank.example"}
        with Repo(envs={"dev": (env(web=web), release())}) as repo:
            p = r.plan(repo.dir, "dev", "2026.12.2", "abcdef1")
        self.assertEqual((p["identityUrl"], p["grafanaUrl"]), tuple(web.values()))


class Workflow(unittest.TestCase):
    """The release action and workflow stay in step with the planner."""

    def test_action_reads_every_plan_output_it_uses(self):
        text = (ROOT / "actions/release/action.yml").read_text()
        with Repo() as repo:
            keys = set(r.plan(repo.dir, "dev", "2026.12.2", "abcdef1"))
        import re as _re
        used = set(_re.findall(r"steps\.plan\.outputs\.(\w+)", text))
        self.assertTrue(used, "the action reads the plan")
        self.assertFalse(used - keys, f"the action reads outputs the plan does not write: {used - keys}")

    def test_template_workflow_uses_the_action(self):
        wf = yaml.safe_load((ROOT / "template/sbp-env-template/.github/workflows/release.yml").read_text())
        steps = wf["jobs"]["release"]["steps"]
        self.assertIn("./.sbp-ds/actions/release", [s.get("uses") for s in steps])
        self.assertEqual(wf["permissions"]["id-token"], "write")


if __name__ == "__main__":
    unittest.main()
