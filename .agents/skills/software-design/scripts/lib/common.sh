#!/usr/bin/env bash
# software-design shared library. Sourced by scripts/gate and stack adapters.
# Bash 3.2-compatible, POSIX tools only. Contract: references/contract.md sections 3-5, 7.
# Nothing here writes to the repository; temp files live under the caller's mktemp dir.

SD_MAX_LINES=20
SD_MAX_BYTES=2048
SD_MAX_LINE_BYTES=400

# sd_timeout SECONDS CMD [ARG...]
# Runs CMD under coreutils `timeout` (or gtimeout) when SECONDS is a positive integer and the
# tool exists; otherwise runs CMD directly (no limit). Exit 124 means the limit was hit.
sd_timeout() {
  local secs="$1"
  shift
  case "$secs" in
    '' | 0 | *[!0-9]*) "$@"; return $? ;;
  esac
  if command -v timeout >/dev/null 2>&1; then
    timeout "$secs" "$@"
  elif command -v gtimeout >/dev/null 2>&1; then
    gtimeout "$secs" "$@"
  else
    "$@"
  fi
}

# sd_is_cursor_caller [STDIN_TEXT]
# Contract section 5: env CURSOR_PROJECT_DIR set, or stdin JSON containing "cursor_version".
sd_is_cursor_caller() {
  [ -n "${CURSOR_PROJECT_DIR:-}" ] && return 0
  case "${1:-}" in
    *'"cursor_version"'*) return 0 ;;
  esac
  return 1
}

# sd_is_hook_harness HARNESS: claude|cursor|copilot fail open on infrastructure errors.
sd_is_hook_harness() {
  case "$1" in
    claude | cursor | copilot) return 0 ;;
  esac
  return 1
}

# sd_json_escape: stdin lines -> one JSON string body (no quotes), newlines as \n.
sd_json_escape() {
  awk '
    { gsub(/\\/, "\\\\"); gsub(/"/, "\\\""); gsub(/\t/, "\\t"); gsub(/\r/, "\\r")
      out = out (NR > 1 ? "\\n" : "") $0 }
    END { printf "%s", out }'
}

# sd_sort_dedupe: stdin `path:line rule message` lines -> deduped (first occurrence kept),
# each line cut to SD_MAX_LINE_BYTES, sorted by path then numeric line.
sd_sort_dedupe() {
  local tab
  tab="$(printf '\t')"
  LC_ALL=C awk -v max="$SD_MAX_LINE_BYTES" '
    $0 == "" { next }
    seen[$0]++ { next }
    {
      n++
      p = $0; ln = 0
      if (match($0, /:[0-9]+ /)) { p = substr($0, 1, RSTART - 1); ln = substr($0, RSTART + 1, RLENGTH - 2) + 0 }
      line = $0
      if (length(line) > max) line = substr(line, 1, max)
      printf "%s\t%d\t%d\t%s\n", p, ln, n, line
    }' |
    LC_ALL=C sort -t "$tab" -k1,1 -k2,2n -k3,3n |
    LC_ALL=C cut -f4-
}

# sd_trim RERUN_CMD: stdin violation lines -> trimmed output on stdout:
# at most 20 lines and 2048 bytes of violation lines, then `… N more` when truncated,
# then exactly one final `rerun: <cmd>` line.
sd_trim() {
  local rerun="$1" tmp
  tmp="$(mktemp "${TMPDIR:-/tmp}/sd-trim.XXXXXX")" || return 1
  sd_sort_dedupe >"$tmp"
  rerun="$rerun" LC_ALL=C awk -v maxl="$SD_MAX_LINES" -v maxb="$SD_MAX_BYTES" '
    { total++ }
    !stop && shown < maxl && bytes + length($0) + 1 <= maxb { print; shown++; bytes += length($0) + 1; next }
    { stop = 1 }
    END {
      if (total > shown) printf "\342\200\246 %d more\n", total - shown
      print "rerun: " ENVIRON["rerun"]
    }' "$tmp"
  rm -f "$tmp"
}

# sd_emit_violations HARNESS: stdin = trimmed text (violations + rerun line); routes per
# contract section 4. copilot prints the agentStop JSON {"decision":"block","reason":...}
# on stdout (references/hooks.md).
sd_emit_violations() {
  case "$1" in
    claude) cat >&2 ;;
    cursor) printf '{"followup_message":"%s"}\n' "$(sd_json_escape)" ;;
    copilot) printf '{"decision":"block","reason":"%s"}\n' "$(sd_json_escape)" ;;
    *) cat ;;
  esac
}

# sd_emit_notice HARNESS LINE: skip notice, stderr for claude|cursor|copilot, stdout for git|none.
sd_emit_notice() {
  if sd_is_hook_harness "$1"; then
    printf '%s\n' "$2" >&2
  else
    printf '%s\n' "$2"
  fi
}

# sd_fingerprint_normalize TOOL: stdin `path:line rule message` lines -> section 7 lines
# `tool|rule|path|normalized-message`, sorted and unique. Line numbers are dropped and message
# whitespace is collapsed to single spaces.
sd_fingerprint_normalize() {
  local tool="$1"
  LC_ALL=C awk -v tool="$tool" '
    {
      if (!match($0, /:[0-9]+ /)) next
      path = substr($0, 1, RSTART - 1)
      rest = substr($0, RSTART + RLENGTH)
      sub(/^[ \t]+/, "", rest)
      rule = rest; msg = ""
      i = index(rest, " ")
      if (i > 0) { rule = substr(rest, 1, i - 1); msg = substr(rest, i + 1) }
      gsub(/[ \t]+/, " ", msg); sub(/^ /, "", msg); sub(/ $/, "", msg)
      print tool "|" rule "|" path "|" msg
    }' | LC_ALL=C sort -u
}
