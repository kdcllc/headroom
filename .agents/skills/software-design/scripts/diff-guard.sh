#!/usr/bin/env bash
# diff-guard.sh [base-ref]: flags edits that weaken the safety net, against `git diff <base>`
# (default HEAD; staged plus unstaged). Stack-neutral; run by `gate` in closure and full scope.
#   diff-guard/removed-assertion  a removed line with assert / Assert. / expect( / Should
#                                 (skipped when an identical line was added in the same file)
#   diff-guard/added-skip         an added .skip( / [Fact(Skip / @pytest.mark.skip
#   diff-guard/added-only         an added .only(
#   diff-guard/baseline-grew      a changed file under design/baseline/ whose counts rose
#                                 (a counts.txt key is compared with the base's whole counts.txt,
#                                 or its legacy `<tool>` line when the base has no stem line; a new
#                                 baseline file is exempt only when the base has no design/baseline
#                                 at all, while a new counts.txt is exempt regardless)
# Output: `path:line diff-guard/<rule> message` on stdout. Exit 0 clean, 2 findings, 1 infra
# (not a git repo or bad base ref; reason on stderr). Bash 3.2, POSIX tools only.

base="${1:-HEAD}"

if ! git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  echo "not a git repo" >&2
  exit 1
fi
if [ "$base" = HEAD ] && ! git rev-parse --verify -q HEAD >/dev/null 2>&1; then
  base=4b825dc642cb6eb9a060e54bf8d69288fbee4904 # empty tree: repo without commits
elif ! git rev-parse --verify -q "$base^{commit}" >/dev/null 2>&1 && [ "$base" != 4b825dc642cb6eb9a060e54bf8d69288fbee4904 ]; then
  echo "bad base ref: $base" >&2
  exit 1
fi

# A new baseline file under design/baseline/ is exempt only when the base has no baseline at all;
# a new design/baseline/counts.txt is exempt regardless (it records counts, it cannot grow one).
nobase=0
git cat-file -e "$base:design/baseline" 2>/dev/null || nobase=1

# The base's whole counts.txt (absent -> no base counts), so unchanged base lines are visible.
basecounts="$(mktemp "${TMPDIR:-/tmp}/sd-diffguard.XXXXXX")" || exit 1
trap 'rm -f "${basecounts:?}"' EXIT
git show "$base:design/baseline/counts.txt" >"$basecounts" 2>/dev/null || : >"$basecounts"

out="$(git -c core.quotepath=off diff --no-color --no-ext-diff -M -U0 "$base" -- 2>/dev/null |
  basecounts="$basecounts" LC_ALL=C awk -v nobase="$nobase" '
    function norm(s) { gsub(/[ \t]+/, " ", s); sub(/^ /, "", s); sub(/ $/, "", s); return s }
    function is_assert(s) {
      return (s ~ /(^|[^A-Za-z0-9_])assert/ || s ~ /Assert\./ || s ~ /expect\(/ || s ~ /Should(\(|\.|[A-Z])/)
    }
    function basecount(k,   i) { # base count for key k: stem line, else legacy <tool> line, else 0
      if (k in basec) return basec[k] + 0
      i = index(k, "-")
      if (i > 0 && (substr(k, i + 1) in basec)) return basec[substr(k, i + 1)] + 0
      return 0
    }
    BEGIN { bcf = ENVIRON["basecounts"]
            while ((getline ln < bcf) > 0) if (ln ~ /^[A-Za-z0-9_.-]+ [0-9]+$/) { split(ln, bc, " "); basec[bc[1]] = bc[2] }
            close(bcf) }
    function flush(   i, k) {
      if (file == "") return
      for (i = 1; i <= nrem; i++) {
        k = norm(remtext[i])
        if (addcnt[k] > 0) { addcnt[k]--; continue }
        print file ":" remline[i] " diff-guard/removed-assertion removed assertion: " k
      }
      if (file ~ /^design\/baseline\// && !(isnew && (nobase == 1 || file ~ /(^|\/)counts\.txt$/))) {
        if (file ~ /(^|\/)counts\.txt$/) {
          for (k in newc) if ((newc[k] + 0) > basecount(k))
            print file ":1 diff-guard/baseline-grew count for " k " rose from " basecount(k) " to " newc[k]
        } else if (nadd > nrm) {
          print file ":1 diff-guard/baseline-grew baseline grew by " (nadd - nrm) " line(s)"
        }
      }
      nrem = 0; nadd = 0; nrm = 0
      split("", remtext); split("", remline); split("", addcnt); split("", newc)
    }
    /^diff --git / { flush(); file = ""; oldfile = ""; isnew = 0; hdr = 1; next }
    hdr && /^--- / { if ($0 ~ /^--- \/dev\/null/) isnew = 1; p = substr($0, 5); sub(/\t.*$/, "", p); oldfile = (p == "/dev/null") ? "" : substr(p, 3); next }
    hdr && /^\+\+\+ / { p = substr($0, 5); sub(/\t.*$/, "", p); file = (p == "/dev/null") ? oldfile : substr(p, 3); next }
    /^@@ / {
      hdr = 0
      s = $0; sub(/^@@ -/, "", s)
      split(s, a, " "); o = a[1]; n = a[2]
      split(o, oo, ","); split(n, nn, ",")
      oldl = oo[1] + 0; newl = substr(nn[1], 2) + 0
      next
    }
    /^-/ {
      t = substr($0, 2)
      nrm++
      if (is_assert(t)) { nrem++; remtext[nrem] = t; remline[nrem] = (newl > 0 ? newl : 1) }
      oldl++
      next
    }
    /^\+/ {
      t = substr($0, 2)
      nadd++
      if (file ~ /^design\/baseline\// && t ~ /^[A-Za-z0-9_.-]+ [0-9]+$/) { split(t, c, " "); newc[c[1]] = c[2] }
      addcnt[norm(t)]++
      if (t ~ /\.skip\(/ || t ~ /\[Fact\(Skip/ || t ~ /@pytest\.mark\.skip/)
        print file ":" newl " diff-guard/added-skip added skipped test: " norm(t)
      else if (t ~ /\.only\(/)
        print file ":" newl " diff-guard/added-only added focused test: " norm(t)
      newl++
      next
    }
    END { flush() }
  ')"

if [ -n "$out" ]; then
  printf '%s\n' "$out"
  exit 2
fi
exit 0
