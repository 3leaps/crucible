#!/usr/bin/env sh
# Controls for contract: inference-invocation/v0.
set -eu

base="schemas/inference-invocation/v0"
schema="$base/inference-invocation.schema.json"

for fixture in "$base"/examples/*.json; do
    goneat schema validate-data \
        --schema-file "$schema" \
        --ref-dir "$base" \
        --data "$fixture" >/dev/null
    echo "    [ok] example passes: $fixture"
done

for fixture in "$base"/rejects/*.json; do
    if goneat schema validate-data \
        --schema-file "$schema" \
        --ref-dir "$base" \
        --data "$fixture" >/dev/null 2>&1; then
        echo "    [!!] reject passed validation: $fixture" >&2
        exit 1
    fi
    echo "    [ok] rejected: $fixture"
done

echo "    [ok] inference-invocation control battery passed"
