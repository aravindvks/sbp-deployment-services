{{- define "sbpds.name" -}}sbp-ds-control-plane{{- end -}}
{{- define "sbpds.labels" -}}
app.kubernetes.io/name: {{ include "sbpds.name" . }}
app.kubernetes.io/part-of: sbp-deployment-services
app.kubernetes.io/version: {{ .Values.image.tag | quote }}
{{- end -}}
