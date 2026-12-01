#!/usr/bin/env python3
"""Generate a decK state file for the classic MCP setup from an OpenAPI subset.

Kong's ai-mcp-proxy plugin (conversion-listener mode) has no OpenAPI import,
so every operation becomes one tools[] entry with parameters and request body
written inline, since $ref is not supported there.
"""
import argparse
import copy
import json
import sys

METHODS = ("get", "post", "put", "patch", "delete")
TAG = "mcp-bench-classic"


class Inliner:
    def __init__(self, spec, max_depth):
        self.spec = spec
        self.max_depth = max_depth

    def lookup(self, ref):
        node = self.spec
        for part in ref[2:].split("/"):
            node = node[part]
        return node

    def inline(self, node, depth=0, stack=()):
        if isinstance(node, list):
            return [self.inline(v, depth, stack) for v in node]
        if not isinstance(node, dict):
            return node
        ref = node.get("$ref")
        if isinstance(ref, str):
            if ref in stack or depth >= self.max_depth:
                return {"type": "object"}
            return self.inline(self.lookup(ref), depth + 1, stack + (ref,))
        return {k: self.inline(v, depth, stack) for k, v in node.items()}


def description(op, op_id):
    text = (op.get("description") or op.get("summary") or op_id).strip()
    return text or op_id


def tool(spec, inliner, path, method, op, item, bodies):
    params = []
    for p in list(item.get("parameters", [])) + list(op.get("parameters", [])):
        p = inliner.inline(p)
        if p.get("in") in ("path", "query"):
            params.append(p)

    entry = {
        "name": op["operationId"],
        "description": description(op, op["operationId"]),
        "method": method.upper(),
        "path": path.lstrip("/"),
        "annotations": {
            "title": op.get("summary") or op["operationId"],
            "read_only_hint": method == "get",
            "destructive_hint": method == "delete",
        },
    }
    if params:
        entry["parameters"] = params

    body = op.get("requestBody")
    if body and bodies == "include" and method not in ("get", "delete"):
        entry["request_body"] = inliner.inline(body)
    return entry


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--wiremock-host", default="WIREMOCK_HOST")
    ap.add_argument("--wiremock-port", type=int, default=8080)
    ap.add_argument("--route-path", default="/mcp-classic")
    ap.add_argument("--inline-depth", type=int, default=4)
    ap.add_argument("--bodies", choices=("include", "omit"), default="include")
    args = ap.parse_args()

    with open(args.spec) as f:
        spec = json.load(f)
    inliner = Inliner(spec, args.inline_depth)

    tools = []
    for path, item in sorted(spec["paths"].items()):
        for method in METHODS:
            if method in item:
                tools.append(tool(spec, inliner, path, method, item[method], item, args.bodies))

    state = {
        "_format_version": "3.0",
        "_info": {"select_tags": [TAG]},
        "services": [
            {
                "name": "mcp-bench-backend",
                "protocol": "http",
                "host": args.wiremock_host,
                "port": args.wiremock_port,
                "tags": [TAG],
                "routes": [
                    {
                        "name": "mcp-bench-classic",
                        "paths": [args.route_path],
                        "strip_path": True,
                        "tags": [TAG],
                        "plugins": [
                            {
                                "name": "ai-mcp-proxy",
                                "tags": [TAG],
                                "config": {
                                    "mode": "conversion-listener",
                                    "server": {"timeout": 10000},
                                    "tools": tools,
                                },
                            }
                        ],
                    }
                ],
            }
        ],
    }

    with open(args.out, "w") as f:
        json.dump(state, f, indent=1)
        f.write("\n")

    size = len(json.dumps(tools, separators=(",", ":")))
    print(f"{args.out}: {len(tools)} tools, {size} bytes of tool definitions", file=sys.stderr)


if __name__ == "__main__":
    main()
