#!/usr/bin/env python3
"""Render the Kubernetes resources that run a Context Mesh MCP server.

Prints a KonnectGatewayControlPlane mirror, an MCPServer and an MCPServerDataPlane.
The Code Mode server's CPU and memory are explicit so the benchmark can state
exactly what the Context Mesh arm was given.
"""
import argparse

TEMPLATE = """\
kind: KonnectGatewayControlPlane
apiVersion: konnect.konghq.com/v1alpha2
metadata:
  name: control-plane-{cp_id}
  namespace: {namespace}
spec:
  source: Mirror
  mirror:
    konnect:
      id: {cp_id}
  konnect:
    authRef:
      name: {auth_ref}
---
kind: MCPServer
apiVersion: konnect.konghq.com/v1alpha1
metadata:
  name: {name}
  namespace: {namespace}
spec:
  source: Mirror
  mirror:
    konnect:
      id: {mcp_id}
  controlPlaneRef:
    type: konnectNamespacedRef
    konnectNamespacedRef:
      name: control-plane-{cp_id}
---
kind: MCPServerDataPlane
apiVersion: mcp.konghq.com/v1alpha1
metadata:
  name: {name}-dataplane
  namespace: {namespace}
spec:
  mcpServerRef:
    type: konnectNamespacedRef
    konnectNamespacedRef:
      name: {name}
  deployment:
    replicas: {replicas}
    podTemplateSpec:
      spec:
{node_selector}        containers:
        - name: mcp-server
          resources:
            requests:
              memory: "{memory}"
              cpu: "{cpu}"
            limits:
              memory: "{memory}"
              cpu: "{cpu}"
        - name: init-mcp-server
          resources:
            requests:
              memory: "64Mi"
              cpu: "50m"
            limits:
              memory: "128Mi"
              cpu: "100m"
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--name", required=True)
    ap.add_argument("--mcp-id", required=True)
    ap.add_argument("--control-plane-id", required=True)
    ap.add_argument("--namespace", default="kong")
    ap.add_argument("--auth-ref", default="konnect-api-auth")
    ap.add_argument("--replicas", type=int, default=1)
    ap.add_argument("--cpu", default="2")
    ap.add_argument("--memory", default="2Gi")
    ap.add_argument("--node-group", help="EKS node group to pin the pods to")
    args = ap.parse_args()
    selector = ""
    if args.node_group:
        selector = f"        nodeSelector:\n          alpha.eksctl.io/nodegroup-name: {args.node_group}\n"
    print(TEMPLATE.format(
        name=args.name, mcp_id=args.mcp_id, cp_id=args.control_plane_id, namespace=args.namespace,
        auth_ref=args.auth_ref, replicas=args.replicas, cpu=args.cpu, memory=args.memory,
        node_selector=selector,
    ), end="")


if __name__ == "__main__":
    main()
