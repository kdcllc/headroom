# Hooks per harness

What `scripts/install.sh` writes and the vendor facts behind it. Templates live in
`assets/templates/hooks/`; `*.strict.*` variants are used by `--profile strict`. Every command is
guarded (`[ -f "$g" ] || exit 0`) so a fresh clone without the skill path stays silent.

| Harness | Target | lean | strict adds |
| --- | --- | --- | --- |
| Claude Code | `.claude/settings.json` | `Stop` closure gate | `PostToolUse` on `Edit\|Write\|MultiEdit`, file gate |
| Cursor | `.cursor/hooks.json` | `stop` closure gate, `loop_limit` 2 | `afterFileEdit` auto-fix only |
| Copilot | `.github/hooks/software-design.json` | `agentStop` closure gate | nothing |
| git | `lefthook.yml` | `pre-push` full gate | `pre-commit` file gate on `{staged_files}` |

## Verified vendor facts

- Claude Code (checked 2026-12-16, code.claude.com/docs/en/hooks): `PostToolUse` exit 2 does not
  block (the tool already ran); stderr is shown to Claude. `Stop` exit 2 prevents stopping and
  continues the turn with stderr as the reason. Exit 0 stderr is never shown to Claude. Hook
  stdout is capped at 10,000 characters (larger output is replaced by a file path plus a 2,000
  character preview); the gate's 2048-byte cap (contract section 4) stays well inside it. Stop
  hooks that keep blocking are overridden after 8 consecutive continues (`stop_hook_active` is
  true while continuing). Schema: `hooks.<Event>[{matcher, hooks:[{type:"command", command}]}]`.
- Cursor (corroborated by `skills/agent-kit/reference/harness-matrix.md`; not independently
  confirmed from the vendor page: cursor.com/docs/agent/hooks redirected off-host on 2026-12-16,
  to `docs.grok.com/build/agents-window/hooks`, a non-Cursor host). Project file
  `.cursor/hooks.json`, `version: 1`,
  hook fields `command`, `timeout`, `loop_limit` (stop/subagentStop only; the page lists
  default 5, `null` = no cap), `failClosed` default false. `afterFileEdit` documents input
  (`file_path`, `edits`) and no output fields, so it is observe-only: the template discards its
  output. `stop` accepts `{"followup_message": "..."}`, submitted as the next user message.
  Exit 2 denies; other non-zero exits fail open. Cursor also loads `.claude/settings.json` hooks
  (agent-kit matrix); the gate's own caller dedupe (contract section 5) skips that duplicate: it
  is skipped when either `CURSOR_PROJECT_DIR` is set or stdin contains `cursor_version`. The two
  strict templates that read hook stdin (`claude-settings.strict.json` and
  `cursor-hooks.strict.json`) capture stdin once, take `file_path` from it, and pipe the same
  bytes on to the gate, so the stdin check still works. They decode the JSON escapes `\\`, `\"`,
  `\/` and `\u0000`-`\u007F` in `file_path` with POSIX tools; any other escape makes the hook exit
  0 without calling the gate (so does `\u0000`, which a shell argument cannot hold). The stop hook
  prints `{}` when clean, because Cursor expects a JSON reply.
- Copilot (checked 2026-12-16, code.visualstudio.com/docs/copilot/customization/hooks and
  docs.github.com/en/copilot/reference/hooks-configuration): repo hook files are
  `.github/hooks/*.json` (`{"version":1,"hooks":{"agentStop":[{"type":"command","bash":...,
  "timeoutSec":...}]}}`); events `sessionStart`, `userPromptSubmitted`, `preToolUse`,
  `postToolUse`, `agentStop` (alias `Stop`), `subagentStop`, `sessionEnd` and others. Exit 0:
  stdout is parsed as JSON. Exit 2 is only a warning (a deny for `preToolUse`); other non-zero
  exits fail open except `preToolUse` command hooks, which fail closed; timeouts fail open.
  `agentStop` stdout `{"decision":"block","reason":"..."}` forces another turn (8 consecutive
  blocks end the turn). Copilot also reads repository `.claude/settings.json`.
  The gate exits 2 on violations, and Copilot parses stdout only on exit 0, so the Copilot
  template ends with `exit 0` after the gate; `sd_emit_violations copilot` prints the
  `decision`/`reason` JSON. Never `preToolUse`: it would fail closed on infrastructure errors.
- lefthook (checked 2026-12-16, lefthook.dev/configuration/): the main config may be named
  `lefthook.yml`, `lefthook.yaml`, `.lefthook.yml`, `.lefthook.yaml`, the `.toml`, `.json` and
  `.jsonc` variants of the same names, or `lefthook.{yml,yaml,toml,json,jsonc}` under `.config/`
  (`install.sh` checks exactly these names, and treats every one of them as existing and creates
  no second file). When the repo already has a TOML or JSON lefthook config, `install.sh` prints
  the snippet in that format (`.toml`, `.json`), otherwise YAML. `parallel: true` runs a hook's
  commands concurrently (default sequential); `{staged_files}` expands to staged files,
  `{push_files}` to committed-not-pushed files; `glob` limits which files reach the template;
  `stage_fixed: true` re-stages files a command changed and works only on `pre-commit`.

## Double runs

A repo with both Claude and Copilot hooks may run the gate twice per change: Copilot reads
`.claude/settings.json` and `.github/hooks/`. Accepted (Q&A row 14): it costs time only, the gate
has no cache or lock (contract section 5).

## Installer behaviour

`install.sh` checks all arguments before writing anything; a bad argument exits 1 with one stderr
line. The gate path in the configs is repo-relative (behind `${CLAUDE_PROJECT_DIR:-.}/` for
Claude). If the skill sits outside the target root, it writes nothing and exits 1 unless
`--allow-absolute` is given, which writes the absolute path and warns that it is not portable.

`install.sh` never edits an existing file, with one exception: it appends `design/.preflight-*` to
`.gitignore` when that line is absent. For any other existing file whose rendered content differs, it
prints `merge: <path>` and the snippet; the user merges it. It creates missing files, and writes
`design/profile.json` and `design/layout.txt` only when absent (otherwise it prints
`merge: design/profile.json` when the detected profile differs; an existing `design/layout.txt` is the
user's and is never reported). Re-running on an installed repo prints nothing.
