#!/usr/bin/env python3
"""Carve nested, deterministic OpenAPI subsets out of a large spec.

Every subset keeps the operations the benchmark tasks need, then fills up
round-robin across resource families, so a smaller subset is always a prefix
of a larger one and only the catalog size differs between them.
"""
import argparse
import json
import os
import sys

METHODS = ("get", "post", "put", "patch", "delete")


def family(path):
    parts = path.strip("/").split("/")
    return parts[1] if len(parts) > 1 else parts[0]


def list_operations(spec, methods):
    ops = []
    for path, item in spec["paths"].items():
        for method in METHODS:
            if method in item and method in methods:
                ops.append((path, method, item[method]["operationId"]))
    return sorted(ops, key=lambda o: (o[0], o[1]))


def order_operations(ops, required_ids):
    by_id = {op[2]: op for op in ops}
    missing = [i for i in required_ids if i not in by_id]
    if missing:
        raise SystemExit(f"required operations not in spec: {missing}")

    ordered = [by_id[i] for i in required_ids]
    taken = set(required_ids)

    groups = {}
    for op in ops:
        if op[2] not in taken:
            groups.setdefault(family(op[0]), []).append(op)

    names = sorted(groups)
    while any(groups.values()):
        for name in names:
            if groups[name]:
                ordered.append(groups[name].pop(0))
    return ordered


def collect_refs(node, found):
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/"):
            found.add(ref)
        for value in node.values():
            collect_refs(value, found)
    elif isinstance(node, list):
        for value in node:
            collect_refs(value, found)


def resolve(spec, ref):
    node = spec
    for part in ref[2:].split("/"):
        node = node[part]
    return node


def build_subset(spec, selected):
    wanted = {}
    for path, method, _ in selected:
        wanted.setdefault(path, set()).add(method)

    paths = {}
    for path, item in spec["paths"].items():
        if path not in wanted:
            continue
        paths[path] = {k: v for k, v in item.items() if k not in METHODS or k in wanted[path]}

    found = set()
    collect_refs(paths, found)
    seen = set()
    queue = sorted(found)
    while queue:
        ref = queue.pop()
        if ref in seen:
            continue
        seen.add(ref)
        inner = set()
        collect_refs(resolve(spec, ref), inner)
        queue.extend(sorted(inner - seen))

    components = {}
    for ref in sorted(seen):
        _, _, kind, name = ref.split("/", 3)
        components.setdefault(kind, {})[name] = resolve(spec, ref)
    if "securitySchemes" in spec.get("components", {}):
        components["securitySchemes"] = spec["components"]["securitySchemes"]

    subset = {k: v for k, v in spec.items() if k not in ("paths", "components")}
    subset["paths"] = paths
    subset["components"] = components
    return subset


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--tasks", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--sizes", default="10,50,200,all")
    ap.add_argument("--prefix", default="stripe")
    ap.add_argument("--methods", default=",".join(METHODS))
    args = ap.parse_args()

    methods = set(args.methods.split(","))
    with open(args.spec) as f:
        spec = json.load(f)
    with open(args.tasks) as f:
        tasks = json.load(f)["tasks"]

    required = []
    for task in tasks:
        for op in task["operations"]:
            if op not in required:
                required.append(op)

    ops = list_operations(spec, methods)
    ordered = order_operations(ops, required)

    os.makedirs(args.out_dir, exist_ok=True)
    manifest = {"total_operations": len(ordered), "required": required, "subsets": {}}

    for size in args.sizes.split(","):
        count = len(ordered) if size == "all" else int(size)
        if count < len(required):
            raise SystemExit(f"size {count} is smaller than the {len(required)} required operations")
        count = min(count, len(ordered))
        selected = ordered[:count]
        subset = build_subset(spec, selected)
        name = f"{args.prefix}-{count}.json"
        with open(os.path.join(args.out_dir, name), "w") as f:
            json.dump(subset, f, separators=(",", ":"))
            f.write("\n")
        manifest["subsets"][name] = [op[2] for op in selected]
        print(f"{name}: {count} operations, {len(subset['paths'])} paths", file=sys.stderr)

    with open(os.path.join(args.out_dir, "manifest.json"), "w") as f:
        json.dump(manifest, f, indent=1)
        f.write("\n")


if __name__ == "__main__":
    main()
