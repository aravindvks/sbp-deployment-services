"""Tests for the Terraform runner's checks and plan summary (generator/infra.py).

Run: python3 -m unittest discover -s tests -v
"""
import copy
import json
import pathlib
import sys
import tempfile
import unittest

import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "generator"))
sys.path.insert(0, str(ROOT / "tests"))
import generate as g  # noqa: E402
import infra  # noqa: E402
from test_generate import Repo, cloud_env, release  # noqa: E402

TEMPLATE = ROOT / "template/sbp-env-template"


def plan(*changes, sensitive_password="s3cret-1"):
    """A `terraform show -json` plan with these (address, type, actions) changes, plus one secret value."""
    rcs = [{"address": a, "type": t, "change": {"actions": acts, "after": {"name": a}, "after_unknown": {},
                                                 "after_sensitive": {}}} for a, t, acts in changes]
    rcs.append({"address": "oci_psql_db_system.pg", "type": "oci_psql_db_system",
                "change": {"actions": ["no-op"], "after": {"password": sensitive_password}, "after_sensitive": {"password": True}}})
    rcs.append({"address": "oci_vault_secret.db", "type": "oci_vault_secret",
                "change": {"actions": ["update"], "after": {"content": sensitive_password, "name": "db"},
                           "after_unknown": {}, "after_sensitive": {"content": True}}})
    return {"terraform_version": "1.9.8", "resource_changes": rcs}


class Check(unittest.TestCase):
    def test_template(self):
        out = infra.check(TEMPLATE, "nonprod")
        self.assertEqual((out["cloud"], out["module"]), ("oci", "infra/terraform/oci"))
        self.assertIn("TF_NONPROD_POSTGRES_PASSWORD", out["secrets"].split())
        self.assertIn("OCI_NONPROD_KEY", out["secrets"].split())
        self.assertEqual(out["region"], "uk-london-1")

    def write(self, repo, cluster, doc):
        d = repo.dir / "infra" / cluster
        d.mkdir(parents=True, exist_ok=True)
        (d / "infrastructure.yaml").write_text(yaml.safe_dump(doc))

    def base(self, cluster="dev", cloud="oci"):
        doc = yaml.safe_load((TEMPLATE / "infra/nonprod/infrastructure.yaml").read_text())
        doc.update(cluster=cluster, cloud=cloud)
        doc["variables"]["env"] = cluster
        return doc

    def refused(self, doc, fragment, envs=None, cluster="dev"):
        with Repo(envs=envs or {"dev": (cloud_env("oci"), release())}) as repo:
            self.write(repo, cluster, doc)
            with self.assertRaises(g.ProfileError) as ctx:
                infra.check(repo.dir, cluster)
        self.assertIn(fragment, str(ctx.exception))

    def test_secrets_never_in_git(self):
        doc = self.base()
        doc["variables"]["postgres_password"] = "x"
        self.refused(doc, "TF_DEV_POSTGRES_PASSWORD")
        doc = self.base()
        doc["variables"]["some_api_key"] = "x"
        self.refused(doc, "secrets never enter Git")

    def test_cluster_must_hold_an_environment_on_that_cloud(self):
        self.refused(self.base(cluster="nowhere"), "no environment runs in cluster", cluster="nowhere")
        self.refused(self.base(cloud="aws"), "cloud must match")

    def test_backend_and_env_name(self):
        doc = self.base()
        doc["backend"]["access_key"] = "x"
        self.refused(doc, "unknown backend settings ['access_key']")
        doc = self.base()
        doc["variables"]["env"] = "prod"
        self.refused(doc, "variables.env must be the cluster's name")

    def test_runner_identity_per_cloud(self):
        doc = self.base(cloud="aws")
        doc["backend"] = {"bucket": "b", "key": "k", "region": "eu-west-2"}
        envs = {"dev": (cloud_env("aws"), release())}
        self.refused(doc, "runner.awsRoleArn is required", envs=envs)
        doc["runner"] = {"awsRoleArn": "arn:aws:iam::111122223333:role/pbp-dev-terraform"}
        with Repo(envs=envs) as repo:
            self.write(repo, "dev", doc)
            self.assertEqual(infra.check(repo.dir, "dev")["awsRoleArn"], doc["runner"]["awsRoleArn"])
        oci = self.base()
        oci["runner"] = {"awsRoleArn": "arn:aws:iam::111122223333:role/x"}
        self.refused(oci, "OCI signs in with the GitHub secrets")

    def test_prepare_writes_tfvars_and_backend(self):
        with tempfile.TemporaryDirectory() as module:
            infra.prepare(TEMPLATE, "nonprod", module)
            tfvars = json.loads((pathlib.Path(module) / "terraform.tfvars.json").read_text())
            backend = (pathlib.Path(module) / "backend.hcl").read_text()
        self.assertEqual(tfvars["env"], "nonprod")
        self.assertNotIn("postgres_password", tfvars)
        self.assertIn('bucket = "pbp-terraform-state"', backend)
        self.assertIn("skip_region_validation = true", backend)
        self.assertIn('endpoints = { s3 = "https://NAMESPACE.compat.objectstorage.uk-london-1.oraclecloud.com" }', backend)


class Summary(unittest.TestCase):
    def test_counts_and_no_values(self):
        s = infra.summarize(plan(("oci_core_vcn.main", "oci_core_vcn", ["create"]),
                                 ("oci_containerengine_cluster.oke", "oci_containerengine_cluster", ["delete", "create"]),
                                 ("oci_core_subnet.old", "oci_core_subnet", ["delete"])))
        self.assertEqual(s["counts"], {"add": 1, "change": 1, "destroy": 1, "replace": 1})
        self.assertEqual(s["destroysOrReplaces"], 2)
        self.assertEqual(s["protected"], ["oci_containerengine_cluster.oke"])
        self.assertNotIn("s3cret", json.dumps(s), "the summary holds no secret value")
        self.assertNotIn("oci_psql_db_system.pg", [r["address"] for r in s["resources"]], "no-op left out")

    def test_fingerprint_follows_changes_not_secrets(self):
        a = plan(("oci_core_vcn.main", "oci_core_vcn", ["create"]))
        self.assertEqual(infra.summarize(a)["fingerprint"], infra.summarize(copy.deepcopy(a))["fingerprint"])
        other_secret = plan(("oci_core_vcn.main", "oci_core_vcn", ["create"]), sensitive_password="different")
        self.assertEqual(infra.summarize(a)["fingerprint"], infra.summarize(other_secret)["fingerprint"],
                         "secret values are masked before the fingerprint")
        more = plan(("oci_core_vcn.main", "oci_core_vcn", ["create"]), ("oci_core_subnet.x", "oci_core_subnet", ["create"]))
        self.assertNotEqual(infra.summarize(a)["fingerprint"], infra.summarize(more)["fingerprint"])
        changed = copy.deepcopy(a)
        changed["resource_changes"][0]["change"]["after"]["name"] = "renamed"
        self.assertNotEqual(infra.summarize(a)["fingerprint"], infra.summarize(changed)["fingerprint"])

    def test_compare(self):
        approved = infra.summarize(plan(("oci_core_vcn.main", "oci_core_vcn", ["create"])))
        self.assertTrue(infra.compare(approved, plan(("oci_core_vcn.main", "oci_core_vcn", ["create"])))[0])
        self.assertFalse(infra.compare(approved, plan(("oci_core_vcn.main", "oci_core_vcn", ["delete"])))[0])

    def test_markdown(self):
        s = infra.summarize(plan(("oci_objectstorage_bucket.archive", "oci_objectstorage_bucket", ["delete"])))
        md = infra.markdown(s, "nonprod")
        self.assertIn("cluster **nonprod**", md)
        self.assertIn("two approvers", md)
        self.assertIn("`oci_objectstorage_bucket.archive`", md)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            p = pathlib.Path(d)
            (p / "plan.json").write_text(json.dumps(plan(("oci_core_vcn.main", "oci_core_vcn", ["create"]))))
            self.assertEqual(infra.main(["summarize", str(p / "plan.json"), str(p / "s.json"), "--markdown", str(p / "s.md"),
                                         "--cluster", "nonprod"]), 0)
            self.assertEqual(infra.main(["compare", str(p / "s.json"), str(p / "plan.json")]), 0)
            (p / "plan2.json").write_text(json.dumps(plan(("oci_core_vcn.main", "oci_core_vcn", ["update"]))))
            self.assertEqual(infra.main(["compare", str(p / "s.json"), str(p / "plan2.json")]), 1)


class Workflow(unittest.TestCase):
    def test_runner_action_reads_only_what_check_writes(self):
        import re
        text = (ROOT / "actions/terraform/action.yml").read_text()
        keys = set(infra.check(TEMPLATE, "nonprod"))
        used = set(re.findall(r"steps\.check\.outputs\.(\w+)", text))
        self.assertFalse(used - keys, f"unknown outputs {used - keys}")

    def test_template_workflow(self):
        wf = yaml.safe_load((TEMPLATE / ".github/workflows/terraform.yml").read_text())
        on = wf[True] if True in wf else wf["on"]
        self.assertEqual(on["push"]["paths"], ["infra/*/plan.json"])
        self.assertEqual(wf["jobs"]["apply"]["steps"][-1]["with"]["mode"], "apply")


if __name__ == "__main__":
    unittest.main()
