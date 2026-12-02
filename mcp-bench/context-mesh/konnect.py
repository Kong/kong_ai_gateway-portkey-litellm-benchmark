#!/usr/bin/env python3
"""Create or delete a Context Mesh MCP server in Konnect from an OpenAPI subset.

create: Catalog API (spec) -> context source (base URL) -> MCP server (context
interface) -> source mapping -> control plane mapping.
delete: removes the same resources, only if they carry the mcp-bench label.

Reads KONNECT_TOKEN and KONNECT_SERVER_URL (default us.api.konghq.com).
--dry-run prints the requests without sending them and needs no token.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

LABEL_KEY = "managed-by"
LABEL_VALUE = "mcp-bench"


class Konnect:
    def __init__(self, server_url, dry_run):
        self.base = f"https://{server_url}"
        self.dry_run = dry_run
        self.token = None if dry_run else os.environ.get("KONNECT_TOKEN")
        if not dry_run and not self.token:
            raise SystemExit("set KONNECT_TOKEN")
        self.counter = 0

    def call(self, method, path, body=None):
        if self.dry_run:
            size = len(json.dumps(body)) if body is not None else 0
            print(f"[dry-run] {method} {path} ({size} bytes)", file=sys.stderr)
            self.counter += 1
            return {"id": f"dry-run-id-{self.counter}", "api_spec_ids": ["dry-run-version"], "data": []}
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as err:
            raise SystemExit(f"{method} {path} failed (HTTP {err.code}): {err.read().decode()[:500]}")
        return json.loads(raw) if raw else {}

    def find(self, path, name):
        for item in self.call("GET", f"{path}?page%5Bsize%5D=100").get("data", []):
            if item.get("name") == name:
                return item
        return None


def create(client, args):
    labels = {LABEL_KEY: LABEL_VALUE}
    existing = client.find("/context-mesh/v1/context-interfaces", args.name)
    if existing:
        print(f"MCP_ID={existing['id']}")
        print(f"{args.name} already exists, reusing it", file=sys.stderr)
        return

    with open(args.spec) as f:
        spec_text = f.read()
    version = json.loads(spec_text)["info"]["version"]

    api = client.call("POST", "/v3/apis", {
        "name": f"{args.name}-api", "description": "mcp-bench", "version": version,
        "spec_content": spec_text, "labels": labels,
    })
    source = client.call("POST", "/context-mesh/v1/context-sources", {
        "name": args.name, "display_name": args.name, "description": "mcp-bench", "labels": labels,
        "type": "api",
        "source": {"type": "api_catalog", "config": {
            "api_id": api["id"], "api_version_id": api["api_spec_ids"][0],
            "base_url": args.base_url, "headers": {},
        }},
    })
    server = client.call("POST", "/context-mesh/v1/context-interfaces", {
        "name": args.name, "display_name": args.name, "description": "mcp-bench", "labels": labels,
    })
    base = f"/context-mesh/v1/context-interfaces/{server['id']}"
    client.call("POST", f"{base}/context-source-mappings", {"context_source_id": source["id"]})
    client.call("POST", f"{base}/control-plane-mappings", {"control_plane_id": args.control_plane_id, "mode": "advanced"})
    print(f"MCP_ID={server['id']}")


def delete(client, args):
    server = client.find("/context-mesh/v1/context-interfaces", args.name)
    if not server:
        print("no MCP server with that name", file=sys.stderr)
        return
    if (server.get("labels") or {}).get(LABEL_KEY) != LABEL_VALUE:
        raise SystemExit(f"{args.name} was not created by this script, leaving it")

    base = f"/context-mesh/v1/context-interfaces/{server['id']}"
    for kind in ("control-plane-mappings", "context-source-mappings"):
        for item in client.call("GET", f"{base}/{kind}").get("data", []):
            client.call("DELETE", f"{base}/{kind}/{item['id']}")
    client.call("DELETE", base)

    source = client.find("/context-mesh/v1/context-sources", args.name)
    if source and (source.get("labels") or {}).get(LABEL_KEY) == LABEL_VALUE:
        detail = client.call("GET", f"/context-mesh/v1/context-sources/{source['id']}")
        client.call("DELETE", f"/context-mesh/v1/context-sources/{source['id']}")
        api_id = detail.get("source", {}).get("config", {}).get("api_id")
        if api_id:
            client.call("DELETE", f"/v3/apis/{api_id}")
    print("deleted", file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("action", choices=("create", "delete"))
    ap.add_argument("--name", required=True)
    ap.add_argument("--spec")
    ap.add_argument("--base-url")
    ap.add_argument("--control-plane-id")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    if args.action == "create" and not (args.spec and args.base_url and args.control_plane_id):
        ap.error("create needs --spec, --base-url and --control-plane-id")

    client = Konnect(os.environ.get("KONNECT_SERVER_URL", "us.api.konghq.com").replace("https://", ""), args.dry_run)
    (create if args.action == "create" else delete)(client, args)


if __name__ == "__main__":
    main()
