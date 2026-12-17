# Start OutageLab on a local Kubernetes cluster (kind) on Windows.
# Needs Docker Desktop running, plus kind, kubectl and helm:
#   winget install Kubernetes.kind Kubernetes.kubectl Helm.Helm
# Usage (from the outagelab folder):  .\scripts\k8s-up.ps1
$ErrorActionPreference = "Stop"
$Image = "ghcr.io/kavyashree2010/outagelab:latest"

# A cluster made by an older version lacks the monitoring ports, so recreate it once.
if ((kind get clusters | Select-String -Quiet "^outagelab$") -and
    -not (docker port outagelab-control-plane | Select-String -Quiet "30030")) {
    Write-Host "Cluster is missing the monitoring ports; recreating it..."
    kind delete cluster --name outagelab
}

if (-not (kind get clusters | Select-String -Quiet "^outagelab$")) {
    Write-Host "1/5 Creating the kind cluster..."
    kind create cluster --config deploy/kind/cluster.yaml
} else { Write-Host "1/5 Cluster already exists" }

Write-Host "2/5 Building the image and loading it into the cluster..."
docker build -t $Image .
kind load docker-image $Image --name outagelab

Write-Host "3/5 Installing metrics-server (needed for autoscaling)..."
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
kubectl patch deployment metrics-server -n kube-system --type=json `
  -p '[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]' 2>$null

Write-Host "4/5 Installing OutageLab with Helm..."
helm upgrade --install outagelab deploy/helm/outagelab --namespace outagelab --create-namespace --wait --timeout 10m

Write-Host "5/5 Done."
kubectl get pods -n outagelab
Write-Host "`nShop:       http://localhost:8001/docs"
Write-Host "Grafana:    http://localhost:3000"
Write-Host "Prometheus: http://localhost:9090/alerts"
Write-Host "Incidents:  http://localhost:8004/incidents"
Write-Host "Traffic:    python simulator/simulate.py --rps 20"
