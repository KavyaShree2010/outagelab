"""Pod killer: deletes one random running store pod, like a machine dying.

Runs inside the cluster as a Kubernetes Job or CronJob. It talks to the Kubernetes API
directly, using the identity (service account token) Kubernetes gives the pod.
It is only allowed to list and delete pods in its own namespace (see the chart's Role).

Usage (inside the cluster):  python chaos/pod_killer.py payments,inventory
"""

import random
import sys
from pathlib import Path

import httpx

SA_DIR = Path("/var/run/secrets/kubernetes.io/serviceaccount")
API = "https://kubernetes.default.svc"


def main():
    targets = sys.argv[1].split(",") if len(sys.argv) > 1 else ["payments"]
    token = (SA_DIR / "token").read_text()
    namespace = (SA_DIR / "namespace").read_text()
    client = httpx.Client(
        base_url=API,
        headers={"Authorization": f"Bearer {token}"},
        verify=str(SA_DIR / "ca.crt"),  # trust only the cluster's own certificate
        timeout=10,
    )

    selector = f"app.kubernetes.io/component in ({','.join(targets)})"
    pods = client.get(
        f"/api/v1/namespaces/{namespace}/pods", params={"labelSelector": selector}
    ).json()["items"]
    running = [p for p in pods if p["status"].get("phase") == "Running"]
    if not running:
        sys.exit(f"no running pods found for {targets}")

    victim = random.choice(running)["metadata"]["name"]
    r = client.delete(f"/api/v1/namespaces/{namespace}/pods/{victim}")
    r.raise_for_status()
    print(f"killed pod {victim}; Kubernetes will replace it")


if __name__ == "__main__":
    main()
