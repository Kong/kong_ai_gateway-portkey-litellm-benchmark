#!/usr/bin/env python3
"""Structural checks on carved subsets: counts, nesting, $ref closure, task operations."""
import glob
import json
import os
import re
import sys

METHODS = ("get", "post", "put", "patch", "delete")


def operations(spec):
    return {item[m]["operationId"] for item in spec["paths"].values() for m in METHODS if m in item}


def refs(node, found):
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            found.add(ref)
        for value in node.values():
            refs(value, found)
    elif isinstance(node, list):
        for value in node:
            refs(value, found)


def main():
    specs_dir, tasks_path = sys.argv[1], sys.argv[2]
    with open(tasks_path) as f:
        required = {op for t in json.load(f)["tasks"] for op in t["operations"]}

    files = sorted(glob.glob(os.path.join(specs_dir, "stripe-[0-9]*.json")),
                   key=lambda p: int(re.search(r"stripe-(\d+)\.json", p).group(1)))
    failures = []
    previous = None
    for path in files:
        name = os.path.basename(path)
        expected = int(re.search(r"stripe-(\d+)\.json", name).group(1))
        with open(path) as f:
            spec = json.load(f)
        ops = operations(spec)

        if len(ops) != expected:
            failures.append(f"{name}: {len(ops)} operations, expected {expected}")
        if not required <= ops:
            failures.append(f"{name}: missing task operations {sorted(required - ops)}")
        if previous and not previous[1] <= ops:
            failures.append(f"{name}: does not contain {previous[0]}")

        found = set()
        refs(spec, found)
        for ref in found:
            node = spec
            try:
                for part in ref[2:].split("/"):
                    node = node[part]
            except (KeyError, TypeError):
                failures.append(f"{name}: unresolved {ref}")
                break
        print(f"{name}: {len(ops)} operations, {len(spec['paths'])} paths, {len(found)} refs")
        previous = (name, ops)

    if failures:
        print("\n".join(failures), file=sys.stderr)
        sys.exit(1)
    print("spec checks passed")


if __name__ == "__main__":
    main()
