# Progressive rollout (step 7)

Internal. With `rollout` in an environment's env.yaml, a release reaches the chosen hub services step by step
instead of all at once, and goes back by itself if they get worse.

## What happens

1. The release pull request is merged (the gates as before). Argo CD updates the hub's Deployments.
2. For each service in `rollout.services`, Argo Rollouts runs the new version on 20% of the service's pods, waits
   `pauseMinutes`, then 50%, waits again, then all (`rollout.steps`).
3. From the first step until the end, every minute, two checks run against the cluster's Prometheus:

   | Check | Fails when |
   | --- | --- |
   | The service's HTTP error ratio in this environment's namespace (5xx over all requests, 2 minutes) | above `maxErrorRatio` (default 2%) |
   | The journeys' SLO error ratio (`slo:error_ratio:rate5m`, from SBP-O11y) | above 7.2%: 14.4 times the 0.5% error budget, the hub's fast-burn alert |

   No traffic counts as no errors: a quiet environment does not fail a release.
4. One failed check aborts the Rollout: the service goes back to the version it ran before, by itself, and Argo
   Rollouts marks it Degraded. Git still says the new release: roll back the release (`sbp-ds rollback`) or fix
   forward with a new one.

## How it is built

No change to the hub's chart. SBP-DS generates, per environment, into `argocd/clusters/<cluster>/rollouts/<env>/`:

- a **Rollout** per service that takes over the hub's Deployment (`workloadRef`, scaled down as the Rollout scales up);
- the **AnalysisTemplate** `sbp-canary` with the two checks;
- an **autoscaler** per service that targets the Rollout. The chart's own autoscaler for those services is switched off
  in the generated values (`max` equal to `min`), so the two never fight.

The hub's Argo CD Application ignores the Deployments' replica counts (`ignoreDifferences`), which Argo Rollouts
now owns. The Argo Rollouts controller (chart 2.44.1) is a cluster add-on, in namespace `argo-rollouts`, added only to
clusters with a `rollout` environment.

The checks need the in-cluster observability stack (`addons.o11yStack`, the default with the open-source O11y
backend). The web app (nginx) has no HTTP metrics of its own: only the journey check applies to it. On a cluster
shared by two environments the journey check sees both.

## Watching and steering

```bash
kubectl argo rollouts get rollout bff -n pbp-demo --watch        # the kubectl plugin
kubectl argo rollouts promote bff -n pbp-demo                    # skip the current pause
kubectl argo rollouts abort bff -n pbp-demo                      # go back now
```

Argo CD's screen shows each Rollout's steps too. Promoting or aborting by hand changes nothing in Git.

## Not run yet

Tested: the generated Rollouts, checks, autoscalers and Applications (11 unit tests). Never run on a real cluster.
The template's demo environment shows it for bff, mapping-service and web.
