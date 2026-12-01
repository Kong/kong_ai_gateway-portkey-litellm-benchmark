#!/usr/bin/env python3
"""Generate WireMock mappings from an OpenAPI subset.

One static mapping per operation, with bodies synthesised from the 200
response schema using a seeded generator, so the same inputs always give the
same files. The benchmark task chain gets exact stubs with known values.
"""
import argparse
import hashlib
import json
import os
import random
import shutil
import uuid

METHODS = ("get", "post", "put", "patch", "delete")
NAMESPACE = uuid.UUID("6f1c1d3e-4b0a-4a58-9a5e-3d2f7a1c9b10")


class Synth:
    def __init__(self, spec, seed, depth, str_len, list_size):
        self.spec = spec
        self.seed = seed
        self.depth = depth
        self.str_len = str_len
        self.list_size = list_size

    def deref(self, schema):
        while isinstance(schema, dict) and "$ref" in schema:
            node = self.spec
            for part in schema["$ref"][2:].split("/"):
                node = node[part]
            schema = node
        return schema

    def merged(self, schema):
        schema = self.deref(schema)
        if "allOf" not in schema:
            return schema
        out = {k: v for k, v in schema.items() if k != "allOf"}
        props = dict(out.get("properties", {}))
        for part in schema["allOf"]:
            part = self.merged(part)
            props.update(part.get("properties", {}))
            for key, value in part.items():
                out.setdefault(key, value)
        out["properties"] = props
        return out

    def value(self, schema, rng, depth, name="", top_list=False):
        schema = self.merged(schema)
        for key in ("anyOf", "oneOf"):
            if key in schema and schema[key]:
                return self.value(schema[key][0], rng, depth, name)

        kind = schema.get("type")
        if "enum" in schema and schema["enum"]:
            return schema["enum"][0]
        if kind == "object" or "properties" in schema:
            if depth >= self.depth:
                return None
            out = {}
            for key, sub in schema.get("properties", {}).items():
                out[key] = self.value(sub, rng, depth + 1, key, top_list=False)
            if top_list and isinstance(out.get("data"), list):
                item = schema["properties"]["data"].get("items", {})
                out["data"] = [self.value(item, rng, depth + 1, "data") for _ in range(self.list_size)]
                out["has_more"] = False
            return out
        if kind == "array":
            if depth >= self.depth:
                return []
            return [self.value(schema.get("items", {}), rng, depth + 1, name)]
        if kind == "integer":
            return 1700000000 if name in ("created", "updated") else rng.randint(1, 100)
        if kind == "number":
            return 1.0
        if kind == "boolean":
            return False
        if kind == "string":
            if name == "id":
                return "obj_" + "%014x" % rng.getrandbits(56)
            if schema.get("format") == "date-time":
                return "2026-01-01T00:00:00Z"
            limit = schema.get("maxLength", self.str_len)
            return "x" * min(self.str_len, limit)
        return None


def response_schema(op):
    ok = op.get("responses", {}).get("200", {})
    return ok.get("content", {}).get("application/json", {}).get("schema")


def mapping(op_id, request, body, priority, delay_ms):
    response = {
        "status": 200,
        "headers": {"Content-Type": "application/json"},
        "body": json.dumps(body, separators=(",", ":")),
    }
    if delay_ms:
        response["fixedDelayMilliseconds"] = delay_ms
    return {
        "id": str(uuid.uuid5(NAMESPACE, op_id)),
        "name": op_id,
        "priority": priority,
        "request": request,
        "response": response,
    }


def task_stubs(synth, args, tasks):
    stubs = []
    for task in tasks:
        if task["id"] != "customer-invoices":
            continue
        target = task["target"]
        customer_schema = {"$ref": "#/components/schemas/customer"}
        invoice_schema = {"$ref": "#/components/schemas/invoice"}

        rows = []
        position = args.list_size // 2
        for i in range(args.list_size):
            rng = random.Random(f"{args.seed}:customer:{i}")
            row = synth.value(customer_schema, rng, 0)
            if row is None:
                row = {}
            if i == position:
                row.update(id=target["customer_id"], name=target["name"], email=target["email"])
            else:
                row.update(id="cus_%014x" % rng.getrandbits(56), name=f"Customer {i:05d}", email=f"customer{i:05d}@example.com")
            row["object"] = "customer"
            rows.append(row)
        customers = {"object": "list", "url": "/v1/customers", "has_more": False, "data": rows}
        stubs.append(mapping("task-GetCustomers", {"method": "GET", "urlPath": "/v1/customers"}, customers, 1, args.delay_ms))

        invoices = []
        for i, invoice_id in enumerate(target["invoice_ids"]):
            rng = random.Random(f"{args.seed}:invoice:{i}")
            row = synth.value(invoice_schema, rng, 0) or {}
            row.update(id=invoice_id, customer=target["customer_id"], object="invoice")
            invoices.append(row)
        body = {"object": "list", "url": "/v1/invoices", "has_more": False, "data": invoices}
        request = {
            "method": "GET",
            "urlPath": "/v1/invoices",
            "queryParameters": {"customer": {"equalTo": target["customer_id"]}},
        }
        stubs.append(mapping("task-GetInvoices", request, body, 1, args.delay_ms))
    return stubs


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--list-size", type=int, default=10)
    ap.add_argument("--generic-list-size", type=int, default=3)
    ap.add_argument("--depth", type=int, default=3)
    ap.add_argument("--str-len", type=int, default=12)
    ap.add_argument("--delay-ms", type=int, default=0)
    ap.add_argument("--seed", default="1")
    args = ap.parse_args()

    with open(args.spec) as f:
        spec = json.load(f)
    with open(args.tasks) as f:
        tasks = json.load(f)["tasks"]

    synth = Synth(spec, args.seed, args.depth, args.str_len, args.generic_list_size)
    stubs = task_stubs(synth, args, tasks)

    for path, item in sorted(spec["paths"].items()):
        template = path
        params = path.count("{")
        for method in METHODS:
            if method not in item:
                continue
            op = item[method]
            schema = response_schema(op)
            rng = random.Random(f"{args.seed}:{op['operationId']}")
            body = synth.value(schema, rng, 0, top_list=True) if schema else {}
            request = {"method": method.upper(), "urlPathTemplate": template}
            stubs.append(mapping(op["operationId"], request, body, 10 + params, args.delay_ms))

    error = {"error": {"type": "invalid_request_error", "message": "Unrecognized request URL."}}
    catch_all = mapping("catch-all", {"urlPathPattern": "/.*"}, error, 50, args.delay_ms)
    catch_all["response"]["status"] = 404
    stubs.append(catch_all)

    if os.path.isdir(args.out):
        shutil.rmtree(args.out)
    os.makedirs(args.out)
    for stub in stubs:
        name = hashlib.sha1(stub["name"].encode()).hexdigest()[:8] + "-" + stub["name"] + ".json"
        with open(os.path.join(args.out, name), "w") as f:
            json.dump(stub, f, indent=1, sort_keys=True)
            f.write("\n")
    print(f"wrote {len(stubs)} mappings to {args.out}")


if __name__ == "__main__":
    main()
