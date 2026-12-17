#!/usr/bin/env bash
# Start OutageLab on a local Kubernetes cluster (kind). Linux/macOS/CI version of k8s-up.ps1.
set -euo pipefail
IMAGE="ghcr.io/kavyashree2010/outagelab:latest"

if ! kind get clusters | grep -qx outagelab; then
  echo "1/4 Creating the kind cluster..."
  kind create cluster --config deploy/kind/cluster.yaml
fi
echo "2/4 Building the image and loading it into the cluster..."
docker build -t "$IMAGE" .
kind load docker-image "$IMAGE" --name outagelab
echo "3/4 Installing metrics-server..."
kubectl apply -f https://github.com/kubernetes-sigs/metrics-server/releases/latest/download/components.yaml
kubectl patch deployment metrics-server -n kube-system --type=json \
  -p '[{"op":"add","path":"/spec/template/spec/containers/0/args/-","value":"--kubelet-insecure-tls"}]' || true
echo "4/4 Installing OutageLab with Helm..."
helm upgrade --install outagelab deploy/helm/outagelab --namespace outagelab --create-namespace --wait --timeout 5m
kubectl get pods -n outagelab
