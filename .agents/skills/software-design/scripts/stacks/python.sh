#!/usr/bin/env bash
# Python stack adapter: references/contract.md section 6. Sourced by scripts/gate (never executed).
# Required tools: python3, ruff, pyright (matches scripts/preflight.sh). Other tools are optional
#   to install, but a unit that has work to do and lacks its tool is an infra error: import-linter
#   (the repo has a contract), vulture (full scope, .py files exist), pytest (closure, test files
#   exist), mutmut (opt-in mutation); mypy / black / flake8 are used only when the repo configures them.
# A missing tool returns 1 with one stderr line `<tool> not found`, never a stack trace; the gate turns
# that into a skip notice (claude|cursor|copilot) or exit 1 (git|none), contract section 3. A unit with
# nothing to do (no contract, no test files, no .py files) is skipped silently.
# Bash 3.2-compatible, POSIX tools only. Tool flags: references/stacks/python.md (## Verified).

SD_PY_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=../lib/common.sh
. "$SD_PY_DIR/../lib/common.sh"

sd_python__have() { command -v "$1" >/dev/null 2>&1; }

# Python files in the repo (tracked + untracked, not ignored), one per line.
sd_python__list() {
  if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    git -c core.quotepath=off ls-files -co --exclude-standard -- '*.py' '*.pyi' 2>/dev/null | grep -v "^mutants/" | LC_ALL=C sort -u
  else
    find . \( -name node_modules -o -name .git -o -name .venv -o -name venv -o -name __pycache__ \) -prune \
      -o \( -name '*.py' -o -name '*.pyi' \) -type f -print | sed "s|^\./||" | grep -v "^mutants/" | LC_ALL=C sort -u
  fi
}

# Keep only existing .py/.pyi paths from the arguments, one per line.
sd_python__only_py() {
  local f
  for f in "$@"; do
    case "$f" in *.py | *.pyi) [ -f "$f" ] && printf '%s\n' "$f" ;; esac
  done
}

# True when the repo configures TOOL: ruff, mypy, black, flake8, vulture, pyright, importlinter.
sd_python__cfg() {
  case "$1" in
    ruff) [ -f ruff.toml ] || [ -f .ruff.toml ] || grep -qs '^\[tool\.ruff' pyproject.toml ;;
    mypy) [ -f mypy.ini ] || [ -f .mypy.ini ] || grep -qs '^\[tool\.mypy' pyproject.toml || grep -qs '^\[mypy' setup.cfg ;;
    black) grep -qs '^\[tool\.black' pyproject.toml ;;
    flake8) [ -f .flake8 ] || grep -qs '^\[flake8' setup.cfg ;;
    vulture) grep -qs '^\[tool\.vulture' pyproject.toml ;;
    pyright) [ -f pyrightconfig.json ] || grep -qs '^\[tool\.pyright' pyproject.toml ;;
    importlinter) [ -f .importlinter ] || grep -qs '^\[importlinter' setup.cfg || grep -qs '^\[tool\.importlinter' pyproject.toml ;;
  esac
}

# Existing config wins: mypy only when configured and pyright is not; black / flake8 only when
# configured and ruff is not.
sd_python__types_tool() {
  if sd_python__cfg mypy && ! sd_python__cfg pyright && sd_python__have mypy; then echo mypy; else echo pyright; fi
}

sd_python__need() { # tool -> 0 present, else one stderr line and 1
  if sd_python__have "$1"; then return 0; fi
  echo "$1 not found" >&2
  return 1
}

sd_python__need_core() {
  sd_python__need python3 || return 1
  sd_python__need ruff || return 1
  if [ "$(sd_python__types_tool)" = pyright ]; then sd_python__need pyright || return 1; fi
  return 0
}

# --- output converters: tool output on stdin -> `path:line rule message` -----------------------------

sd_python__conv_ruff() { # `path:L:C: RULE [*] message` (ruff --output-format concise)
  awk '
    match($0, /:[0-9]+:[0-9]+: /) {
      path = substr($0, 1, RSTART - 1)
      split(substr($0, RSTART + 1), p, ":"); line = p[1]
      rest = substr($0, RSTART + RLENGTH)
      sub(/^\[\*\] /, "", rest)
      i = index(rest, " "); rule = rest; msg = ""
      if (i > 0) { rule = substr(rest, 1, i - 1); msg = substr(rest, i + 1) }
      sub(/:$/, "", rule); sub(/^\[\*\] /, "", msg)
      print path ":" line " " rule " " msg
    }'
}

sd_python__conv_pyright() { # `  /abs/path:L:C - error: message (reportRule)`; $1 = cwd prefix
  # A long message wraps onto indented continuation lines; the (reportRule) suffix may sit on the last one.
  awk -v cwd="$1/" '
    function flush(   rule, m) {
      if (path == "") return
      rule = "pyright"; m = msg
      if (match(m, /\(report[A-Za-z]+\)$/)) { rule = substr(m, RSTART + 1, RLENGTH - 2); m = substr(m, 1, RSTART - 2) }
      else if (match(last, /\(report[A-Za-z]+\)$/)) rule = substr(last, RSTART + 1, RLENGTH - 2)
      print path ":" line " " rule " " m
      path = ""
    }
    /^[ \t]*\/.*:[0-9]+:[0-9]+ - error: / || /^[ \t]*[A-Za-z]:.*:[0-9]+:[0-9]+ - error: / {
      flush()
      s = $0; sub(/^[ \t]+/, "", s)
      i = index(s, " - error: ")
      loc = substr(s, 1, i - 1); msg = substr(s, i + 10); last = msg
      n = split(loc, a, ":"); col = a[n]; line = a[n - 1]
      path = substr(loc, 1, length(loc) - length(col) - length(line) - 2)
      if (index(path, cwd) == 1) path = substr(path, length(cwd) + 1)
      next
    }
    / - (warning|information): / { flush(); next }
    path != "" && /^[ \t]/ { last = $0; next }
    { flush() }
    END { flush() }'
}

sd_python__conv_mypy() { # `path:L: error: message  [code]`
  awk '
    / error: / && match($0, /:[0-9]+: error: /) {
      path = substr($0, 1, RSTART - 1)
      line = substr($0, RSTART + 1, RLENGTH - 9)
      msg = substr($0, RSTART + RLENGTH); rule = "mypy"
      if (match(msg, /  \[[a-z-]+\]$/)) { rule = substr(msg, RSTART + 3, RLENGTH - 4); msg = substr(msg, 1, RSTART - 1) }
      print path ":" line " " rule " " msg
    }'
}

sd_python__conv_flake8() { # `path:L:C: CODE message`
  awk '
    match($0, /:[0-9]+:[0-9]+: [A-Z]+[0-9]+ /) {
      path = substr($0, 1, RSTART - 1); sub(/^\.\//, "", path)
      split(substr($0, RSTART + 1), p, ":"); line = p[1]
      m = substr($0, RSTART, RLENGTH); split(m, q, " ")
      print path ":" line " " q[2] " " substr($0, RSTART + RLENGTH)
    }'
}

sd_python__conv_vulture() { # `path:L: unused import 'x' (90% confidence)`
  awk '
    match($0, /:[0-9]+: /) {
      print substr($0, 1, RSTART - 1) ":" substr($0, RSTART + 1, RLENGTH - 3) " vulture " substr($0, RSTART + RLENGTH)
    }'
}

# import-linter: `- a.b -> c.d (l.6)` under a contract heading. Module -> file path is resolved by the
# caller-provided root list (SD_PY_ROOTS, default ". src").
sd_python__conv_importlinter() {
  local roots="${SD_PY_ROOTS:-. src}" r
  awk -v roots="$roots" '
    function modpath(m,   n, i, base, c) {
      n = split(roots, R, " ")
      base = m; gsub(/\./, "/", base)
      for (i = 1; i <= n; i++) {
        pre = (R[i] == "." ? "" : R[i] "/")
        c = pre base ".py"; if ((getline x < c) >= 0) { close(c); return c }
        c = pre base "/__init__.py"; if ((getline x < c) >= 0) { close(c); return c }
      }
      return base ".py"
    }
    { cur = $0 }
    /^-+$/ && prev != "" {
      if (prev == "Broken contracts") inbc = 1
      else if (inbc) name = prev
    }
    inbc && /^-[ \t]+[^ \t]+[ \t]+->[ \t]+[^ \t]+/ {
      imp = $2; tgt = $4; line = 1
      if (match($0, /\(l\.[0-9]+/)) line = substr($0, RSTART + 3, RLENGTH - 3)
      print modpath(imp) ":" line " import-linter " imp " -> " tgt " breaks contract: " name
    }
    { prev = cur }'
}

# --- per-tool runners: each prints converted lines; return 2 on findings, 1 infra, 0 clean ---------

sd_python__run_ruff() { # PATH...  (no paths = whole repo)
  local out rc
  [ $# -eq 0 ] && set -- .
  out="$(ruff check --no-fix --output-format concise --force-exclude --extend-exclude mutants "$@" 2>/dev/null)"
  rc=$?
  if [ "$rc" -ge 2 ]; then echo "ruff failed (exit $rc)" >&2; return 1; fi
  printf '%s\n' "$out" | sd_python__conv_ruff
  [ "$rc" = 1 ] && return 2
  return 0
}

sd_python__run_flake8() {
  local out rc
  out="$(flake8 "$@" 2>/dev/null)"; rc=$?
  printf '%s\n' "$out" | sd_python__conv_flake8
  [ "$rc" = 0 ] && return 0
  return 2
}

sd_python__run_types() { # PATH...  (no paths = whole project config)
  local out rc tool
  tool="$(sd_python__types_tool)"
  if [ "$tool" = mypy ]; then
    out="$(mypy --strict --no-error-summary --no-pretty --hide-error-context "$@" 2>/dev/null)"; rc=$?
    printf '%s\n' "$out" | sd_python__conv_mypy
  else
    out="$(pyright "$@" 2>/dev/null)"; rc=$?
    printf '%s\n' "$out" | sd_python__conv_pyright "$(pwd)"
  fi
  if [ "$rc" = 0 ]; then return 0; fi
  if [ "$rc" = 1 ]; then return 2; fi
  echo "$tool failed (exit $rc)" >&2
  return 1
}

sd_python__run_importlinter() {
  local out rc
  sd_python__cfg importlinter || return 0
  if ! sd_python__have lint-imports; then echo "lint-imports not found (import-linter)" >&2; return 1; fi
  out="$(PYTHONPATH="src:.${PYTHONPATH:+:$PYTHONPATH}" lint-imports --no-cache 2>/dev/null)"; rc=$?
  [ "$rc" = 0 ] && return 0
  printf '%s\n' "$out" | sd_python__conv_importlinter | grep . && return 2
  echo "import-linter could not run (check .importlinter root_package)" >&2
  return 1
}

sd_python__run_vulture() { # full scope only; optional tool
  local files out
  files="$(sd_python__list)"
  [ -n "$files" ] || return 0
  sd_python__need vulture || return 1
  set --
  while IFS= read -r f; do set -- "$@" "$f"; done <<EOF
$files
EOF
  if sd_python__cfg vulture; then out="$(vulture "$@" 2>/dev/null)"; else out="$(vulture --min-confidence 80 "$@" 2>/dev/null)"; fi
  printf '%s\n' "$out" | sd_python__conv_vulture | grep . && return 2
  return 0
}

# Test files that import a changed module (approximate: matches the module's last name segment).
sd_python__affected_tests() { # PATH...
  local f stem pat all
  all="$(sd_python__list | grep -E '(^|/)(test_[^/]*|[^/]*_test)\.py$|(^|/)tests?/')"
  [ -n "$all" ] || return 0
  for f in "$@"; do
    stem="$(basename "$f" .py)"
    case "$f" in
      *test_*.py | *_test.py) printf '%s\n' "$f"; continue ;;
    esac
    [ "$stem" = __init__ ] && stem="$(basename "$(dirname "$f")")"
    pat="^[[:space:]]*(from|import)[[:space:]]+[A-Za-z0-9_.]*$stem([[:space:].]|$)|^[[:space:]]*from[[:space:]]+[A-Za-z0-9_.]+[[:space:]]+import[[:space:]].*\\b$stem\\b"
    printf '%s\n' "$all" | while IFS= read -r t; do
      grep -Eqs "$pat" "$t" && printf '%s\n' "$t"
    done
  done | LC_ALL=C sort -u
}

sd_python__run_tests() { # PATH...: closure scope; optional tool
  local out rc t
  sd_python__list | grep -Eq '(^|/)(test_[^/]*|[^/]*_test)\.py$|(^|/)tests?/' || return 0
  sd_python__need pytest || return 1
  if python3 -c 'import testmon' >/dev/null 2>&1; then
    out="$(pytest --testmon -q --tb=line -rfE -p no:cacheprovider 2>/dev/null)"; rc=$?
  else
    t="$(sd_python__affected_tests "$@")"
    [ -n "$t" ] || return 0
    set --
    while IFS= read -r f; do set -- "$@" "$f"; done <<EOF
$t
EOF
    out="$(pytest -q --tb=line -rfE -p no:cacheprovider "$@" 2>/dev/null)"; rc=$?
  fi
  case "$rc" in 0 | 5) return 0 ;; esac
  printf '%s\n' "$out" | awk '
    /^_+ ERROR collecting / { c = $0; sub(/^_+ ERROR collecting /, "", c); sub(/ _+$/, "", c); cur = c; next }
    /^E   / && cur != "" && !(cur in why) { w = $0; sub(/^E +/, "", w); why[cur] = w }
    /^(FAILED|ERROR) / { n++; ln[n] = $0 }
    END {
      for (k = 1; k <= n; k++) {
        l = ln[k]; split(l, f, " "); kind = tolower(f[1]); id = f[2]; name = id
        sub(/::.*/, "", id); sub(/^[^:]*::/, "", name)
        msg = l; sub(/^[A-Z]+ [^ ]+ - /, "", msg)
        if (msg == l) msg = (id in why) ? why[id] : "see pytest output"
        print id ":1 pytest " name " " kind ": " msg
      }
    }' | grep . && return 2
  echo "pytest failed (exit $rc)" >&2
  return 1
}

# --- adapter interface ------------------------------------------------------------------------------

sd_python_applies() {
  if [ $# -gt 0 ]; then
    [ -n "$(sd_python__only_py "$@")" ]
  else
    [ -n "$(sd_python__list | head -n 1)" ]
  fi
}

sd_python_fix() {
  local files
  files="$(sd_python__only_py "$@")"
  [ -n "$files" ] || return 0 # no paths (full scope) or no python files: nothing to rewrite
  sd_python__need_core || return 1
  set --
  while IFS= read -r f; do set -- "$@" "$f"; done <<EOF
$files
EOF
  if sd_python__cfg black && ! sd_python__cfg ruff && sd_python__have black; then
    black -q "$@" >&2 || return 1
  else
    ruff format --force-exclude "$@" >&2 || return 1
  fi
  if sd_python__cfg flake8 && ! sd_python__cfg ruff; then :; else
    ruff check --fix --quiet --force-exclude "$@" >&2
    [ $? -ge 2 ] && return 1
  fi
  return 0
}

# sd_python__check MODE PATH...: shared body of the three check functions.
sd_python__check() {
  local mode="$1" rc=0 irc=0 r files tfiles buf f
  shift
  sd_python__need_core || return 1
  files="$(sd_python__only_py "$@")"
  if [ "$mode" != full ] && [ -z "$files" ]; then return 0; fi
  buf="$(mktemp "${TMPDIR:-/tmp}/sd-py.XXXXXX")" || { echo "cannot create temp file" >&2; return 1; }
  set --
  while IFS= read -r f; do [ -n "$f" ] && set -- "$@" "$f"; done <<EOF
$files
EOF
  # lint
  if sd_python__cfg flake8 && ! sd_python__cfg ruff && sd_python__have flake8; then
    sd_python__run_flake8 "$@" >>"$buf"
  else
    sd_python__run_ruff "$@" >>"$buf"
  fi
  r=$?; [ "$r" = 2 ] && rc=2; [ "$r" = 1 ] && irc=1
  # types: the files themselves, plus (closure) the files that import them
  tfiles="$files"
  if [ "$mode" = closure ]; then
    tfiles="$(
      { printf '%s\n' "$files"; sd_python__list | while IFS= read -r a; do
          for c in $(printf '%s\n' "$files" | sed 's|.*/||; s|\.pyi\{0,1\}$||' | sort -u); do
            [ "$c" = __init__ ] && continue
            grep -Eqs "^[[:space:]]*(from|import)[[:space:]]+[A-Za-z0-9_.]*$c([[:space:].]|\$)" "$a" && printf '%s\n' "$a" && break
          done
        done; } | grep . | LC_ALL=C sort -u | head -n 200
    )"
  fi
  if [ "$mode" = full ]; then set --; else
    set --
    while IFS= read -r f; do set -- "$@" "$f"; done <<EOF
$tfiles
EOF
  fi
  sd_python__run_types "$@" >>"$buf"
  r=$?; [ "$r" = 2 ] && rc=2; [ "$r" = 1 ] && irc=1
  if [ "$mode" != file ]; then
    sd_python__run_importlinter >>"$buf"
    r=$?; [ "$r" = 2 ] && rc=2; [ "$r" = 1 ] && irc=1
  fi
  if [ "$mode" = closure ]; then
    set --
    while IFS= read -r f; do [ -n "$f" ] && set -- "$@" "$f"; done <<EOF
$files
EOF
    sd_python__run_tests "$@" >>"$buf"
    r=$?; [ "$r" = 2 ] && rc=2; [ "$r" = 1 ] && irc=1
  fi
  if [ "$mode" = full ]; then
    sd_python__run_vulture >>"$buf"
    r=$?; [ "$r" = 2 ] && rc=2; [ "$r" = 1 ] && irc=1
  fi
  cat "$buf"
  rm -f "$buf"
  [ "$rc" = 2 ] && return 2
  [ "$irc" = 1 ] && return 1
  return 0
}

sd_python_check_file() { sd_python__check file "$@"; }
sd_python_check_closure() {
  set --
  while IFS= read -r f; do [ -n "$f" ] && set -- "$@" "$f"; done <<EOF
${SD_CHANGED_FILES:-}
EOF
  sd_python__check closure "$@"
}
sd_python_check_full() { sd_python__check full; }

# Whole repo: section 7 fingerprints. ruff / pyright (or mypy) / import-linter / vulture, each
# normalized by sd_fingerprint_normalize. Tools that are optional and absent are skipped.
sd_python_fingerprints() {
  local ttool
  sd_python__need_core || return 1
  ttool="$(sd_python__types_tool)"
  # Pipelines lose return codes, so report a missing optional tool up front (infra, contract section 3).
  if sd_python__cfg importlinter; then sd_python__need lint-imports || return 1; fi
  if [ -n "$(sd_python__list | head -n 1)" ]; then sd_python__need vulture || return 1; fi
  {
    if sd_python__cfg flake8 && ! sd_python__cfg ruff && sd_python__have flake8; then
      sd_python__run_flake8 . | sd_fingerprint_normalize flake8
    else
      sd_python__run_ruff | sd_fingerprint_normalize ruff
    fi
    sd_python__run_types | sd_fingerprint_normalize "$ttool"
    sd_python__run_importlinter | sd_fingerprint_normalize import-linter
    sd_python__run_vulture | sd_fingerprint_normalize vulture
  } | LC_ALL=C sort -u
  return 0
}

# Opt-in (SD_MUTATION=1, --scope full). mutmut 3 selects mutants by glob on the dotted module name.
sd_python_mutation() {
  local f mod out rc=0 any=0 res
  if ! sd_python__have mutmut; then echo "mutmut not found" >&2; return 1; fi
  while IFS= read -r f; do
    case "$f" in
      *.py) ;;
      *) continue ;;
    esac
    case "$f" in */test_*.py | test_*.py | *_test.py | tests/* | */tests/* | */__init__.py) continue ;; esac
    [ -f "$f" ] || continue
    mod="${f#src/}"; mod="${mod%.py}"; mod="$(printf '%s' "$mod" | tr '/' '.')"
    any=1
    mutmut run "$mod*" >/dev/null 2>&1 || { echo "mutmut run failed for $mod" >&2; return 1; }
    res="$(mutmut results 2>/dev/null | grep -E "^[[:space:]]+${mod}[.A-Za-z0-9_]*: survived")"
    [ -n "$res" ] || continue
    printf '%s\n' "$res" | sed -e 's/^[[:space:]]*//' -e "s|^\([^:]*\): survived|$f:1 mutmut surviving mutant \1|"
    rc=2
  done <<EOF
${SD_CHANGED_FILES:-}
EOF
  [ "$any" = 0 ] && return 0
  return "$rc"
}
