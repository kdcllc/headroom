#!/usr/bin/env bash
# Documented no-op stack adapter: shows the section 6 interface of references/contract.md.
# Sourced by scripts/gate (never executed). Used by tests; behaviour is driven by env:
#   SD_EXAMPLE_LINES  file of `path:line rule message` lines the check functions emit
#                     (unset or empty = clean).
#   SD_EXAMPLE_RC     exit status of the check functions: 0 clean, 2 violations, 1 infra.
#                     Default 0, or 2 when SD_EXAMPLE_LINES names a non-empty file.
#   SD_EXAMPLE_MARKER file that gets one appended line per check invocation (that is, per
#                     adapter run). Unset = no marker. Lets tests count adapter invocations.
# A real adapter replaces the bodies, keeps the names and return codes, prints nothing else on
# stdout, and sends diagnostics (the reason for an infra failure) to stderr.

sd__example_applies() {
  # PATH... (optional): 0 when this stack has files in scope, 1 when not.
  return 0
}

sd__example_fix() {
  # PATH...: run formatters / --fix linters. 0 even if issues remain; 1 only if the tool is
  # missing or crashes. Prints nothing on stdout.
  return 0
}

sd__example_run() {
  local rc="${SD_EXAMPLE_RC:-}"
  if [ -n "${SD_EXAMPLE_MARKER:-}" ]; then
    printf 'invoked %s\n' "$1" >>"$SD_EXAMPLE_MARKER"
  fi
  if [ -z "$rc" ]; then
    if [ -n "${SD_EXAMPLE_LINES:-}" ] && [ -s "$SD_EXAMPLE_LINES" ]; then rc=2; else rc=0; fi
  fi
  if [ "$rc" = 1 ]; then
    echo "example-tool not found" >&2
    return 1
  fi
  if [ -n "${SD_EXAMPLE_LINES:-}" ] && [ -f "$SD_EXAMPLE_LINES" ]; then
    cat "$SD_EXAMPLE_LINES"
  fi
  return "$rc"
}

sd__example_check_file() { sd__example_run file; }       # PATH...
sd__example_check_closure() { sd__example_run closure; } # uses SD_CHANGED_FILES
sd__example_check_full() { sd__example_run full; }       # whole repo

sd__example_fingerprints() {
  # Whole repo: one section 7 fingerprint line per violation (tool|rule|path|message).
  if [ -n "${SD_EXAMPLE_LINES:-}" ] && [ -f "$SD_EXAMPLE_LINES" ]; then
    # shellcheck source=../lib/common.sh
    . "$(dirname "${BASH_SOURCE[0]}")/../lib/common.sh"
    sd_fingerprint_normalize example <"$SD_EXAMPLE_LINES"
  fi
  return 0
}

sd__example_mutation() {
  # Optional; only called under --scope full with SD_MUTATION=1.
  return 0
}
