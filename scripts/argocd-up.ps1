# Switch the local cluster to GitOps: Argo CD deploys OutageLab from GitHub.
# Run .\scripts\k8s-up.ps1 first (it creates the cluster).
# Usage:  .\scripts\argocd-up.ps1
$ErrorActionPreference = "Stop"
$ArgoVersion = "v3.6.7"

Write-Host "1/4 Removing the Helm-installed copy (Argo CD will manage it from now on)..."
helm uninstall outagelab -n outagelab 2>$null

Write-Host "2/4 Installing Argo CD $ArgoVersion..."
kubectl create namespace argocd --dry-run=client -o yaml | kubectl apply -f -
kubectl apply -n argocd --server-side --force-conflicts -f "https://raw.githubusercontent.com/argoproj/argo-cd/$ArgoVersion/manifests/install.yaml"
kubectl wait -n argocd --for=condition=Available deployment/argocd-server --timeout=300s

Write-Host "3/4 Registering the OutageLab application..."
kubectl apply -f deploy/argocd/application.yaml

Write-Host "4/4 Done. Argo CD is syncing from GitHub."
$pw = kubectl -n argocd get secret argocd-initial-admin-secret -o jsonpath="{.data.password}"
Write-Host "Argo CD login: admin / $([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($pw)))"
Write-Host "Open the UI:   kubectl port-forward svc/argocd-server -n argocd 8080:443   then https://localhost:8080"
