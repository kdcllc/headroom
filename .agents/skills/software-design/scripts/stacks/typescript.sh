#!/usr/bin/env bash
# TypeScript stack adapter (references/contract.md section 6). Sourced by scripts/gate.
# Layers: biome | eslint+prettier (format/lint), tsc (types), depcruise (architecture),
# knip (dead code, full only), affected tests (closure), StrykerJS (opt-in mutation).
# Tools resolve from the project's node_modules (never downloaded). Missing tool: one stderr
# line and return 1. Bash 3.2-compatible, POSIX tools only.

SD_TS_REASON=""

sd_ts_is_code() { # path -> 0 for a TS/JS source file
  case "$1" in
    *.d.ts) return 1 ;;
    *.ts | *.tsx | *.mts | *.cts | *.js | *.jsx | *.mjs | *.cjs) return 0 ;;
  esac
  return 1
}

sd_ts_pm() { # lockfile -> npm|pnpm|yarn|bun
  if [ -f pnpm-lock.yaml ]; then echo pnpm
  elif [ -f yarn.lock ]; then echo yarn
  elif [ -f bun.lock ] || [ -f bun.lockb ]; then echo bun
  else echo npm; fi
}

sd_ts_have() { [ -x "node_modules/.bin/$1" ]; } # tool installed locally

sd_ts_run() { # TOOL ARGS... : run a local tool through the package manager, never installing
  local t="$1"
  shift
  case "$(sd_ts_pm)" in
    pnpm) pnpm exec "$t" "$@" ;;
    yarn) yarn run "$t" "$@" ;;
    bun) bunx --no-install "$t" "$@" ;;
    *) npx --no-install "$t" "$@" ;;
  esac
}

sd_ts_runner() { # the package-manager runner binary for this repo
  case "$(sd_ts_pm)" in pnpm) echo pnpm ;; yarn) echo yarn ;; bun) echo bunx ;; *) echo npx ;; esac
}

sd_ts_runner_ok() { # node and the package-manager runner are on PATH
  command -v node >/dev/null 2>&1 || return 1
  command -v "$(sd_ts_runner)" >/dev/null 2>&1
}

sd_ts_need() { # TOOL -> 0 when installed; else records the reason and returns 1
  if ! sd_ts_runner_ok; then
    if [ -z "$SD_TS_REASON" ]; then
      if command -v node >/dev/null 2>&1; then
        SD_TS_REASON="$(sd_ts_runner) not found (install $(sd_ts_runner))"
      else
        SD_TS_REASON="node not found (install Node.js)"
      fi
    fi
    return 1
  fi
  sd_ts_have "$1" && return 0
  [ -z "$SD_TS_REASON" ] && SD_TS_REASON="$1 not found (install it as a devDependency)"
  return 1
}

sd_ts_strip() { # drop ANSI escapes
  sed -e "s/$(printf '\033')\[[0-9;]*[A-Za-z]//g"
}

# --- configuration detection (prefer what the repo already uses) ---------------------------
sd_ts_has_cfg() { # glob... -> 0 when any exists
  local g
  for g in "$@"; do [ -e "$g" ] && return 0; done
  return 1
}
sd_ts_fmt_mode() { # biome | eslint | prettier | eslint+prettier
  if sd_ts_has_cfg biome.json biome.jsonc; then echo biome; return; fi
  local m=""
  sd_ts_has_cfg eslint.config.* .eslintrc .eslintrc.* && m="eslint"
  sd_ts_has_cfg .prettierrc .prettierrc.* prettier.config.* && m="${m:+$m+}prettier"
  echo "${m:-biome}"
}
sd_ts_depcruise_cfg() {
  local f
  for f in .dependency-cruiser.cjs .dependency-cruiser.js .dependency-cruiser.mjs .dependency-cruiser.json; do
    [ -f "$f" ] && { echo "$f"; return 0; }
  done
  return 1
}
sd_ts_src() { if [ -d src ]; then echo src; else echo .; fi; }

# --- per-tool runners: print `path:line rule message` lines, set SD_TS_REASON on infra ------
sd_ts_failed() { # TOOL RC PARSEDFILE -> 1 (and records the reason) when the tool failed without diagnostics
  if [ "$2" != 0 ] && [ ! -s "$3" ]; then
    [ -z "$SD_TS_REASON" ] && SD_TS_REASON="$1 failed to run (exit $2; check its config)"
    return 1
  fi
  return 0
}

sd_ts_fmt_lines() { # PATH... (empty = whole repo)
  local mode paths="$*" raw par rc bad=0
  [ $# -eq 0 ] && paths="."
  mode="$(sd_ts_fmt_mode)"
  raw="$(mktemp "${TMPDIR:-/tmp}/sd-ts.XXXXXX")" || return 1
  par="$(mktemp "${TMPDIR:-/tmp}/sd-ts.XXXXXX")" || return 1
  case "$mode" in
    *biome*)
      sd_ts_need biome || { rm -f "$raw" "$par"; return 1; }
      # reason: intentional word splitting of a trusted space-separated list
      # shellcheck disable=SC2086
      sd_ts_run biome check --reporter=github --max-diagnostics=none --colors=off --no-errors-on-unmatched $paths >"$raw" 2>/dev/null
      rc=$?
      awk -v cwd="$PWD/" '
          /^::(error|warning) / {
            s = $0; sub(/^::[a-z]+ /, "", s)
            msg = s; sub(/^[^:]*::/, "", msg)
            hdr = substr(s, 1, length(s) - length(msg) - 2)
            n = split(hdr, kv, ",")
            title = ""; file = ""; line = 1
            for (i = 1; i <= n; i++) {
              if (kv[i] ~ /^title=/) title = substr(kv[i], 7)
              else if (kv[i] ~ /^file=/) file = substr(kv[i], 6)
              else if (kv[i] ~ /^line=/) line = substr(kv[i], 6)
            }
            if (index(file, cwd) == 1) file = substr(file, length(cwd) + 1)
            print file ":" line " " title " " msg
          }' "$raw" >"$par"
      cat "$par"
      sd_ts_failed biome "$rc" "$par" || bad=1
      ;;
  esac
  case "$mode" in
    *eslint*)
      sd_ts_need eslint || { rm -f "$raw" "$par"; return 1; }
      # reason: intentional word splitting of a trusted space-separated list
      # shellcheck disable=SC2086
      sd_ts_run eslint --no-color -f stylish $paths >"$raw" 2>/dev/null
      rc=$?
      awk -v cwd="$PWD/" '/^[^ ].*[^ ]$/ && !/^✖/ { file = $0; if (index(file, cwd) == 1) file = substr(file, length(cwd) + 1); next }
             /^ +[0-9]+:[0-9]+ / { l = $1; sub(/:.*/, "", l); rule = $NF; $1 = ""; $NF = ""; sub(/^ +error +|^ +warning +/, "", $0)
               gsub(/^ +| +$/, ""); print file ":" l " " rule " " $0 }' "$raw" >"$par"
      cat "$par"
      sd_ts_failed eslint "$rc" "$par" || bad=1
      ;;
  esac
  case "$mode" in
    *prettier*)
      sd_ts_need prettier || { rm -f "$raw" "$par"; return 1; }
      # reason: intentional word splitting of a trusted space-separated list
      # shellcheck disable=SC2086
      sd_ts_run prettier --check $paths >"$raw" 2>&1
      rc=$?
      sed -n 's/^\[warn\] \(.*[^ ]\)$/\1/p' "$raw" |
        awk '/ / { next } { print $0 ":1 prettier file is not formatted" }' >"$par"
      cat "$par"
      sd_ts_failed prettier "$rc" "$par" || bad=1
      ;;
  esac
  rm -f "$raw" "$par"
  return $bad
}

sd_ts_tsc_lines() { # [PATH...] filter output to these paths when given
  [ -f tsconfig.json ] || return 0
  sd_ts_need tsc || return 1
  local filt="$*" raw par rc
  raw="$(mktemp "${TMPDIR:-/tmp}/sd-ts.XXXXXX")" || return 1
  par="$(mktemp "${TMPDIR:-/tmp}/sd-ts.XXXXXX")" || return 1
  sd_ts_run tsc --noEmit -p tsconfig.json --pretty false >"$raw" 2>/dev/null
  rc=$?
  awk -v cfg="tsconfig.json" '
      /^error TS[0-9]+: / { # no (line,col) location: attribute to the tsconfig the run used
        r = $0; sub(/^error /, "", r); sub(/:.*/, "", r)
        m = $0; sub(/^error TS[0-9]+: /, "", m)
        print cfg ":1 " r " " m
        next
      }
      match($0, /^[^(]+\([0-9]+,[0-9]+\): (error|warning) TS[0-9]+: /) {
        p = $0; sub(/\(.*/, "", p)
        ln = $0; sub(/^[^(]+\(/, "", ln); sub(/,.*/, "", ln)
        rule = $0; sub(/^[^(]+\([0-9]+,[0-9]+\): (error|warning) /, "", rule); sub(/:.*/, "", rule)
        msg = $0; sub(/^[^(]+\([0-9]+,[0-9]+\): (error|warning) TS[0-9]+: /, "", msg)
        print p ":" ln " " rule " " msg
      }' "$raw" >"$par"
  if ! sd_ts_failed tsc "$rc" "$par"; then rm -f "$raw" "$par"; return 1; fi
  awk -v filt="$filt" '
      BEGIN { n = split(filt, F, " ") }
      { p = $0; sub(/:[0-9]+ .*/, "", p)
        if (n > 0) { ok = (p == "tsconfig.json"); for (i = 1; i <= n; i++) if (F[i] == p) ok = 1; if (!ok) next }
        print }' "$par"
  rm -f "$raw" "$par"
  return 0
}

sd_ts_depcruise_lines() {
  local cfg tmp rc
  cfg="$(sd_ts_depcruise_cfg)" || return 0
  sd_ts_need depcruise || return 1
  tmp="$(mktemp "${TMPDIR:-/tmp}/sd-ts.XXXXXX")" || return 1
  local known=""
  [ -f .dependency-cruiser-known-violations.json ] && known="--ignore-known .dependency-cruiser-known-violations.json"
  # reason: intentional word splitting of a trusted space-separated list
  # shellcheck disable=SC2086
  sd_ts_run depcruise "$(sd_ts_src)" -c "$cfg" -T err $known 2>/dev/null | sd_ts_strip >"$tmp"
  rc=$?
  awk '
    /^ *(error|warn) [^ :]+: / {
      s = $0; sub(/^ *(error|warn) /, "", s)
      rule = s; sub(/: .*/, "", rule)
      rest = s; sub(/^[^:]*: /, "", rest)
      from = rest; sub(/ → .*/, "", from)
      print from ":1 " rule " " rest
    }' "$tmp"
  if ! grep -q -e '^ *error ' -e '^ *warn ' -e 'no dependency violations' "$tmp"; then
    SD_TS_REASON="${SD_TS_REASON:-depcruise failed to run (check $cfg)}"
    rm -f "$tmp"
    return 1
  fi
  rm -f "$tmp"
  return 0
}

sd_ts_knip_lines() {
  sd_ts_need knip || return 1
  local tmp
  tmp="$(mktemp "${TMPDIR:-/tmp}/sd-ts.XXXXXX")" || return 1
  sd_ts_run knip --no-progress --reporter compact --include files,exports,types,duplicates 2>/dev/null | sd_ts_strip >"$tmp"
  if [ ! -s "$tmp" ] && ! sd_ts_run knip --no-progress --include files >/dev/null 2>&1; then
    # empty output is clean only when a second, cheap run also exits 0
    SD_TS_REASON="${SD_TS_REASON:-knip failed to run (needs typescript < 7)}"
    rm -f "$tmp"
    return 1
  fi
  awk '
    /^Unused .* \([0-9]+\)$/ { r = tolower($0); sub(/ \([0-9]+\)$/, "", r); gsub(/ /, "-", r); next }
    /^[^ ].*/ && r != "" {
      p = $0; names = ""
      if (match($0, /: /)) { p = substr($0, 1, RSTART - 1); names = substr($0, RSTART + 2) }
      print p ":1 knip-" r " " (names == "" ? "unused" : names)
    }' "$tmp"
  rm -f "$tmp"
  return 0
}

# --- affected tests (closure) ----------------------------------------------------------------
sd_ts_tests_lines() { # uses SD_CHANGED_FILES
  local files="" f first="" cmd=""
  while IFS= read -r f; do
    if [ -n "$f" ] && [ -e "$f" ] && sd_ts_is_code "$f"; then
      files="$files $f"
      [ -z "$first" ] && first="$f"
    fi
  done <<EOF
${SD_CHANGED_FILES:-}
EOF
  [ -z "$files" ] && return 0
  if [ -f nx.json ] && sd_ts_have nx; then cmd="nx affected -t test"
  elif [ -f turbo.json ] && sd_ts_have turbo; then cmd="turbo run test --filter=...[origin/HEAD]"
  elif sd_ts_have vitest; then cmd="vitest related --run $files"
  elif sd_ts_have jest; then cmd="jest --findRelatedTests --passWithNoTests $files"
  else return 0; fi
  local tmp rc
  tmp="$(mktemp "${TMPDIR:-/tmp}/sd-ts.XXXXXX")" || return 1
  # reason: intentional word splitting of a trusted space-separated list
  # shellcheck disable=SC2086
  sd_ts_run $cmd </dev/null >"$tmp" 2>&1
  rc=$?
  if [ "$rc" != 0 ]; then
    sd_ts_strip <"$tmp" | grep -e 'FAIL' -e 'Error' | head -5 |
      awk -v p="$first" '{ gsub(/^ +/, ""); print p ":1 tests " $0 }'
    [ -s "$tmp" ] && ! grep -q -e FAIL -e Error "$tmp" && echo "$first:1 tests affected tests failed (exit $rc)"
  fi
  rm -f "$tmp"
  return 0
}

# --- collectors -------------------------------------------------------------------------------
sd_ts_finish() { # LINESFILE -> prints lines, returns 2 | 1 | 0
  # a tool that failed without diagnostics must not vanish behind other tools' violations: report it as a skip
  if [ -s "$1" ]; then
    cat "$1"
    [ -n "$SD_TS_REASON" ] && echo "software-design: skipped $SD_TS_REASON" >&2
    return 2
  fi
  if [ -n "$SD_TS_REASON" ]; then echo "$SD_TS_REASON" >&2; return 1; fi
  return 0
}

sd_ts_files_in() { # PATH... -> code files only, one per line
  local f
  for f in "$@"; do sd_ts_is_code "$f" && printf '%s\n' "$f"; done
}

sd_typescript_applies() {
  [ -f package.json ] || [ -f tsconfig.json ] || return 1
  [ $# -eq 0 ] && return 0
  local f
  for f in "$@"; do sd_ts_is_code "$f" && return 0; done
  return 1
}

sd_typescript_fix() {
  SD_TS_REASON=""
  local fl="" f mode
  for f in "$@"; do sd_ts_is_code "$f" && [ -e "$f" ] && fl="$fl $f"; done
  if [ $# -gt 0 ] && [ -z "$fl" ]; then return 0; fi
  [ -z "$fl" ] && fl="."
  mode="$(sd_ts_fmt_mode)"
  case "$mode" in
    *biome*)
      sd_ts_need biome || { echo "$SD_TS_REASON" >&2; return 1; }
      # reason: intentional word splitting of a trusted space-separated list
      # shellcheck disable=SC2086
      sd_ts_run biome check --write --colors=off $fl >/dev/null 2>&1 ;;
  esac
  case "$mode" in
    *eslint*)
      sd_ts_need eslint || { echo "$SD_TS_REASON" >&2; return 1; }
      # reason: intentional word splitting of a trusted space-separated list
      # shellcheck disable=SC2086
      sd_ts_run eslint --fix $fl >/dev/null 2>&1 ;;
  esac
  case "$mode" in
    *prettier*)
      sd_ts_need prettier || { echo "$SD_TS_REASON" >&2; return 1; }
      # reason: intentional word splitting of a trusted space-separated list
      # shellcheck disable=SC2086
      sd_ts_run prettier --write $fl >/dev/null 2>&1 ;;
  esac
  return 0
}

sd_typescript_check_file() {
  SD_TS_REASON=""
  local tmp fl rc
  fl="$(sd_ts_files_in "$@" | tr '\n' ' ')"
  [ -z "$fl" ] && return 0
  tmp="$(mktemp "${TMPDIR:-/tmp}/sd-ts.XXXXXX")" || return 1
  # reason: intentional word splitting of a trusted space-separated list
  # shellcheck disable=SC2086
  sd_ts_fmt_lines $fl >"$tmp"
  # reason: intentional word splitting of a trusted space-separated list
  # shellcheck disable=SC2086
  sd_ts_tsc_lines $fl >>"$tmp"
  sd_ts_finish "$tmp"
  rc=$?
  rm -f "$tmp"
  return $rc
}

sd_typescript_check_closure() {
  SD_TS_REASON=""
  local tmp fl="" f rc
  while IFS= read -r f; do
    [ -n "$f" ] && [ -e "$f" ] && sd_ts_is_code "$f" && fl="$fl $f"
  done <<EOF
${SD_CHANGED_FILES:-}
EOF
  [ -z "$fl" ] && return 0
  tmp="$(mktemp "${TMPDIR:-/tmp}/sd-ts.XXXXXX")" || return 1
  # reason: intentional word splitting of a trusted space-separated list
  # shellcheck disable=SC2086
  sd_ts_fmt_lines $fl >"$tmp"
  sd_ts_tsc_lines >>"$tmp"
  sd_ts_depcruise_lines >>"$tmp"
  sd_ts_tests_lines >>"$tmp"
  sd_ts_finish "$tmp"
  rc=$?
  rm -f "$tmp"
  return $rc
}

sd_typescript_check_full() {
  SD_TS_REASON=""
  local tmp rc
  tmp="$(mktemp "${TMPDIR:-/tmp}/sd-ts.XXXXXX")" || return 1
  { sd_ts_fmt_lines; sd_ts_tsc_lines; sd_ts_depcruise_lines; sd_ts_knip_lines; } >"$tmp"
  sd_ts_finish "$tmp"
  rc=$?
  rm -f "$tmp"
  return $rc
}

sd_typescript_fingerprints() {
  # shellcheck source=../lib/common.sh
  . "$(dirname "${BASH_SOURCE[0]}")/../lib/common.sh"
  SD_TS_REASON=""
  local fmt
  fmt="$(sd_ts_fmt_mode | sed 's/+.*//')"
  {
    sd_ts_fmt_lines | sd_fingerprint_normalize "$fmt"
    sd_ts_tsc_lines | sd_fingerprint_normalize tsc
    sd_ts_depcruise_lines | sd_fingerprint_normalize depcruise
    sd_ts_knip_lines | sd_fingerprint_normalize knip
  } | LC_ALL=C sort -u
  if [ -n "$SD_TS_REASON" ]; then echo "$SD_TS_REASON" >&2; return 1; fi
  return 0
}

sd_typescript_mutation() {
  SD_TS_REASON=""
  sd_ts_need stryker || { echo "$SD_TS_REASON" >&2; return 1; }
  local fl="" f src tmp raw rc
  src="${SD_CHANGED_FILES:-}"
  [ -z "$src" ] && src="$(git -c core.quotepath=off diff --name-only HEAD 2>/dev/null)"
  while IFS= read -r f; do
    case "$f" in
      *.test.* | *.spec.* | */__tests__/* | */tests/* | *.config.* | .*rc.* | */.*rc.* | .dependency-cruiser.*) continue ;;
      src/*) ;;
      *.cjs | *.mjs) continue ;;
    esac
    [ -n "$f" ] && [ -e "$f" ] && sd_ts_is_code "$f" && fl="${fl:+$fl,}$f"
  done <<EOF
$src
EOF
  [ -z "$fl" ] && return 0
  tmp="$(mktemp "${TMPDIR:-/tmp}/sd-ts.XXXXXX")" || return 1
  raw="$(mktemp "${TMPDIR:-/tmp}/sd-ts.XXXXXX")" || return 1
  sd_ts_run stryker run --incremental --mutate "$fl" --reporters clear-text </dev/null >"$raw" 2>/dev/null
  rc=$?
  sd_ts_strip <"$raw" |
    awk '/^\[(Survived|NoCoverage)\]/ {
           st = tolower($1); gsub(/[][]/, "", st); m = $0; sub(/^\[[A-Za-z]+\] /, "", m)
           if ((getline nxt) > 0 && match(nxt, /^[^ ]+:[0-9]+:[0-9]+/)) {
             split(substr(nxt, 1, RLENGTH), a, ":"); print a[1] ":" a[2] " stryker-" st " " m } }' >"$tmp"
  rm -f "$raw"
  if [ ! -s "$tmp" ] && [ "$rc" != 0 ]; then
    echo "stryker failed to run (exit $rc; check stryker.config.*)" >&2
    rm -f "$tmp"
    return 1
  fi
  if [ -s "$tmp" ]; then cat "$tmp"; rm -f "$tmp"; return 2; fi
  rm -f "$tmp"
  return 0
}
