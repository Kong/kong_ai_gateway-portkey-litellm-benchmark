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
| `tools/gen-deck-classic.py` | Generates the decK file for the classic MCP setup |
| `tools/check-specs.py`, `tools/smoke.py`, `tools/validate.sh` | Checks |
| `k6/` | Load scripts |

`specs/`, `deck/` and `wiremock/mappings/` are generated and not committed. Stripe's schemas reference each other heavily, so even the 10-operation subset is about 1 MB.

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

## Classic arm (Kong AI Gateway MCP)

`tools/gen-deck-classic.py` turns a subset into a decK state file for the `ai-mcp-proxy` plugin in `conversion-listener` mode (Kong 3.12+, AI Gateway Enterprise). The plugin has no OpenAPI import, so each operation becomes one `tools[]` entry with parameters and request body written inline, because `$ref` is not supported there.

```bash
python3 -I mcp-bench/tools/gen-deck-classic.py --spec mcp-bench/specs/stripe-50.json --out mcp-bench/deck/classic-50.json --wiremock-host <wiremock host> --wiremock-port 8080
```

The route is `/mcp-classic` with `strip_path: true` and relative tool paths, which should give the upstream `/v1/...`. This has not been run against a gateway. Check it first with the 10-tool file and a `GetCustomers` call, and look at the path WireMock receives. If the upstream path is wrong, adjust `--route-path` or the `strip_path` setting.

Other assumptions not yet verified against a gateway:
- Form-encoded request bodies on POST tools are accepted. If the plugin rejects them, regenerate with `--bodies omit`.
- Tool argument names. The plugin may prefix them, such as `query_customer`. `classic-mcp.js` reads the real name from `tools/list`, so it does not depend on this.
- `responses` is left out of every tool. It is only used for structured output and would add validation cost on large Stripe bodies.

Size of the generated tool definitions, which is what a model reads on every turn in the classic setup:

| Tools | Bytes |
| --- | --- |
| 10 | 28,146 |
| 50 | 141,186 |
| 200 | 801,015 |
| 612 | 2,052,077 (591 KB without request bodies) |

At 612 tools the catalog is far too large to hand to a model in one context.

## Load scripts

All scripts default to 400 VUs for 180 s, like the LLM benchmark, and take `K6_VUS` and `K6_DURATION`.

| Script | Needs | Measures |
| --- | --- | --- |
| `k6/mock-direct.js` | `MOCK_URL` | The task chain straight against WireMock, the baseline ceiling |
| `k6/classic-mcp.js` | `MCP_URL` | The same task through the classic MCP route |

The task latency is the `task_duration` trend, from the first tool call to the last, after a session has been set up. Session setup and `tools/list` happen once per VU and the `tools/list` size is printed at the start. Per-call latency is in `http_req_duration` tagged by `op`.

`classic-mcp.js` has been run only against a stand-in MCP server that forwards to WireMock, to check the task logic, not against Kong.

## WireMock settings for load runs

Start WireMock with `--no-request-journal --disable-request-logging`. With the journal on, WireMock keeps every request and response, and with the 220 KB customer list at 100 rows it ran out of heap within seconds at 10 VUs and started returning 500s. With the journal off, the same run had no errors.

## Checks

```bash
mcp-bench/tools/validate.sh
```

Runs the fetch and carve steps, checks counts, nesting and `$ref` resolution, confirms the output is deterministic, and, when Docker is running, starts WireMock for each subset, calls every operation and verifies the task chain.
