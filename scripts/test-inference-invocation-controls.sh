#!/usr/bin/env sh
# Controls for contract: inference-invocation/v0.
set -eu

base="schemas/inference-invocation/v0"
schema="$base/inference-invocation.schema.json"
expected_examples=21
expected_rejects=81

assert_schema_rejected() {
    validator="$1"
    target="$2"

    if [ ! -f "$target" ]; then
        echo "    [!!] missing reject fixture: $target" >&2
        return 1
    fi
    if ! jq empty "$target" >/dev/null 2>&1; then
        echo "    [!!] reject fixture is not valid JSON: $target" >&2
        return 1
    fi

    if out=$("$validator" schema validate-data \
        --format json \
        --schema-file "$schema" \
        --ref-dir "$base" \
        --schema-resolution id-strict \
        --data "$target" 2>&1); then
        echo "    [!!] reject passed validation: $target" >&2
        return 1
    fi

    report=$(printf '%s\n' "$out" | sed -n '1,/^}/p')
    if [ -z "$report" ] || ! printf '%s\n' "$report" | jq -e '.valid == false and (.errors | type == "array" and length > 0)' >/dev/null 2>&1; then
        echo "    [!!] validator failed without a schema-rejection report for $target:" >&2
        printf '%s\n' "$out" >&2
        return 1
    fi
    return 0
}

# Self-controls (EPR-0002): infrastructure errors (e.g. exit 70 with no schema
# report), missing files, malformed JSON, and valid examples must fail
# assert_schema_rejected.
fail_exit70() {
    return 70
}

if assert_schema_rejected fail_exit70 "$base/rejects/two-attempts.json" >/dev/null 2>&1; then
    echo "    [!!] self-control failed: exit-70 validator error was accepted as a schema rejection" >&2
    exit 1
fi
if assert_schema_rejected goneat "$base/rejects/does-not-exist.json" >/dev/null 2>&1; then
    echo "    [!!] self-control failed: missing fixture was accepted as a schema rejection" >&2
    exit 1
fi
if assert_schema_rejected goneat "$base/examples/completed.outcome.json" >/dev/null 2>&1; then
    echo "    [!!] self-control failed: valid example was accepted as a schema rejection" >&2
    exit 1
fi

bad_json=$(mktemp)
trap 'rm -f "$bad_json"' EXIT INT TERM
printf '{bad json\n' >"$bad_json"
if assert_schema_rejected goneat "$bad_json" >/dev/null 2>&1; then
    echo "    [!!] self-control failed: malformed JSON fixture was accepted as a schema rejection" >&2
    exit 1
fi
rm -f "$bad_json"

example_count=0
for fixture in "$base"/examples/*.json; do
    if [ ! -f "$fixture" ]; then
        echo "    [!!] no example fixtures matched $base/examples/*.json" >&2
        exit 1
    fi
    jq empty "$fixture" >/dev/null
    goneat schema validate-data \
        --schema-file "$schema" \
        --ref-dir "$base" \
        --schema-resolution id-strict \
        --data "$fixture" >/dev/null
    example_count=$((example_count + 1))
    echo "    [ok] example passes: $fixture"
done

if [ "$example_count" -ne "$expected_examples" ]; then
    echo "    [!!] expected $expected_examples example fixtures, validated $example_count" >&2
    exit 1
fi

reject_count=0
for fixture in "$base"/rejects/*.json; do
    if [ ! -f "$fixture" ]; then
        echo "    [!!] no reject fixtures matched $base/rejects/*.json" >&2
        exit 1
    fi
    if ! assert_schema_rejected goneat "$fixture"; then
        exit 1
    fi
    reject_count=$((reject_count + 1))
    echo "    [ok] rejected: $fixture"
done

if [ "$reject_count" -ne "$expected_rejects" ]; then
    echo "    [!!] expected $expected_rejects reject fixtures, validated $reject_count" >&2
    exit 1
fi

echo "    [ok] inference-invocation control battery passed ($example_count examples, $reject_count rejects, 4 self-controls)"
