# MCP Benchmark: Kong AI Gateway MCP vs Kong Context Mesh

This benchmark compares an MCP server on Kong AI Gateway (classic: one tool per OpenAPI operation) with Kong Context Mesh (Code Mode: `search`, `get_schema` and `execute`). It reuses the EKS setup, the WireMock-as-backend idea and the k6 load generator from the LLM benchmark. The inputs (specs, mock, scripts) are in [mcp-bench](../mcp-bench/README.md). Read that README first.

Nothing in this document has been run end to end yet. Steps marked **verify** depend on behaviour I could not check without a cluster and a Konnect account.

## Topology and fairness

```
k6 (EC2) --> NLB --> Kong data plane (3 x 4 CPU) --classic--> WireMock
                           |
                           +--/mcp/<name>--> Code Mode server pod(s) --> WireMock          (direct)
                                                     |
                                                     +--> Kong data plane /api --> WireMock  (through Kong API Gateway)
```

| Item | Classic | Context Mesh |
| --- | --- | --- |
| Kong Gateway | 3.13, 3 replicas, 4 CPU each (12 CPU) | same data plane |
| Extra compute | none | Code Mode server pods on their own node, CPU and memory set explicitly |
| Backend | WireMock | WireMock, directly or through the Kong `/api` route |
| Control plane | Konnect | same Konnect control plane |

Rules:
- One arm is active at a time, as in the LLM benchmark. Delete the other arm's configuration before a run.
- Pin the Kong, Kong Operator and k6 versions and record them with the results. The LLM benchmark used Kong 3.10, but the `ai-mcp-proxy` plugin needs 3.12 or later, so the two benchmarks are not comparable.
- Report the Code Mode server's CPU next to the 12 CPU gateway cap. Comparing a 12 CPU classic arm with a 12 CPU plus N CPU Context Mesh arm is only fair if both numbers are stated.

## 1. Cluster and load generator

Follow [AWS and EKS](../1.%20AWS-EKS/aws-eks.md) and [Load Generator Installation](../2.%20Load%20Generator/load_generator.md). Add these node groups, all c5.4xlarge, so nothing competes for CPU:

```
eksctl create nodegroup -f - <<EOF
apiVersion: eksctl.io/v1alpha5
kind: ClusterConfig
metadata:
  name: kong310-eks132
  region: $AWS_DEFAULT_REGION
managedNodeGroups:
  - name: node-ai-gateway
    instanceType: c5.4xlarge
    amiFamily: AmazonLinux2023
    minSize: 1
    maxSize: 8
    ssh:
      publicKeyName: aig-benchmark
  - name: node-mock
    instanceType: c5.4xlarge
    minSize: 1
    maxSize: 1
    ssh:
      publicKeyName: aig-benchmark
  - name: node-context-mesh
    instanceType: c5.4xlarge
    minSize: 1
    maxSize: 4
    ssh:
      publicKeyName: aig-benchmark
EOF
```

`node-ai-gateway` already exists if you followed the Kong Gateway Enterprise step, so create only the missing groups. The Code Mode server pods are pinned to `node-context-mesh` with `render-k8s.py --node-group node-context-mesh`. **verify** that the operator version you use honours the node selector in the `MCPServerDataPlane` pod template.

On the load generator EC2, install k6 and Python 3, and copy the `mcp-bench` directory to it.

## 2. WireMock

The generated mappings for the 612-operation spec are a few MB. With 1000 customer rows the customer stub alone is 2.5 MB. A Kubernetes ConfigMap holds at most 1 MiB, so the mappings are baked into an image instead.

On your workstation:

```
cd mcp-bench
tools/fetch-spec.sh
python3 -I tools/carve-spec.py --spec specs/stripe-openapi.json --tasks tasks/tasks.json --out-dir specs

for n in 10 100 1000; do
  python3 -I tools/gen-wiremock.py --spec specs/stripe-612.json --tasks tasks/tasks.json \
    --out wiremock/mappings --list-size $n
  docker build -t <ECR_REGISTRY>/mcp-bench-wiremock:ls$n wiremock
  docker push <ECR_REGISTRY>/mcp-bench-wiremock:ls$n
done
```

One mock built from the full 612-operation spec serves every catalog size, since the smaller specs are subsets. Only the customer list size changes the image. The image starts WireMock with `--no-request-journal --disable-request-logging`. Without them WireMock keeps every response in memory and runs out of heap within seconds under load.

Edit `k8s/wiremock.yaml` to set the image and tag, then deploy:

```
kubectl apply -f k8s/wiremock.yaml
kubectl rollout status deployment/wiremock -n wiremock
```

`wiremock` is a ClusterIP service for the gateways. `wiremock-lb` is an NLB for the k6 baseline run. Wait for the NLB to be active as described in [Kong Gateway Enterprise](../3.%20Kong%20Gateway%20Enterprise/kong_gateway_enterprise.md#important-observation-check-the-nlbs), then on the load generator:

```
export WIREMOCK_LB=$(kubectl get service -n wiremock wiremock-lb --output=jsonpath='{.status.loadBalancer.ingress[0].hostname}')

python3 -I mcp-bench/tools/smoke.py --spec mcp-bench/specs/stripe-612.json --tasks mcp-bench/tasks/tasks.json \
  --base-url http://$WIREMOCK_LB:8080 --list-size 100
```

Use the `--list-size` that matches the image tag.

## 3. Mock-only baseline

This is the ceiling: the same task straight against WireMock. Run it for each list size before any gateway is involved.

```
mkdir -p results
MOCK_URL=http://$WIREMOCK_LB:8080 k6 run --summary-export results/mock-ls100.json mcp-bench/k6/mock-direct.js
```

Check in CloudWatch or Prometheus that WireMock was busy and k6 still had CPU left, as the LLM benchmark did. If WireMock saturates first, the gateway numbers are not meaningful.

## 4. Kong Operator, control plane and data plane

The Context Mesh arm needs Kong Operator (not the older KGO used in [Konnect](../7.%20Konnect/konnect.md)) with the `mcp-server` feature gate. The `setup.sh` in `kong-operator-konnect-crds` installs it and is the reference for the chart version and the `.tech` Konnect nightly channel. The core commands are:

```
helm repo add jetstack https://charts.jetstack.io
helm upgrade --install cert-manager jetstack/cert-manager -n cert-manager --create-namespace --set crds.enabled=true --wait

helm repo add kong https://charts.konghq.com
helm upgrade --install kong-operator kong/kong-operator -n kong-system --create-namespace \
  --set env.ENABLE_CONTROLLER_KONNECT=true \
  --set global.webhooks.options.certManager.enabled=true \
  --set env.FEATURE_GATES=mcp-server
```

Create the Konnect token secret. Export `KONNECT_TOKEN` in your own shell first and do not paste it anywhere shared:

```
kubectl create namespace kong
kubectl create secret generic konnect-api-auth-secret -n kong --from-literal=token="$KONNECT_TOKEN"
kubectl label secret konnect-api-auth-secret -n kong konghq.com/credential=konnect konghq.com/secret=true
```

Set `serverURL` in `k8s/dataplane.yaml` to your Konnect API host, then apply it:

```
kubectl apply -f k8s/dataplane.yaml
kubectl wait -n kong --for=condition=Ready=true --timeout=300s dataplane/mcp-bench
export DATAPLANE_LB=$(kubectl get service -n kong mcp-bench-proxy --output=jsonpath='{.status.loadBalancer.ingress[0].hostname}')
```

The data plane has the same resources and nginx settings as the LLM benchmark: 3 replicas, 4 CPU limit each, access log off.

## 5. Classic arm

From the workstation, for each catalog size N in 10, 50, 200 and 612:

```
python3 -I mcp-bench/tools/gen-deck-classic.py --spec mcp-bench/specs/stripe-$N.json \
  --out mcp-bench/deck/classic-$N.json --wiremock-host wiremock.wiremock.svc.cluster.local --wiremock-port 8080

deck gateway sync --konnect-control-plane-name mcp-bench --konnect-token "$KONNECT_TOKEN" \
  --konnect-addr https://<Konnect API host> mcp-bench/deck/classic-$N.json
```

On the load generator, check the route with one VU first. **verify**: this is where the upstream path handling (`strip_path` with relative tool paths) and the argument names get tested.

```
MCP_URL=http://$DATAPLANE_LB/mcp-classic K6_VUS=1 K6_DURATION=10s k6 run mcp-bench/k6/classic-mcp.js
```

`task_failures` must be 0 and the log line `tools=N tools_list_bytes=...` shows the catalog size the model would receive. If tools return 404 from WireMock, the path is wrong. Change `--route-path` or the `strip_path` setting in the generator. If the gateway rejects the POST tools' request bodies, regenerate with `--bodies omit` and note it in the results.

Then the measured run:

```
MCP_URL=http://$DATAPLANE_LB/mcp-classic k6 run --summary-export results/classic-$N-ls100.json mcp-bench/k6/classic-mcp.js
```

Remove the classic configuration before the next arm:

```
deck gateway reset --select-tag mcp-bench-classic --konnect-control-plane-name mcp-bench \
  --konnect-token "$KONNECT_TOKEN" --konnect-addr https://<Konnect API host> -f
```

## 6. Context Mesh arm

For each catalog size N. First decide the backend, as described in the mcp-bench README:

- Direct: `http://wiremock.wiremock.svc.cluster.local:8080`
- Through Kong: apply `config/backend-route.yaml` with decK first, then use `http://mcp-bench-proxy.kong.svc.cluster.local/api`. This sends the Code Mode server's API calls through the same data plane, so the two arms share the 12 CPUs. A real two-layer setup as in the blog has a second data plane. Treat this as the approximation.

```
export CONTROL_PLANE_ID=<id of the mcp-bench control plane in Konnect>

python3 -I mcp-bench/context-mesh/konnect.py create --name mcp-bench-$N \
  --spec mcp-bench/specs/stripe-$N.json --base-url <backend URL> --control-plane-id $CONTROL_PLANE_ID
```

The command prints `MCP_ID=...`. Then:

```
python3 -I mcp-bench/context-mesh/render-k8s.py --name mcpserver-mcp-bench-$N --mcp-id <MCP_ID> \
  --control-plane-id $CONTROL_PLANE_ID --replicas 1 --cpu 4 --memory 4Gi --node-group node-context-mesh | kubectl apply -f -
```

Wait until the MCP server pods stop restarting (the operator rolls them a few times after creation), then check with one VU:

```
MCP_URL=http://$DATAPLANE_LB/mcp/mcp-bench-$N K6_VUS=1 K6_DURATION=10s k6 run mcp-bench/k6/context-mesh.js
```

`task_failures` must be 0. **verify**: this checks the meta-tool names, the `get_schema` argument and that the snippet runs in the real sandbox. If the tool names differ, the script prints what it found.

Measured runs, with discovery and then `execute` only:

```
MCP_URL=http://$DATAPLANE_LB/mcp/mcp-bench-$N k6 run --summary-export results/cm-$N-ls100.json mcp-bench/k6/context-mesh.js
SKIP_DISCOVERY=1 MCP_URL=http://$DATAPLANE_LB/mcp/mcp-bench-$N k6 run --summary-export results/cm-exec-$N-ls100.json mcp-bench/k6/context-mesh.js
```

Delete the server before the next size:

```
kubectl delete mcpserverdataplane,mcpserver -n kong --all
python3 -I mcp-bench/context-mesh/konnect.py delete --name mcp-bench-$N
```

The Konnect create call for the 612-operation spec is a 4.5 MB request. If it is rejected, record that, because it is itself a result.

## 7. Run matrix

| Variable | Values |
| --- | --- |
| Catalog size (operations) | 10, 50, 200, 612 |
| Customer list rows | 10, 100, 1000 |
| Arm | classic, Context Mesh direct, Context Mesh through Kong |

That is 36 measured runs plus the `execute`-only variant, about 3 minutes each. A shorter first pass is catalog size 50 and 612 at 100 rows, with all three arms.

For each run keep:
- the k6 summary JSON, which has `task_duration` (the task latency) and per-call latency by `op` tag,
- the `tools=N tools_list_bytes=...` line from the k6 log, which is what each model turn would carry in the classic arm,
- CPU and memory of the data plane, the Code Mode server and WireMock from Prometheus,
- `task_failures` and `http_req_failed`, because a run with errors is not a valid latency sample.

Latency here excludes the LLM. Token efficiency is a separate measurement with a real model and is not covered by these scripts.

## 8. Teardown

```
kubectl delete -f k8s/dataplane.yaml
kubectl delete -f k8s/wiremock.yaml
helm uninstall kong-operator -n kong-system
```

Delete the Konnect control plane from the Konnect UI if it was created by the operator and not cleaned up, and delete the node groups and the EC2 instance as in the earlier steps.
