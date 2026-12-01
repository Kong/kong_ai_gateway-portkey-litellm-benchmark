# MCP benchmark inputs (KHCP-22658)

Inputs for comparing an MCP server on Kong AI Gateway (one tool per OpenAPI operation) with Kong Context Mesh (Code Mode). This directory only builds the inputs: OpenAPI subsets and a WireMock backend mock. Gateway configs and load scripts come in later phases.

## What is here

| Path | Purpose |
| --- | --- |
| `spec-source.json` | Pinned upstream spec: repo, commit and sha256 |
| `tasks/tasks.json` | Benchmark tasks and the operations they need |
| `tools/fetch-spec.sh` | Downloads the pinned Stripe spec and checks its sha256 |
| `tools/carve-spec.py` | Builds nested subsets (10, 50, 200 and all 612 operations) |
| `tools/gen-wiremock.py` | Generates WireMock mappings from a subset |
| `tools/check-specs.py`, `tools/smoke.py`, `tools/validate.sh` | Checks |

`specs/` and `wiremock/mappings/` are generated and not committed. Stripe's schemas reference each other heavily, so even the 10-operation subset is about 1 MB.

## Subsets

Operations are ordered with the task operations first, then round-robin across resource families, and a subset of size N is the first N. Smaller subsets are therefore always contained in larger ones, and only the catalog size changes between runs. Output is deterministic.

## Task

`customer-invoices`: find the customer named Alice Johnson in the customer list, then list her invoices. It needs `GetCustomers` and `GetInvoices`, which are in every subset. The mock returns a customer list of `--list-size` rows with the target at a fixed position, and two invoices for the target.

## Mock

One static WireMock mapping per operation, bodies synthesised from the response schema with a seeded generator. Specific paths win over parameterised ones through mapping priority, and unknown paths return 404.

```bash
mcp-bench/tools/fetch-spec.sh
python3 -I mcp-bench/tools/carve-spec.py --spec mcp-bench/specs/stripe-openapi.json --tasks mcp-bench/tasks/tasks.json --out-dir mcp-bench/specs
python3 -I mcp-bench/tools/gen-wiremock.py --spec mcp-bench/specs/stripe-200.json --tasks mcp-bench/tasks/tasks.json --out mcp-bench/wiremock/mappings --list-size 100
```

| Flag | Meaning |
| --- | --- |
| `--list-size` | Rows in the customer list the task reads |
| `--generic-list-size` | Rows in every other list response |
| `--depth` | Nesting depth of generated bodies, deeper objects become null |
| `--str-len` | Length of generated strings |
| `--delay-ms` | Fixed delay added to every response |
| `--seed` | Seed for generated values |

## Checks

```bash
mcp-bench/tools/validate.sh
```

Runs the fetch and carve steps, checks counts, nesting and `$ref` resolution, confirms the output is deterministic, and, when Docker is running, starts WireMock for each subset, calls every operation and verifies the task chain.
