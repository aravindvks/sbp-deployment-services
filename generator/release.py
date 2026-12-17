#!/usr/bin/env python3
"""SBP Deployment Services (SBP-DS): plan and record a release of one environment.

Used by the release workflow (actions/release), and through it by the CLI and the control plane. Nothing here
deploys: it says what to build and where to push, then writes release.yaml and the generated files, which a pull
request carries to main, where Argo CD picks them up.

  release.py plan <repo> <env> [--release V --commit SHA | --from-env E] [--github-output]
      what the release needs: cloud, registry, chart registry, market, modules, web addresses, push identity
  release.py set <repo> <env> --release V --commit SHA
      write environments/<env>/release.yaml (and DR's, when <env> is prod), then regenerate; prints changed files
  release.py current <repo> <env>
      the release and hub commit an environment runs now

Standard library plus PyYAML.
"""
import argparse
import json
import os
import pathlib
import re
import sys

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import generate as g  # noqa: E402

IMAGES = ["bff", "orchestrator", "mapping-service", "ehi-responder", "essence-adapter", "thredd-adapter",
          "atfinity-adapter", "credit-adapter", "recon-service", "vendor-simulator", "web"]
COMMIT = re.compile(r"[0-9a-f]{7,40}")


def env_dir(repo, env):
    return pathlib.Path(repo) / "environments" / env


def current(repo, env):
    r = g.load(env_dir(repo, env) / "release.yaml")
    return r["release"], r["products"]["sbp-ih"]["commit"]


def plan(repo, env, release=None, commit=None, from_env=None):
    repo = pathlib.Path(repo)
    profile = g.load(repo / "bank-profile.yaml")
    g.validate_profile(profile)
    settings = g.load(repo / "sbp-ds.yaml")
    g.validate_settings(settings)
    where = f"environments/{env}/env.yaml"
    e = g.load(env_dir(repo, env) / "env.yaml")
    g.need(not e.get("planned"), where, "this environment is planned: nothing to release to it yet")
    g.validate_env(e, env, profile, where)
    if from_env:
        g.need(not (release or commit), "release", "give --from-env, or --release and --commit, not both")
        g.need(from_env != env, "release", "promote from another environment")
        release, commit = current(repo, from_env)
    g.need(isinstance(release, str) and g.SEMVER.fullmatch(release), "release",
           "release must be a version like 2026.12.1 (no leading zeros): the hub chart's version")
    g.need(isinstance(commit, str) and COMMIT.fullmatch(commit), "release",
           "commit must be the hub's git SHA (7 to 40 lower-case hex characters): the images' tag")
    charts = g.env_charts(settings, e)
    g.need(charts.get("oci"), where, "the release workflow pushes the chart to an OCI registry (charts.oci: true)")
    ci = e.get("ci") or {}
    if e["cloud"] != "oci":
        g.need(ci, where, f"ci is needed to push from the release workflow on {e['cloud']}: add the push identity "
                          "from the hub's Terraform (release_github_repository), see docs/release.md")
    web = g.web_urls(e)
    return {
        "environment": env, "release": release, "commit": commit, "cloud": e["cloud"], "region": e["region"],
        "registry": e["registry"], "registryHost": g.registry_host(e["registry"]),
        "charts": charts["url"], "chartsHost": g.registry_host(charts["url"]),
        "market": profile["market"], "modules": ",".join(profile["modules"]),
        "images": " ".join(IMAGES), "identityUrl": web["identityUrl"], "grafanaUrl": web["grafanaUrl"],
        "awsRoleArn": ci.get("awsRoleArn", ""),
        "azureClientId": ci.get("azureClientId", ""), "azureSubscriptionId": ci.get("azureSubscriptionId", ""),
        "azureTenantId": (e.get("azure") or {}).get("tenantId", ""),
        "gcpWorkloadIdentityProvider": ci.get("gcpWorkloadIdentityProvider", ""),
        "gcpServiceAccount": ci.get("gcpServiceAccount", ""),
    }


def release_text(release, commit, profile, others=None):
    mods = ", ".join(profile["modules"])
    text = (
        "# What this environment runs. Written by SBP-DS's release workflow (generator/release.py set);\n"
        "# promotion and rollback are pull requests that change it.\n"
        f"apiVersion: {g.API_VERSION}\n"
        "kind: Release\n"
        f"release: \"{release}\"\n"
        "products:\n"
        "  sbp-ih:\n"
        f"    commit: {commit}    # images are tagged with this SHA; the chart is packaged from it\n"
        "    builtFor:                                         # what the images were built with; must match the profile\n"
        f"      market: {profile['market']}\n"
        f"      modules: [{mods}]\n"
        "  sbp-o11y:\n"
        f"    commit: {commit}    # O11y lives in the hub chart today\n"
    )
    if others:                                               # products SBP-DS does not release yet (sbp-qa)
        dumped = yaml.safe_dump(others, sort_keys=False, default_flow_style=False)
        text += "".join(f"  {line}\n" for line in dumped.splitlines())
    return text


def set_release(repo, env, release, commit, hub_values_demo=None):
    repo = pathlib.Path(repo)
    plan(repo, env, release, commit)                          # the same checks as the workflow's plan
    profile = g.load(repo / "bank-profile.yaml")
    targets = [env] + (["dr"] if env == "prod" and (env_dir(repo, "dr") / "env.yaml").exists() else [])
    before = {}
    for t in targets:
        path = env_dir(repo, t) / "release.yaml"
        old = g.load(path) if path.exists() else {}
        others = {k: v for k, v in (old.get("products") or {}).items() if k not in ("sbp-ih", "sbp-o11y")}
        before[path] = path.read_text() if path.exists() else None
        path.write_text(release_text(release, commit, profile, others or None))
    try:
        out, _ = g.plan(repo, hub_values_demo or g.default_hub_values_demo())
    except g.ProfileError:
        for path, text in before.items():                     # leave the repository as it was
            if text is None:
                path.unlink()
            else:
                path.write_text(text)
        raise
    changed = [str(p.relative_to(repo)) for p, t in before.items() if p.read_text() != t]
    for f in g.no_longer_generated(repo, out):
        f.unlink()
        changed.append(str(f.relative_to(repo)))
    for path, text in out.items():
        if not path.exists() or path.read_text() != text:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
            changed.append(str(path.relative_to(repo)))
    return changed


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    s = sub.add_parser("set")
    c = sub.add_parser("current")
    for x in (p, s, c):
        x.add_argument("repo")
        x.add_argument("env")
    for x in (p, s):
        x.add_argument("--release")
        x.add_argument("--commit")
    p.add_argument("--from-env")
    p.add_argument("--github-output", action="store_true", help="also append key=value lines to $GITHUB_OUTPUT")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "plan":
            result = plan(a.repo, a.env, a.release or None, a.commit or None, a.from_env or None)
            print(json.dumps(result, indent=2))
            if a.github_output:
                with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                    for k, v in result.items():
                        f.write(f"{k}={v}\n")
        elif a.cmd == "set":
            for path in set_release(a.repo, a.env, a.release, a.commit):
                print(path)
        else:
            rel, commit = current(a.repo, a.env)
            print(json.dumps({"release": rel, "commit": commit}))
    except g.ProfileError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
