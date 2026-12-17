# Argo CD

SBP-DS step 2 adds the ApplicationSet here: one Argo CD application per product per environment, rendering the
hub chart (`deploy/helm/pbp`) with `values-<cloud>.yaml` from the chart, then
`environments/<env>/generated/sbp-ih-values.yaml` and `sbp-o11y-values.yaml`. Argo CD runs inside the bank's own
cluster and pulls from this repository; nothing pushes into the cluster.
