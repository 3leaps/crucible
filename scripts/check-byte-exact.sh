#!/bin/sh
# Usage: check-byte-exact.sh PATHSPEC...
#   e.g. check-byte-exact.sh ':(glob)schemas/**' ':(glob)config/**'
# Exit 0: ok; exit 1: policy or byte mismatch; exit 2: refusal or tool error.
# Implements the PDR-0013 reference check using the POSIX sh baseline.
set -eu

die() {
    printf 'check-byte-exact: %s\n' "$*" >&2
    exit 2
}
[ "$#" -gt 0 ] || die 'usage: check-byte-exact.sh PATHSPEC...'

tmp=$(mktemp -d) || die 'mktemp failed'
trap 'rm -rf "$tmp"' EXIT
trap 'exit 2' HUP INT TERM

git rev-parse --is-inside-work-tree >/dev/null 2>&1 || die 'not inside a Git work tree'
git rev-parse --verify HEAD >/dev/null 2>&1 || die 'HEAD does not exist'
git diff --cached --quiet --ita-visible-in-index || die 'index differs from HEAD; commit or unstage before checking'
git diff --quiet -- ':(glob)**/.gitattributes' '.gitattributes' || die 'working-tree .gitattributes differs from HEAD'
git ls-files --others -z -- ':(glob)**/.gitattributes' '.gitattributes' >"$tmp/untracked.attr" || die 'git ls-files --others failed'
[ ! -s "$tmp/untracked.attr" ] || die 'untracked .gitattributes present in working tree'

# Reject ambiguous =unset/=set/=unspecified assignments in tracked .gitattributes
# (git check-attr prints "unset" for both -text and text=unset).
ambig_rc=0
git grep -nE '(^|[[:space:]])(text|filter|ident|working-tree-encoding)=(unset|set|unspecified)([[:space:]]|$)' \
    HEAD -- ':(glob)**/.gitattributes' '.gitattributes' >"$tmp/ambig" 2>/dev/null || ambig_rc=$?
if [ "$ambig_rc" -eq 0 ]; then
    cat "$tmp/ambig" >&2
    die 'ambiguous attribute assignment (=unset/=set/=unspecified) in tracked .gitattributes'
elif [ "$ambig_rc" -gt 1 ]; then
    die 'git grep failed while checking tracked .gitattributes'
fi

for spec in "$@"; do
    git ls-files -z -- "$spec" >"$tmp/one" || die "git ls-files failed for $spec"
    [ -s "$tmp/one" ] || die "pathspec selects no tracked file: $spec"
done

git ls-files -s -z -- "$@" >"$tmp/ls.z" || die 'git ls-files failed'
[ "$(tr -cd '\n' <"$tmp/ls.z" | wc -c)" -eq 0 ] || die 'a selected path contains a newline'
tr '\0' '\n' <"$tmp/ls.z" >"$tmp/ls"

awk -v paths="$tmp/paths" -v shas="$tmp/shas" '
    {
        tab = index($0, "\t")
        if (tab == 0) { print "malformed ls-files record"; bad = 1; exit }
        split(substr($0, 1, tab - 1), meta, " ")
        path = substr($0, tab + 1)
        if (meta[3] != "0") { print "unmerged entry: " path; bad = 1; exit }
        if (meta[1] != "100644" && meta[1] != "100755") {
            print "not a regular file (mode " meta[1] "): " path; bad = 1; exit
        }
        if (substr(path, 1, 1) == "\"") { print "path starts with a double quote: " path; bad = 1; exit }
        print path > paths
        print meta[2] > shas
        n++
    }
    END { if (bad) exit 1; if (n == 0) { print "no files selected"; exit 1 } }
' "$tmp/ls" >"$tmp/refusal" || die "$(cat "$tmp/refusal")"
count=$(wc -l <"$tmp/paths" | tr -d ' ')

tr '\n' '\0' <"$tmp/paths" >"$tmp/paths.z"
git check-attr -z --stdin text filter ident working-tree-encoding \
    <"$tmp/paths.z" >"$tmp/attr.z" || die 'git check-attr failed'
tr '\0' '\n' <"$tmp/attr.z" >"$tmp/attr"
[ "$(wc -l <"$tmp/attr" | tr -d ' ')" -eq $((count * 12)) ] || die 'git check-attr returned the wrong number of fields'
awk '
    NR % 3 == 1 { path = $0 } NR % 3 == 2 { attr = $0 }
    NR % 3 == 0 && $0 != "unset" { printf "conversion not unset: %s: %s=%s\n", path, attr, $0; bad++ }
    END { exit bad ? 1 : 0 }
' "$tmp/attr" >"$tmp/attr.fail" && attr_ok=1 || attr_ok=0

git ls-files --eol -z -- "$@" >"$tmp/eol.z" || die 'git ls-files --eol failed'
tr '\0' '\n' <"$tmp/eol.z" >"$tmp/eol"
[ "$(wc -l <"$tmp/eol" | tr -d ' ')" -eq "$count" ] || die 'git ls-files --eol returned the wrong number of records'
awk '
    {
        tab = index($0, "\t")
        if (tab == 0) { print "malformed eol record"; bad++; next }
        meta = substr($0, 1, tab - 1)
        path = substr($0, tab + 1)
        if (meta !~ /attr\/-text([[:space:]]|$)/) {
            printf "eol attribute is not -text: %s (%s)\n", path, meta; bad++
        }
    }
    END { exit bad ? 1 : 0 }
' "$tmp/eol" >"$tmp/eol.fail" && eol_ok=1 || eol_ok=0

while IFS= read -r p; do
    cur=$p
    while :; do
        [ ! -L "$cur" ] || die "working-tree symlink not allowed: $cur"
        case "$cur" in
            */*) cur=${cur%/*} ;;
            *) break ;;
        esac
    done
    [ -f "$p" ] || die "missing or non-regular working-tree file: $p"
done <"$tmp/paths"

git hash-object --no-filters --stdin-paths <"$tmp/paths" >"$tmp/got" || die 'git hash-object failed'
[ "$(wc -l <"$tmp/got" | tr -d ' ')" -eq "$count" ] || die 'git hash-object returned the wrong number of hashes'
awk -v shas="$tmp/shas" -v got="$tmp/got" '
    { getline want < shas; getline have < got
      if (want != have) { print "changed on checkout: " $0; bad++ } }
    END { exit bad ? 1 : 0 }
' "$tmp/paths" >"$tmp/bytes.fail" && bytes_ok=1 || bytes_ok=0

cat "$tmp/attr.fail" "$tmp/eol.fail" "$tmp/bytes.fail"
if [ "$attr_ok" -eq 1 ] && [ "$eol_ok" -eq 1 ] && [ "$bytes_ok" -eq 1 ]; then
    echo "ok: $count byte-exact files are unconverted and match their committed bytes"
    exit 0
fi
exit 1
