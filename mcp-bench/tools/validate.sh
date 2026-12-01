#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
tools="$root/tools"
tasks="$root/tasks/tasks.json"
work="$(mktemp -d "$root/.work.XXXXXX")"
list_size="${LIST_SIZE:-100}"
port="${WIREMOCK_PORT:-18080}"
image="${WIREMOCK_IMAGE:-wiremock/wiremock:3.9.1}"
container="mcp-bench-wiremock"

cleanup() {
  docker rm -f "$container" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

"$tools/fetch-spec.sh"

python3 -I "$tools/carve-spec.py" --spec "$root/specs/stripe-openapi.json" --tasks "$tasks" --out-dir "$root/specs"
python3 -I "$tools/check-specs.py" "$root/specs" "$tasks"

echo "determinism: carve"
python3 -I "$tools/carve-spec.py" --spec "$root/specs/stripe-openapi.json" --tasks "$tasks" --out-dir "$work/specs" 2>/dev/null
for f in "$root"/specs/stripe-[0-9]*.json "$root/specs/manifest.json"; do
  cmp -s "$f" "$work/specs/$(basename "$f")" || { echo "not deterministic: $f" >&2; exit 1; }
done

echo "determinism: wiremock mappings"
gen() { python3 -I "$tools/gen-wiremock.py" --spec "$1" --tasks "$tasks" --out "$2" --list-size "$list_size" >/dev/null; }
gen "$root/specs/stripe-50.json" "$work/a"
gen "$root/specs/stripe-50.json" "$work/b"
diff -r "$work/a" "$work/b" >/dev/null || { echo "mappings not deterministic" >&2; exit 1; }

if ! docker info >/dev/null 2>&1; then
  echo "docker daemon not running: skipping the WireMock smoke test" >&2
  exit 0
fi

for spec in "$root"/specs/stripe-[0-9]*.json; do
  name="$(basename "$spec" .json)"
  gen "$spec" "$work/mappings-$name"
  docker rm -f "$container" >/dev/null 2>&1 || true
  docker run -d --name "$container" -p "$port:8080" \
    -v "$work/mappings-$name:/home/wiremock/mappings:ro" "$image" \
    --no-request-journal --disable-request-logging >/dev/null
  for _ in $(seq 1 60); do
    curl -fs "http://localhost:$port/__admin/health" >/dev/null 2>&1 && break
    sleep 1
  done
  echo "smoke: $name"
  python3 -I "$tools/smoke.py" --spec "$spec" --tasks "$tasks" --base-url "http://localhost:$port" --list-size "$list_size"
done
echo "all checks passed"
