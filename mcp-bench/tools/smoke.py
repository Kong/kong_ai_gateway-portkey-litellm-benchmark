#!/usr/bin/env python3
"""Call every operation of a subset against a running WireMock and check the task chain."""
import argparse
import json
import re
import sys
import urllib.error
import urllib.request

METHODS = ("get", "post", "put", "patch", "delete")


def call(method, url):
    data = b"" if method in ("POST", "PUT", "PATCH") else None
    req = urllib.request.Request(url, data=data, method=method)
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as err:
        return err.code, err.read()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--list-size", type=int, required=True)
    args = ap.parse_args()

    with open(args.spec) as f:
        spec = json.load(f)
    with open(args.tasks) as f:
        target = json.load(f)["tasks"][0]["target"]

    failures = []
    count = 0
    for path, item in spec["paths"].items():
        url = args.base_url + re.sub(r"\{[^}]+\}", "x1", path)
        for method in METHODS:
            if method not in item:
                continue
            count += 1
            status, body = call(method.upper(), url)
            if status != 200:
                failures.append(f"{method.upper()} {path}: status {status}")
                continue
            try:
                json.loads(body)
            except ValueError:
                failures.append(f"{method.upper()} {path}: body is not JSON")

    status, body = call("GET", args.base_url + "/v1/customers")
    customers = json.loads(body)["data"] if status == 200 else []
    if len(customers) != args.list_size:
        failures.append(f"customer list has {len(customers)} rows, expected {args.list_size}")
    match = [c for c in customers if c.get("name") == target["name"]]
    if len(match) != 1 or match[0]["id"] != target["customer_id"]:
        failures.append("target customer not found exactly once with the expected id")
    else:
        status, body = call("GET", f"{args.base_url}/v1/invoices?customer={match[0]['id']}")
        invoices = json.loads(body)["data"] if status == 200 else []
        ids = [i.get("id") for i in invoices]
        if ids != target["invoice_ids"] or any(i.get("customer") != match[0]["id"] for i in invoices):
            failures.append(f"task invoices wrong: {ids}")

    status, _ = call("GET", args.base_url + "/v1/does/not/exist")
    if status != 404:
        failures.append(f"unknown path returned {status}, expected 404")

    if failures:
        print("\n".join(failures), file=sys.stderr)
        sys.exit(1)
    print(f"smoke ok: {count} operations, task chain verified")


if __name__ == "__main__":
    main()
