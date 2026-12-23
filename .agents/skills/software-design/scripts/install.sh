#!/usr/bin/env bash
# install.sh [--profile lean|strict] [--stack S] [--hooks claude,cursor,copilot,git] [--dry-run]
#            [--allow-absolute] [root]
# Idempotent installer (contract sections 8-9). It creates missing files, prints `merge: <path>`
# plus the snippet for an existing file whose rendered content differs, appends the
# `design/.preflight-*` line to .gitignore, and writes design/profile.json only when absent.
# Silent when everything is already installed.
# Bash 3.2-compatible, POSIX tools only.
set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
SKILL="$(cd "$HERE/.." && pwd)"
TPL="$SKILL/assets/templates"

profile=lean; hooks="claude,cursor,copilot,git"; dry=0; root=""; stacks=""; allow_abs=0
die() { echo "software-design: $1" >&2; exit 1; }
need() { # option value-count next-arg: the option's value must exist and not look like an option
  [ "$2" -ge 2 ] && [ -n "$3" ] && case "$3" in -*) false ;; *) true ;; esac || die "$1 requires a value"
}
while [ $# -gt 0 ]; do
  case "$1" in
    --profile) need "$1" $# "${2:-}"; profile="$2"; shift ;;
    --stack) need "$1" $# "${2:-}"
      case "$2" in ,* | *, | *,,*) die "bad stack: $2" ;; esac
      stacks="$stacks $(printf '%s' "$2" | tr ',' ' ')"; shift ;;
    --hooks) need "$1" $# "${2:-}"; hooks="$2"; shift ;;
    --dry-run) dry=1 ;;
    --allow-absolute) allow_abs=1 ;;
    -*) die "unknown option: $1" ;;
    *) [ -z "$root" ] || die "usage: install.sh [options] [root] (got more than one root)"; root="$1" ;;
  esac
  shift
done

# Validate everything before writing anything.
case "$profile" in lean | strict) ;; *) die "bad profile: $profile" ;; esac
case "$hooks" in "" | ,* | *, | *,,*) die "bad hooks: $hooks" ;; esac
for h in $(printf '%s' "$hooks" | tr ',' ' '); do
  case "$h" in claude | cursor | copilot | git) ;; *) die "unknown hook target: $h" ;; esac
done
for s in $stacks; do
  case "$s" in python | dotnet | typescript) ;; *) die "bad stack: $s" ;; esac
done
[ -n "$root" ] || root="."
[ -d "$root" ] || die "root not found: $root"
root="$(cd "$root" && pwd)"

# Path of gate as the hook commands see it: repo-relative when inside root, else absolute
# (only with --allow-absolute).
GATE="$HERE/gate"
PROJ=""
case "$GATE" in
  "$root"/*) GATE="${GATE#"$root"/}"; PROJ='${CLAUDE_PROJECT_DIR:-.}/' ;;
  *)
    [ "$allow_abs" = 1 ] || die "skill is outside $root; vendor it first (npx skills add kdcllc/skills --skill software-design) or pass --allow-absolute"
    echo "software-design: hooks use an absolute path and are not portable" >&2 ;;
esac

esc() { printf '%s' "$1" | sed -e 's/[\\&|]/\\&/g'; }
render() { # template-file proj -> stdout
  sed -e "s|{{GATE}}|$(esc "$GATE")|g" -e "s|{{PROJ}}|$(esc "$2")|g" "$1"
}

# install_file SRC TARGET(rel) PROJ [no-snippet]
install_file() {
  local src="$1" rel="$2" proj="$3" out="$root/$2" tmp
  tmp="$(mktemp "${TMPDIR:-/tmp}/sd-inst.XXXXXX")" || return 0
  render "$src" "$proj" >"$tmp"
  if [ ! -e "$out" ]; then
    if [ "$dry" = 1 ]; then echo "would create: $rel"
    else mkdir -p "$(dirname "$out")" && cp "$tmp" "$out" && echo "created: $rel"; fi
  elif ! cmp -s "$tmp" "$out"; then
    echo "merge: $rel"
    cat "$tmp"
  fi
  rm -f "$tmp"
}

newprof="$("$HERE/detect.sh" "$root" 2>/dev/null)"
prof="$root/design/profile.json"

# Stack templates: assets/templates/<stack>/** -> same relative path in the repo.
if [ -z "$stacks" ]; then
  if [ -e "$prof" ]; then
    stacks="$(sed -n 's/.*"stacks":\[\([^]]*\)\].*/\1/p' "$prof" 2>/dev/null | tr -d '"' | tr ',' ' ')"
  else
    stacks="$(printf '%s' "$newprof" | sed -n 's/.*"stacks":\[\([^]]*\)\].*/\1/p' | tr -d '"' | tr ',' ' ')"
  fi
fi
for s in $stacks; do
  [ -d "$TPL/$s" ] || continue
  (cd "$TPL/$s" && find . -type f | sed 's|^\./||' | LC_ALL=C sort) | while IFS= read -r f; do
    install_file "$TPL/$s/$f" "$f" ""
  done
done

variant() { # base ext -> template path for the profile
  if [ "$profile" = strict ] && [ -f "$TPL/hooks/$1.strict.$2" ]; then echo "$TPL/hooks/$1.strict.$2"
  else echo "$TPL/hooks/$1.$2"; fi
}
# lefthook reads any of these names (lefthook.dev/configuration/); never add a second config.
lt=lefthook.yml
for n in lefthook.yml lefthook.yaml .lefthook.yml .lefthook.yaml lefthook.toml .lefthook.toml \
  lefthook.json .lefthook.json lefthook.jsonc .lefthook.jsonc \
  .config/lefthook.yml .config/lefthook.yaml .config/lefthook.toml .config/lefthook.json .config/lefthook.jsonc; do
  if [ -e "$root/$n" ]; then lt="$n"; break; fi
done
case "$lt" in
  *.toml) lt_ext=toml ;;
  *.json | *.jsonc) lt_ext=json ;;
  *) lt_ext=yml ;;
esac
for h in $(echo "$hooks" | tr ',' ' '); do
  case "$h" in
    claude) install_file "$(variant claude-settings json)" ".claude/settings.json" "$PROJ" ;;
    cursor) install_file "$(variant cursor-hooks json)" ".cursor/hooks.json" "" ;;
    copilot) install_file "$(variant copilot-hooks json)" ".github/hooks/software-design.json" "" ;;
    git) install_file "$(variant lefthook "$lt_ext")" "$lt" "" ;;
    *) die "unknown hook target: $h" ;;
  esac
done

# design/profile.json: created when absent; an existing file is never rewritten.
# detected after the templates exist, so a rerun sees the same state and stays silent
newprof="$("$HERE/detect.sh" "$root" 2>/dev/null)"
if [ ! -e "$prof" ]; then
  if [ "$dry" = 1 ]; then echo "would create: design/profile.json"
  elif [ -n "$newprof" ] && mkdir -p "$root/design" && printf '%s\n' "$newprof" >"$prof"; then
    echo "created: design/profile.json"
  fi
elif [ -n "$newprof" ] && ! printf '%s\n' "$newprof" | cmp -s - "$prof"; then
  echo "merge: design/profile.json"
  printf '%s\n' "$newprof"
fi

# design/layout.txt: written from `layout.sh detect` when absent; an existing file is the user's.
if [ ! -e "$root/design/layout.txt" ] && [ -f "$HERE/layout.sh" ]; then
  newlayout="$(bash "$HERE/layout.sh" detect "$root" 2>/dev/null)"
  if [ "$dry" = 1 ]; then echo "would create: design/layout.txt"
  elif [ -n "$newlayout" ] && mkdir -p "$root/design" && printf '%s\n' "$newlayout" >"$root/design/layout.txt"; then
    echo "created: design/layout.txt"
  fi
fi

# ADR from the template only when design/adr/ is empty.
if [ -z "$(ls -A "$root/design/adr" 2>/dev/null)" ]; then
  if [ "$dry" = 1 ]; then echo "would create: design/adr/0001-architecture.md"
  else
    mkdir -p "$root/design/adr" && cp "$TPL/adr/0001-architecture.md" "$root/design/adr/0001-architecture.md" \
      && echo "created: design/adr/0001-architecture.md"
  fi
fi

# .gitignore: append design/.preflight-* only when absent.
if ! grep -qxF 'design/.preflight-*' "$root/.gitignore" 2>/dev/null; then
  if [ "$dry" = 1 ]; then echo "would update: .gitignore"
  else printf 'design/.preflight-*\n' >>"$root/.gitignore" && echo "updated: .gitignore"; fi
fi
exit 0
