#!/usr/bin/env python3
"""Copy the hub files the tests compare against into tests/fixtures/hub.

  python3 scripts/refresh-hub-fixtures.py <checkout of sutherland-banking-platform>

Run it when the hub's chart values or CI test banks change, then run the tests and commit.
"""
import pathlib
import shutil
import subprocess
import sys

hub = pathlib.Path(sys.argv[1]).resolve()
dest = pathlib.Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "hub"
for src, name in [("deploy/helm/pbp/values.yaml", "values.yaml"),
                  ("deploy/helm/pbp/values-demo.yaml", "values-demo.yaml"),
                  ("deploy/helm/pbp/values-aws.yaml", "values-aws.yaml"),
                  ("deploy/helm/pbp/values-azure.yaml", "values-azure.yaml"),
                  ("deploy/helm/pbp/values-gcp.yaml", "values-gcp.yaml"),
                  ("infra/observability/otel-collector.yaml", "otel-collector.yaml"),
                  (".github/workflows/build.yml", "build.yml")]:
    shutil.copyfile(hub / src, dest / name)
sha = subprocess.check_output(["git", "-C", str(hub), "rev-parse", "HEAD"], text=True).strip()
(dest / "SOURCE").write_text(f"aravindvks/sutherland-banking-platform@{sha}\n")
print(f"fixtures from {sha}")
