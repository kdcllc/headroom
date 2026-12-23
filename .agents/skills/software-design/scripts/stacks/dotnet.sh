#!/usr/bin/env bash
# .NET stack adapter (references/contract.md section 6). Sourced by scripts/gate, never executed.
# Layers: dotnet format (fix) -> dotnet build diagnostics (nullable, analyzers, IDE0051/IDE0052)
#         -> NetArchTest project (dotnet test --filter Category=Architecture) -> affected tests
#         -> optional Stryker.NET (sd_dotnet_mutation). Details: references/stacks/dotnet.md.
# Only `dotnet` is required; Stryker.NET is optional. Missing tool: one stderr line, return 1.
# Bash 3.2-compatible, POSIX tools only. Run from the repo root.

# shellcheck source=../lib/common.sh
. "$(dirname "${BASH_SOURCE[0]}")/../lib/common.sh"

SD_DN_TOOL_BUILD=msbuild
SD_DN_TOOL_ARCH=netarchtest

sd_dotnet__need() {
  command -v dotnet >/dev/null 2>&1 && return 0
  echo "dotnet not found" >&2
  return 1
}

sd_dotnet__tmp() { mktemp "${TMPDIR:-/tmp}/sd-dotnet.XXXXXX"; }

# All project files, repo-relative, sorted. bin/obj/node_modules/.git are skipped.
sd_dotnet__projects() {
  find . \( -name bin -o -name obj -o -name node_modules -o -name .git \) -prune -o \
    -type f -name '*.csproj' -print 2>/dev/null | sed 's|^\./||' | LC_ALL=C sort
}

# The single solution file at the repo root, or nothing.
sd_dotnet__solution() {
  local f n=0 last=""
  for f in ./*.sln ./*.slnx; do
    [ -f "$f" ] && { n=$((n + 1)); last="${f#./}"; }
  done
  [ "$n" = 1 ] && printf '%s\n' "$last"
  return 0
}

# Build/format targets for the whole repo: the solution, else every project.
sd_dotnet__all_targets() {
  local s
  s="$(sd_dotnet__solution)"
  if [ -n "$s" ]; then printf '%s\n' "$s"; else sd_dotnet__projects; fi
}

# Nearest project file above a repo-relative file path.
sd_dotnet__proj_of() {
  local d p
  d="$(dirname "$1")"
  while :; do
    p="$(ls "$d"/*.csproj 2>/dev/null | head -n 1)"
    if [ -n "$p" ]; then printf '%s\n' "${p#./}"; return 0; fi
    [ "$d" = . ] || [ "$d" = / ] && return 1
    d="$(dirname "$d")"
  done
}

sd_dotnet__is_source() { # path: C# source or build config that can change diagnostics
  case "$1" in
    */bin/* | */obj/* | bin/* | obj/*) return 1 ;;
    *.cs | *.csproj | *.props | *.targets | *.editorconfig | *.sln | *.slnx | *.razor) return 0 ;;
  esac
  return 1
}

sd_dotnet__is_config() { # changes that affect every project
  case "$1" in
    *.props | *.targets | *.editorconfig | *.sln | *.slnx) return 0 ;;
  esac
  return 1
}

# Architecture test projects (NetArchTest or ArchUnitNET), and test projects in general.
sd_dotnet__arch_projects() {
  local p
  sd_dotnet__projects | while IFS= read -r p; do
    grep -qE 'NetArchTest|ArchUnitNET' "$p" 2>/dev/null && printf '%s\n' "$p"
  done
}
sd_dotnet__test_projects() { # excludes architecture projects
  local p
  sd_dotnet__projects | while IFS= read -r p; do
    grep -q 'Microsoft.NET.Test.Sdk' "$p" 2>/dev/null || continue
    grep -qE 'NetArchTest|ArchUnitNET' "$p" 2>/dev/null && continue
    printf '%s\n' "$p"
  done
}

# Project graph edges `project reference`, repo-relative, glob references skipped.
sd_dotnet__edges() {
  local p d
  sd_dotnet__projects | while IFS= read -r p; do
    d="$(dirname "$p")"
    grep -oE 'ProjectReference[[:space:]]+Include="[^"]+"' "$p" 2>/dev/null |
      sed -e 's/^[^"]*"//' -e 's/"$//' -e 's|\\|/|g' |
      awk -v p="$p" -v d="$d" '
        /\*/ { next }
        {
          n = split(d "/" $0, a, "/"); m = 0
          for (i = 1; i <= n; i++) {
            if (a[i] == "" || a[i] == ".") continue
            if (a[i] == ".." && m > 0 && s[m] != "..") { m--; continue }
            s[++m] = a[i]
          }
          out = s[1]; for (i = 2; i <= m; i++) out = out "/" s[i]
          print p " " out
        }'
  done
}

# sd_dotnet__affected: stdin = changed projects; stdout = those plus everything that depends on them.
sd_dotnet__affected() {
  local set edges changed p r
  set="$(sd_dotnet__tmp)" || return 1
  edges="$(sd_dotnet__tmp)" || { rm -f "$set"; return 1; }
  cat >"$set"
  sd_dotnet__edges >"$edges"
  changed=1
  while [ "$changed" = 1 ]; do
    changed=0
    while read -r p r; do
      [ -n "$p" ] || continue
      if grep -qxF "$r" "$set" && ! grep -qxF "$p" "$set"; then
        printf '%s\n' "$p" >>"$set"
        changed=1
      fi
    done <"$edges"
  done
  LC_ALL=C sort -u "$set"
  rm -f "$set" "$edges"
}

# sd_dotnet__diag_lines: stdin = dotnet build/test output; stdout = `path:line CODE message`
# `severity<TAB>path:line CODE message` for warnings and errors inside the repo. Restore (NU) and MSBuild (MSB) warnings are dropped.
sd_dotnet__diag_lines() {
  LC_ALL=C awk -v root="$PWD/" '
    {
      line = $0
      if (!match(line, / (warning|error) [A-Za-z]+[0-9]+: /)) next
      head = substr(line, 1, RSTART - 1)
      rest = substr(line, RSTART + 1)
      sev = rest; sub(/ .*/, "", sev)
      code = rest; sub(/^[a-z]+ /, "", code); sub(/:.*/, "", code)
      msg = rest; sub(/^[a-z]+ [A-Za-z0-9]+: /, "", msg); sub(/ \[[^]]*\]$/, "", msg)
      if (code ~ /^(NU|MSB)[0-9]/) next
      sub(/:$/, "", head); ln = 1; path = head
      if (match(head, /\([0-9]+(,[0-9]+)*\)$/)) {
        pos = substr(head, RSTART + 1, RLENGTH - 2)
        path = substr(head, 1, RSTART - 1)
        sub(/,.*/, "", pos); ln = pos + 0
      }
      if (index(path, root) != 1) next
      path = substr(path, length(root) + 1)
      if (path ~ /(^|\/)(obj|bin)\//) next
      gsub(/[ \t]+/, " ", msg)
      print sev "\t" path ":" ln " " code " " msg
    }'
}

# sd_dotnet__diag_plain: like diag_lines without the severity column.
sd_dotnet__diag_plain() { sd_dotnet__diag_lines | cut -f2-; }

# sd_dotnet__infra_reason: stdin = dotnet output; prints a one-line reason when restore/MSBuild failed.
sd_dotnet__infra_reason() {
  local hit
  hit="$(grep -E ' error (MSB|NU)[0-9]+:' | head -n 1)"
  [ -n "$hit" ] || return 1
  printf '%s\n' "$hit" | sed -e 's/^.* error \(MSB[0-9]*\|NU[0-9]*\): *//' -e 's/ *\[[^]]*\]$//' | cut -c1-160
}

# sd_dotnet__build TARGET: prints raw build output on stdout, returns dotnet's exit status.
# --no-incremental so analyzer warnings are re-emitted on every run (they are skipped when
# CoreCompile is up to date, which would make results depend on build history).
sd_dotnet__build() {
  dotnet build "$1" --no-incremental -nologo -v q 2>&1
}

# sd_dotnet__src_of TYPE: `path:line` of the declaration of a type name (namespace and nesting
# stripped), or nothing.
sd_dotnet__src_of() {
  local name hit
  name="${1##*.}"; name="${name##*+}"; name="${name%%\`*}"
  [ -n "$name" ] || return 0
  hit="$(grep -rnE --include='*.cs' --exclude-dir=bin --exclude-dir=obj --exclude-dir=.git \
    "(class|record|struct|interface|enum)[[:space:]]+$name([^A-Za-z0-9_]|\$)" . 2>/dev/null | head -n 1)"
  [ -n "$hit" ] || return 0
  printf '%s\n' "$hit" | sed -e 's|^\./||' -e 's|^\([^:]*:[0-9]*\):.*|\1|'
}

# sd_dotnet__test_lines PROJECT: stdin = dotnet test output; stdout = `path:line rule message`.
# Architecture failures carry a message line `ARCH|rule|TypeA;TypeB` (see the template test).
sd_dotnet__test_lines() {
  local proj="$1" name at msg rule types t a
  LC_ALL=C awk -v root="$PWD/" -v proj="$proj" '
    function flush() { if (name != "") print name "\t" (src == "" ? proj ":1" : src) "\t" msg; name = ""; msg = ""; src = ""; st = 0 }
    /^[ \t]+Failed [^ ]/ { flush(); name = $2; st = 1; next }
    st == 1 && /Error Message:/ { st = 2; next }
    st == 2 && NF { msg = $0; sub(/^[ \t]+/, "", msg); st = 3; next }
    st == 3 && /Stack Trace:/ { st = 4; next }
    st == 4 && src == "" && match($0, / in .*:line [0-9]+/) {
      s = substr($0, RSTART + 4, RLENGTH - 4); sub(/:line [0-9]+$/, "", s)
      l = substr($0, RSTART, RLENGTH); sub(/.*:line /, "", l)
      if (index(s, root) == 1) src = substr(s, length(root) + 1) ":" l
    }
    /^(Failed|Passed)!/ { flush() }
    END { flush() }' |
    while IFS="$(printf '\t')" read -r name at msg; do
      case "$msg" in
        ARCH\|*)
          rule="${msg#ARCH|}"; types="${rule#*|}"; rule="${rule%%|*}"
          printf '%s\n' "$types" | tr ';' '\n' | while IFS= read -r t; do
            [ -n "$t" ] || continue
            a="$(sd_dotnet__src_of "$t")"
            [ -n "$a" ] || a="$proj:1"
            printf '%s arch.%s %s depends on a layer it must not (architecture rule %s)\n' "$a" "$rule" "$t" "$rule"
          done ;;
        *) printf '%s test.failed %s: %s\n' "$at" "$name" "$msg" ;;
      esac
    done
}

# sd_dotnet__run_test PROJECT FILTER: runs dotnet test; prints violations. 0 / 2 / 1.
sd_dotnet__run_test() {
  local proj="$1" filter="$2" out lines rc reason
  out="$(sd_dotnet__tmp)" || return 1
  dotnet test "$proj" --filter "$filter" -nologo >"$out" 2>&1
  rc=$?
  if reason="$(sd_dotnet__infra_reason <"$out")"; then
    echo "dotnet test $proj: $reason" >&2; rm -f "$out"; return 1
  fi
  lines="$(sd_dotnet__test_lines "$proj" <"$out"; sd_dotnet__diag_plain <"$out" | grep -E ' CS[0-9]+ ')"
  rm -f "$out"
  if [ -n "$lines" ]; then printf '%s\n' "$lines"; return 2; fi
  if [ "$rc" != 0 ]; then echo "dotnet test $proj failed (exit $rc)" >&2; return 1; fi
  return 0
}

# ---------------------------------------------------------------------------------------------
# Contract section 6 interface
# ---------------------------------------------------------------------------------------------

sd_dotnet_applies() {
  local f
  if [ $# -eq 0 ]; then [ -n "$(sd_dotnet__projects | head -n 1)" ]; return $?; fi
  for f in "$@"; do sd_dotnet__is_source "$f" && return 0; done
  return 1
}

sd_dotnet_fix() {
  local f p t proj rc worst=0 files
  sd_dotnet__need || return 1
  if [ $# -eq 0 ]; then
    sd_dotnet__all_targets | while IFS= read -r t; do
      dotnet format "$t" >&2 2>&1 || true
    done
    return 0
  fi
  # Files: format each owning project once with --include <its files>.
  for f in "$@"; do
    case "$f" in *.cs) [ -f "$f" ] && sd_dotnet__proj_of "$f"; esac
  done | LC_ALL=C sort -u | while IFS= read -r proj; do
    files=""
    for f in "$@"; do
      case "$f" in *.cs) ;; *) continue ;; esac
      [ -f "$f" ] || continue
      p="$(sd_dotnet__proj_of "$f")"
      [ "$p" = "$proj" ] && files="$files $f"
    done
    [ -n "$files" ] || continue
    # reason: intentional word splitting of a trusted space-separated list
    # shellcheck disable=SC2086
    dotnet format "$proj" --include $files >&2 2>&1
    rc=$?
    # 126/127: tool cannot run. Anything else (for example a compile error in the project) is
    # left to the check step to report as a violation.
    if [ "$rc" = 126 ] || [ "$rc" = 127 ]; then exit 1; fi
    :
  done
}

# sd_dotnet__check_targets MODE TARGET...: builds and reports diagnostics.
#   MODE all: every diagnostic. MODE files: only diagnostics in files listed in $SD_DN_KEEP (a
#   file of repo-relative paths) plus every error. Returns 0 / 2 / 1.
sd_dotnet__check_targets() {
  local mode="$1" t out lines all reason
  shift
  all="$(sd_dotnet__tmp)" || return 1
  : >"$all"
  for t in "$@"; do
    out="$(sd_dotnet__build "$t")"
    if reason="$(printf '%s\n' "$out" | sd_dotnet__infra_reason)"; then
      echo "dotnet build $t: $reason" >&2
      rm -f "$all"
      return 1
    fi
    printf '%s\n' "$out" | sd_dotnet__diag_lines >>"$all"
  done
  if [ "$mode" = files ]; then
    # Warnings only in the listed files; errors anywhere stay (a change can break dependents).
    lines="$(LC_ALL=C awk -F '\t' -v keep="$SD_DN_KEEP" '
      BEGIN { while ((getline l < keep) > 0) k[l] = 1 }
      { p = $2; sub(/:[0-9]+ .*/, "", p); if ($1 == "error" || p in k) print $2 }' "$all")"
  else
    lines="$(cut -f2- "$all")"
  fi
  rm -f "$all"
  if [ -n "$lines" ]; then printf '%s\n' "$lines" | LC_ALL=C sort -u; return 2; fi
  return 0
}

sd_dotnet_check_file() {
  local f p keep rc projs
  sd_dotnet__need || return 1
  keep="$(sd_dotnet__tmp)" || return 1
  projs=""
  for f in "$@"; do
    case "$f" in *.cs) ;; *) continue ;; esac
    [ -f "$f" ] || continue
    printf '%s\n' "$f" >>"$keep"
    p="$(sd_dotnet__proj_of "$f")" && projs="$projs$p"$'\n'
  done
  projs="$(printf '%s' "$projs" | LC_ALL=C sort -u | sed '/^$/d')"
  if [ -z "$projs" ]; then rm -f "$keep"; return 0; fi
  # reason: intentional word splitting of a trusted space-separated list
  # shellcheck disable=SC2046
  SD_DN_KEEP="$keep" sd_dotnet__check_targets files $(printf '%s\n' "$projs")
  rc=$?
  rm -f "$keep"
  return $rc
}

# Runs the architecture tests and, for `closure`/`full`, the affected test projects.
# $1 = tests-mode: all | list (affected projects on stdin of the caller via $2 file).
sd_dotnet__tests() {
  local mode="$1" affected="$2" p rc worst=0 out
  out="$(sd_dotnet__tmp)" || return 1
  for p in $(sd_dotnet__arch_projects); do
    sd_dotnet__run_test "$p" "Category=Architecture" >>"$out"
    rc=$?
    [ "$rc" = 1 ] && { rm -f "$out"; return 1; }
    [ "$rc" = 2 ] && worst=2
  done
  for p in $(sd_dotnet__test_projects); do
    if [ "$mode" = list ] && ! grep -qxF "$p" "$affected"; then continue; fi
    sd_dotnet__run_test "$p" "Category!=Architecture" >>"$out"
    rc=$?
    [ "$rc" = 1 ] && { rm -f "$out"; return 1; }
    [ "$rc" = 2 ] && worst=2
  done
  cat "$out"
  rm -f "$out"
  return $worst
}

sd_dotnet_check_closure() {
  local f p changed aff keep rc worst=0 relevant=0 config=0 out
  sd_dotnet__need || return 1
  changed="$(sd_dotnet__tmp)" || return 1
  aff="$(sd_dotnet__tmp)" || { rm -f "$changed"; return 1; }
  keep="$(sd_dotnet__tmp)" || { rm -f "$changed" "$aff"; return 1; }
  out="$(sd_dotnet__tmp)" || { rm -f "$changed" "$aff" "$keep"; return 1; }
  : >"$changed"; : >"$keep"
  while IFS= read -r f; do
    [ -n "$f" ] || continue
    sd_dotnet__is_source "$f" || continue
    [ -e "$f" ] || continue
    relevant=1
    sd_dotnet__is_config "$f" && config=1
    case "$f" in *.cs | *.razor) printf '%s\n' "$f" >>"$keep" ;; esac
    case "$f" in
      *.csproj) printf '%s\n' "$f" >>"$changed" ;;
      *.cs | *.razor) p="$(sd_dotnet__proj_of "$f")" && printf '%s\n' "$p" >>"$changed" ;;
    esac
  done <<EOF
${SD_CHANGED_FILES:-}
EOF
  if [ "$relevant" = 0 ]; then rm -f "$changed" "$aff" "$keep" "$out"; return 0; fi
  if [ "$config" = 1 ]; then sd_dotnet__projects >"$changed"; fi
  sd_dotnet__affected <"$changed" >"$aff"
  if [ -s "$aff" ]; then
    # reason: intentional word splitting of a trusted space-separated list
    # shellcheck disable=SC2046
    SD_DN_KEEP="$keep" sd_dotnet__check_targets files $(cat "$aff") >>"$out"
    rc=$?
    [ "$rc" = 1 ] && { rm -f "$changed" "$aff" "$keep" "$out"; return 1; }
    [ "$rc" = 2 ] && worst=2
  fi
  sd_dotnet__tests list "$aff" >>"$out"
  rc=$?
  [ "$rc" = 1 ] && { rm -f "$changed" "$aff" "$keep" "$out"; return 1; }
  [ "$rc" = 2 ] && worst=2
  cat "$out"
  rm -f "$changed" "$aff" "$keep" "$out"
  return $worst
}

sd_dotnet_check_full() {
  local out rc worst=0 t
  sd_dotnet__need || return 1
  out="$(sd_dotnet__tmp)" || return 1
  # reason: intentional word splitting of a trusted space-separated list
  # shellcheck disable=SC2046
  sd_dotnet__check_targets all $(sd_dotnet__all_targets) >"$out"
  rc=$?
  [ "$rc" = 1 ] && { rm -f "$out"; return 1; }
  [ "$rc" = 2 ] && worst=2
  sd_dotnet__tests all /dev/null >>"$out"
  rc=$?
  [ "$rc" = 1 ] && { rm -f "$out"; return 1; }
  [ "$rc" = 2 ] && worst=2
  cat "$out"
  rm -f "$out"
  return $worst
}

# Whole repo: build diagnostics (tool msbuild) and architecture rule failures (tool netarchtest).
sd_dotnet_fingerprints() {
  local out t p test_out
  sd_dotnet__need || return 1
  out="$(sd_dotnet__tmp)" || return 1
  for t in $(sd_dotnet__all_targets); do
    sd_dotnet__build "$t" | sd_dotnet__diag_plain >>"$out"
  done
  sd_fingerprint_normalize "$SD_DN_TOOL_BUILD" <"$out"
  : >"$out"
  for p in $(sd_dotnet__arch_projects); do
    test_out="$(sd_dotnet__tmp)" || continue
    dotnet test "$p" --filter "Category=Architecture" -nologo >"$test_out" 2>&1
    sd_dotnet__test_lines "$p" <"$test_out" | grep ' arch\.' >>"$out"
    rm -f "$test_out"
  done
  sd_fingerprint_normalize "$SD_DN_TOOL_ARCH" <"$out"
  rm -f "$out"
  return 0
}

# Optional (SD_MUTATION=1, --scope full only): Stryker.NET restricted to code changed since HEAD.
# Reports one line per test project when the score is below SD_MUTATION_MIN (default 60).
sd_dotnet_mutation() {
  local runner="" out outdir tp tps sha min="${SD_MUTATION_MIN:-60}" first line rc
  sd_dotnet__need || return 1
  if command -v dotnet-stryker >/dev/null 2>&1; then runner="dotnet-stryker"
  elif dotnet tool list 2>/dev/null | grep -qi 'dotnet-stryker' ||
    dotnet tool list -g 2>/dev/null | grep -qi 'dotnet-stryker'; then runner="dotnet stryker"
  fi
  if [ -z "$runner" ]; then echo "dotnet-stryker not found" >&2; return 1; fi
  sha="$(git rev-parse --verify -q HEAD 2>/dev/null)" || { echo "dotnet-stryker needs a git HEAD" >&2; return 1; }
  # Changed C# files only; nothing changed means nothing to mutate.
  first="$(printf '%s\n' "${SD_CHANGED_FILES:-}" | grep -E '\.cs$' | grep -vE '(^|/)(obj|bin)/' | head -n 1)"
  [ -n "$first" ] || return 0
  out="$(sd_dotnet__tmp)" || return 1
  outdir="$(mktemp -d "${TMPDIR:-/tmp}/sd-stryker.XXXXXX")" || { rm -f "$out"; return 1; }
  : >"$out.v"
  tps="$(sd_dotnet__test_projects)"
  [ -n "$tps" ] || tps="./none.csproj" # no test project: let Stryker discover from the repo root
  for tp in $tps; do
    # reason: intentional word splitting of a trusted space-separated list
    # shellcheck disable=SC2086
    (cd "$(dirname "$tp")" && $runner --since:"$sha" --break-at 0 --reporter cleartext \
      --skip-version-check -O "$outdir") >"$out" 2>&1
    rc=$?
    if [ "$rc" = 126 ] || [ "$rc" = 127 ]; then
      rm -rf "$out" "$out.v" "$outdir"; echo "dotnet-stryker failed to run" >&2; return 1
    fi
    line="$(grep 'final mutation score is' "$out" | tail -n 1)"
    if [ -z "$line" ]; then
      # No score is never clean: Stryker failed, or ran without reporting one (infrastructure).
      if [ "$rc" != 0 ]; then
        echo "dotnet-stryker failed: $(awk 'NF { l = $0 } END { print substr(l, 1, 120) }' "$out")" >&2
        rm -rf "$out" "$out.v" "$outdir"; return 1
      fi
      echo "dotnet-stryker produced no score" >&2
      rm -rf "$out" "$out.v" "$outdir"; return 1
    fi
    printf '%s\n' "$line" | awk -v f="$first" -v min="$min" -v tp="$tp" '
      { s = $0; sub(/.*score is /, "", s); sub(/ *%.*/, "", s)
        if (s + 0 < min + 0) printf "%s:1 mutation.score %s mutation score %s%% is below %s%%\n", f, tp, s, min }' >>"$out.v"
  done
  rm -rf "$outdir" "$out"
  if [ -s "$out.v" ]; then cat "$out.v"; rm -f "$out.v"; return 2; fi
  rm -f "$out.v"
  return 0
}
