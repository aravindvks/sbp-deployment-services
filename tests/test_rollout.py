"""Tests for progressive rollout (step 7): env.yaml `rollout`, the Argo Rollouts add-on, the Rollouts that take over the
hub's Deployments, their checks and autoscalers.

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
from test_generate import NONPROD, Repo, env, profile, release  # noqa: E402

ROLLOUT = {"services": ["bff", "mapping-service", "web"]}


def files(envs, prof=None):
    with Repo(prof, envs) as repo:
        return repo.plan(everything=True)[0]


def kinds(docs, kind):
    return [d for d in docs if d["kind"] == kind]


class Generated(unittest.TestCase):
    def setUp(self):
        self.f = files({"dev": (env(), release()), "demo": (env("demo", rollout=dict(ROLLOUT)), release())})

    def test_rollouts_take_over_the_hubs_deployments(self):
        docs = self.f[f"{NONPROD}/rollouts/demo/rollouts.yaml"]
        rollouts = {d["metadata"]["name"]: d for d in kinds(docs, "Rollout")}
        self.assertEqual(sorted(rollouts), ["bff", "mapping-service", "web"])
        bff = rollouts["bff"]
        self.assertEqual(bff["metadata"]["namespace"], "pbp-demo")
        self.assertEqual(bff["spec"]["workloadRef"], {"apiVersion": "apps/v1", "kind": "Deployment", "name": "bff",
                                                      "scaleDown": "progressively"})
        self.assertEqual(bff["spec"]["strategy"]["canary"]["steps"], [
            {"setWeight": 20}, {"pause": {"duration": "5m"}}, {"setWeight": 50}, {"pause": {"duration": "5m"}}])
        self.assertEqual(bff["spec"]["strategy"]["canary"]["analysis"]["args"], [{"name": "service", "value": "bff"}])

    def test_checks_read_this_namespace_and_never_fail_on_no_traffic(self):
        tpl = kinds(self.f[f"{NONPROD}/rollouts/demo/rollouts.yaml"], "AnalysisTemplate")[0]
        errors, burn = tpl["spec"]["metrics"]
        self.assertIn('namespace="pbp-demo"', errors["provider"]["prometheus"]["query"])
        self.assertTrue(errors["provider"]["prometheus"]["query"].endswith("or vector(0)"))
        self.assertIn("clamp_min", errors["provider"]["prometheus"]["query"], "0/0 would be NaN, and NaN fails")
        self.assertEqual(errors["successCondition"], "result[0] < 0.02")
        self.assertEqual(burn["successCondition"], "result[0] < 0.072")
        self.assertEqual(errors["provider"]["prometheus"]["address"], g.PROMETHEUS)

    def test_autoscaling_moves_from_the_chart_to_the_rollout(self):
        values = self.f["environments/demo/generated/sbp-ih-values.yaml"][0]
        demo = yaml.safe_load((ROOT / "tests/fixtures/hub/values-demo.yaml").read_text())["services"]
        for svc in ROLLOUT["services"]:
            self.assertEqual(values["services"][svc]["max"], demo[svc]["min"], f"{svc}: the chart's HPA is off")
        hpas = {d["metadata"]["name"]: d for d in kinds(self.f[f"{NONPROD}/rollouts/demo/rollouts.yaml"], "HorizontalPodAutoscaler")}
        self.assertEqual(hpas["bff-rollout"]["spec"]["scaleTargetRef"], {"apiVersion": "argoproj.io/v1alpha1", "kind": "Rollout", "name": "bff"})
        self.assertEqual((hpas["bff-rollout"]["spec"]["minReplicas"], hpas["bff-rollout"]["spec"]["maxReplicas"]),
                         (demo["bff"]["min"], demo["bff"]["max"]))
        dev = self.f["environments/dev/generated/sbp-ih-values.yaml"][0]
        self.assertNotEqual(dev["services"]["bff"].get("max"), dev["services"]["bff"].get("min"), "dev has no rollout")

    def test_argo_cd_ignores_replicas_only_where_rollouts_own_them(self):
        demo = self.f[f"{NONPROD}/apps/app-demo-sbp-ih.yaml"][0]["spec"]
        self.assertEqual(demo["ignoreDifferences"], [{"group": "apps", "kind": "Deployment", "jsonPointers": ["/spec/replicas"]}])
        self.assertIn("RespectIgnoreDifferences=true", demo["syncPolicy"]["syncOptions"])
        dev = self.f[f"{NONPROD}/apps/app-dev-sbp-ih.yaml"][0]["spec"]
        self.assertNotIn("ignoreDifferences", dev)

    def test_rollouts_application_after_the_hub(self):
        app = self.f[f"{NONPROD}/apps/rollouts-demo.yaml"][0]
        self.assertEqual(app["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"], "1")
        self.assertEqual(app["spec"]["source"]["path"], f"{NONPROD}/rollouts/demo")
        self.assertEqual(app["spec"]["destination"]["namespace"], "pbp-demo")
        self.assertNotIn(f"{NONPROD}/apps/rollouts-dev.yaml", self.f)

    def test_controller_is_a_cluster_addon(self):
        addons = {d["metadata"]["labels"]["sbp.sutherland/addon"]: d for d in self.f[f"{NONPROD}/apps/addons.yaml"]}
        ctl = addons["argo-rollouts"]
        self.assertEqual(ctl["spec"]["source"]["targetRevision"], g.ADDON_CHARTS["argo-rollouts"][2])
        self.assertEqual(ctl["spec"]["destination"]["namespace"], "argo-rollouts")
        self.assertEqual(ctl["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"], "-2")
        platform = [d for d in self.f[f"{NONPROD}/apps/projects.yaml"] if d["metadata"]["name"].endswith("-platform")][0]
        self.assertIn({"server": g.IN_CLUSTER, "namespace": "argo-rollouts"}, platform["spec"]["destinations"])

    def test_without_rollout_nothing_changes(self):
        f = files({"dev": (env(), release())})
        self.assertFalse([p for p in f if "rollouts" in p])
        addons = [d["metadata"]["labels"]["sbp.sutherland/addon"] for d in f[f"{NONPROD}/apps/addons.yaml"]]
        self.assertNotIn("argo-rollouts", addons)


class Refusals(unittest.TestCase):
    def refused(self, rollout, fragment, prof=None, **over):
        with Repo(prof, {"dev": (env(rollout=rollout, **over), release())}) as repo:
            with self.assertRaises(g.ProfileError) as ctx:
                repo.plan()
        self.assertIn(fragment, str(ctx.exception))

    def test_services(self):
        self.refused({"services": []}, "rollout.services must list")
        self.refused({"services": ["bff", "bff"]}, "each once")
        self.refused({"services": ["vendor-simulator"]}, "unknown ['vendor-simulator']")
        no_cards = profile(modules=["onboarding", "payments", "compliance"])
        self.refused({"services": ["ehi-responder"]}, "not deployed for this bank's modules", prof=no_cards)

    def test_steps_and_limits(self):
        self.refused({"services": ["bff"], "steps": [50, 20]}, "rising percentages")
        self.refused({"services": ["bff"], "steps": [100]}, "rising percentages")
        self.refused({"services": ["bff"], "pauseMinutes": 0}, "pauseMinutes")
        self.refused({"services": ["bff"], "maxErrorRatio": 2}, "maxErrorRatio")
        self.refused({"services": ["bff"], "canary": True}, "unknown rollout settings")

    def test_needs_the_clusters_prometheus(self):
        self.refused({"services": ["bff"]}, "needs the in-cluster observability stack", addons={"o11yStack": False})


class Template(unittest.TestCase):
    def test_demo_shows_rollout(self):
        demo = yaml.safe_load((ROOT / "template/sbp-env-template/environments/demo/env.yaml").read_text())
        self.assertEqual(demo["rollout"]["services"], ["bff", "mapping-service", "web"])
        self.assertTrue((ROOT / f"template/sbp-env-template/{NONPROD}/rollouts/demo/rollouts.yaml").exists())


if __name__ == "__main__":
    unittest.main()
