#!/usr/bin/env bash
# postmortem.sh <slug> --artifact <path> [--layer 1..5]
# Turns an escaped defect into a replay task stub. Requires a Layer 1-5 artifact; prose-only
# fixes are refused. Writes design/replay/<slug>.yaml and prints its path.
# Bash 3.2-compatible; POSIX tools only.
set -u

usage() { echo "usage: postmortem.sh <slug> --artifact <path> [--layer 1..5]"; }
die() { echo "postmortem: $1" >&2; exit 2; }

slug=""; artifact=""; layer="unspecified"
while [ $# -gt 0 ]; do
  case "$1" in
    --artifact) [ $# -ge 2 ] || die "--artifact needs a path"; artifact="$2"; shift 2 ;;
    --layer) [ $# -ge 2 ] || die "--layer needs 1..5"; layer="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    -*) die "unknown option $1" ;;
    *) [ -z "$slug" ] || die "unexpected argument $1"; slug="$1"; shift ;;
  esac
done

[ -n "$slug" ] || die "slug required; $(usage)"
case "$slug" in
  *[!A-Za-z0-9._-]*|.*|-*) die "bad slug '$slug' (letters, digits, . _ - only)" ;;
esac
[ -n "$artifact" ] || die "refused: --artifact <path> is required (a Layer 1-5 check, not prose)"
[ -f "$artifact" ] || die "refused: artifact does not exist: $artifact"
case "$layer" in unspecified|1|2|3|4|5) ;; *) die "--layer must be 1..5" ;; esac

root=$(git rev-parse --show-toplevel 2>/dev/null) || root=$(pwd -P)
root=$(cd "$root" && pwd -P)

# Resolve symlinks (follow chains) so a link to a prose file is judged by its target.
resolve() {
  r=$1; n=0
  while [ -L "$r" ] && [ $n -lt 20 ]; do
    t=$(readlink "$r")
    case "$t" in /*) r=$t ;; *) r="$(dirname "$r")/$t" ;; esac
    n=$((n+1))
  done
  d=$(cd "$(dirname "$r")" 2>/dev/null && pwd -P) || d=$(dirname "$r")
  printf '%s/%s' "$d" "$(basename "$r")"
}
real=$(resolve "$artifact")
lreal=$(printf '%s' "$real" | tr 'A-Z' 'a-z')
lbase=${lreal##*/}
lart=$(printf '%s' "$artifact" | tr 'A-Z' 'a-z'); labase=${lart##*/}
for b in "$lbase" "$labase"; do
  case "$b" in
    agents.md|claude.md|review-checklist.md|*.instructions.md|readme.md) die "refused: prose-only artifact: $artifact" ;;
  esac
done
for p in "$lreal" "$lart"; do
  case "/$p" in
    */.cursor/rules/*) die "refused: prose-only artifact: $artifact" ;;
  esac
done

# Record the artifact path relative to the repo root.
case "$real" in
  "$root"/*) relart=${real#$root/} ;;
  *) relart=$artifact ;;
esac
# Keep the link's own location when it lives in the repo (record what the user named).
absart="$(cd "$(dirname "$artifact")" && pwd -P)/$(basename "$artifact")"
case "$absart" in "$root"/*) relart=${absart#$root/} ;; esac

commit=$(git rev-parse --short HEAD 2>/dev/null) || commit="unknown"
here=$(cd "$(dirname "$0")" && pwd)
tmpl="$here/../assets/templates/replay-task.yaml"
[ -f "$tmpl" ] || die "template missing: $tmpl"

outdir="$root/design/replay"
out="$outdir/$slug.yaml"
[ ! -e "$out" ] || die "refused: $out already exists"
mkdir -p "$outdir" || die "cannot create $outdir"

# YAML double-quoted scalar: escape \ and ", then sed-replacement metacharacters (| & \).
q() { printf '"%s"' "$(printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')"; }
sub() { printf '%s' "$1" | sed -e 's/[\\&|]/\\&/g'; }
sed -e "s|@ID@|$(sub "$(q "$slug")")|" \
    -e "s|@COMMIT@|$(sub "$(q "$commit")")|" \
    -e "s|@ARTIFACT@|$(sub "$(q "$relart")")|" \
    -e "s|@LAYER@|$(sub "$(q "$layer")")|" "$tmpl" > "$out" || die "cannot write $out"
echo "$out"
