#!/usr/bin/env bash
# software-design baseline: record existing violations once (contract section 7).
# Usage: baseline.sh [--stack S]... [--force] [--hotspots]
#   default stacks = every stack detect.sh reports. Refuses to overwrite an existing baseline
#   without --force (exit 1). --hotspots prints the top 10 `path count` and writes nothing.
# Bash 3.2-compatible, POSIX tools only. Run from the repo root.

SD_SCRIPTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib/common.sh
. "$SD_SCRIPTS/lib/common.sh"

BL=design/baseline
STACKS=""
FORCE=0
HOTSPOTS=0
while [ $# -gt 0 ]; do
  case "$1" in
    --stack) [ $# -ge 2 ] || { echo "software-design: --stack needs a value" >&2; exit 1; }
      STACKS="$STACKS $2"; shift 2 ;;
    --force) FORCE=1; shift ;;
    --hotspots) HOTSPOTS=1; shift ;;
    *) echo "software-design: bad argument: $1" >&2; exit 1 ;;
  esac
done

DEFAULT_STACKS=0
if [ -z "$STACKS" ]; then
  DEFAULT_STACKS=1
  STACKS="$(bash "$SD_SCRIPTS/detect.sh" . 2>/dev/null | sed -n 's/.*"stacks":\[\([^]]*\)\].*/\1/p' | tr -d '" ' | tr ',' ' ')"
fi
# `layout` is a pseudo-stack: default runs include it when design/layout.txt exists.
if [ "$DEFAULT_STACKS" = 1 ] && [ -f design/layout.txt ] && [ -f "$SD_SCRIPTS/layout.sh" ]; then
  STACKS="$STACKS layout"
fi
if [ -z "$(echo $STACKS)" ]; then
  echo "software-design: baseline: no stacks detected" >&2
  exit 1
fi

TMP="$(mktemp -d "${TMPDIR:-/tmp}/sd-baseline.XXXXXX")" || exit 1
trap 'rm -rf "${TMP:?}"' EXIT

# Refuse before doing any work when a baseline for a target stack already exists.
if [ "$HOTSPOTS" = 0 ] && [ "$FORCE" = 0 ]; then
  for s in $STACKS; do
    for f in "$BL/$s"-*.txt "$BL/$s.baselined"; do
      if [ -f "$f" ]; then
        echo "software-design: baseline exists for $s; use --force to replace it" >&2
        exit 1
      fi
    done
  done
fi

# Collect every stack's raw fingerprint lines (stack TAB tool|rule|path|message).
: >"$TMP/all"
for s in $STACKS; do
  if [ "$s" = layout ]; then
    bash "$SD_SCRIPTS/layout.sh" fingerprints >"$TMP/fp.$s" 2>"$TMP/err.$s" </dev/null
  else
    if [ ! -f "$SD_SCRIPTS/stacks/$s.sh" ]; then
      echo "software-design: baseline: no adapter for $s" >&2
      exit 1
    fi
    (
      # reason: library path is resolved at run time
      # shellcheck disable=SC1090
      . "$SD_SCRIPTS/stacks/$s.sh" || exit 1
      declare -F "sd_${s}_fingerprints" >/dev/null || exit 1
      "sd_${s}_fingerprints"
    ) >"$TMP/fp.$s" 2>"$TMP/err.$s" </dev/null
  fi
  rc=$?
  if [ "$rc" != 0 ]; then
    echo "software-design: baseline: fingerprints failed for $s (exit $rc)" >&2
    exit 1
  fi
  awk -v s="$s" 'NF { print s "\t" $0 }' "$TMP/fp.$s" >>"$TMP/all"
done

# fp_lines FILE TOOL: that tool's fingerprints -> normalized section 7 lines.
fp_lines() {
  awk -F'\t' -v t="$2" '
    { l = $2; i = index(l, "|"); if (i == 0 || substr(l, 1, i - 1) != t) next
      r = substr(l, i + 1); j = index(r, "|"); if (j == 0) next
      rule = substr(r, 1, j - 1); r = substr(r, j + 1); k = index(r, "|"); if (k == 0) next
      printf "%s:0 %s %s\n", substr(r, 1, k - 1), rule, substr(r, k + 1) }' "$1" |
    sd_fingerprint_normalize "$2"
}

if [ "$HOTSPOTS" = 1 ]; then
  awk -F'\t' '{ l = $2; i = index(l, "|"); r = substr(l, i + 1); j = index(r, "|"); r = substr(r, j + 1)
                k = index(r, "|"); print substr(r, 1, k - 1) }' "$TMP/all" | LC_ALL=C sort | uniq -c |
    while read -r n p; do
      p="${p# }"
      churn=1
      if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
        c="$(git log --oneline -- "$p" 2>/dev/null | wc -l | tr -d ' ')"
        [ -n "$c" ] && [ "$c" -gt 0 ] && churn="$c"
      fi
      echo "$((n * churn)) $p $n"
    done | LC_ALL=C sort -t ' ' -k1,1nr -k2 | head -10 |
      awk '{ c = $NF; sub(/^[0-9]+ /, ""); sub(/ [0-9]+$/, ""); print $0, c }'
  exit 0
fi

# Write the baseline files and counts.txt.
mkdir -p "$BL" || exit 1
if [ "$FORCE" = 1 ]; then
  for s in $STACKS; do
    for f in "$BL/$s"-*.txt; do [ -f "$f" ] && rm -f "${f:?}"; done
  done
fi
: >"$TMP/newcounts"
for s in $STACKS; do
  awk -F'\t' -v s="$s" '$1 == s { i = index($2, "|"); print substr($2, 1, i - 1) }' "$TMP/all" |
    LC_ALL=C sort -u >"$TMP/tools.$s"
  while IFS= read -r tool; do
    [ -n "$tool" ] || continue
    awk -F'\t' -v s="$s" '$1 == s' "$TMP/all" >"$TMP/in"
    fp_lines "$TMP/in" "$tool" >"$BL/$s-$tool.txt"
    echo "$s-$tool $(wc -l <"$BL/$s-$tool.txt" | tr -d ' ')" >>"$TMP/newcounts"
  done <"$TMP/tools.$s"
done
# Empty per-stack marker: a zero-violation baseline still counts as existing (not a .txt file).
for s in $STACKS; do : >"$BL/$s.baselined"; done
# Keep counts (keyed by baseline file stem) for baseline files not rewritten in this run. A legacy
# `<tool> N` line is carried onto every other stem of a tool this run wrote (contract section 7
# partial-write rule) and dropped; with no stem of that tool written it is kept unchanged.
: >"$TMP/keep"
if [ -f "$BL/counts.txt" ]; then
  for f in "$BL"/*-*.txt; do
    [ -f "$f" ] || continue
    b="${f##*/}"; b="${b%.txt}"; t="${b#*-}"
    if awk -v k="$b" '$1 == k { f = 1 } END { exit !f }' "$TMP/newcounts"; then continue; fi
    old="$(awk -v k="$b" '$1 == k { print $2 }' "$BL/counts.txt")"
    if [ -n "$old" ]; then echo "$b $old" >>"$TMP/keep"; continue; fi
    leg="$(awk -v k="$t" '$1 == k { print $2 }' "$BL/counts.txt")"
    [ -n "$leg" ] || continue
    if awk -v t="$t" '{ i = index($1, "-"); if (substr($1, i + 1) == t) f = 1 } END { exit !f }' "$TMP/newcounts"; then
      echo "$b $leg" >>"$TMP/keep"
    else
      echo "$t $leg" >>"$TMP/keep"
    fi
  done
fi
cat "$TMP/keep" "$TMP/newcounts" | LC_ALL=C sort -u >"$TMP/counts.out"
awk '{ last[$1] = $2 } END { for (t in last) print t, last[t] }' "$TMP/counts.out" | LC_ALL=C sort >"$BL/counts.txt"

if [ "$FORCE" = 1 ]; then
  echo "software-design: baseline replaced with --force; counts may have risen, commit it, ratchet compares against HEAD and exits 2 until then"
fi
exit 0
