{{/* Labels every OutageLab resource carries */}}
{{- define "outagelab.labels" -}}
app.kubernetes.io/part-of: outagelab
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{/* The image every container runs */}}
{{- define "outagelab.image" -}}
{{ .Values.image.repository }}:{{ .Values.image.tag }}
{{- end }}
