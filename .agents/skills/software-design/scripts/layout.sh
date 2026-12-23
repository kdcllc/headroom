#!/usr/bin/env bash
# software-design layout unit: references/contract.md sections 3 (layout unit), 7 (layout
# pseudo-stack), 10 (layout file, detection) and 11 (layout rules).
#
#   layout.sh detect [<root>]                                  print a design/layout.txt proposal
#   layout.sh check [--scope file|closure|full] [--stack a,b] [FILES...]
#                                                              the gate unit (exit 0 clean, 2 violations,
#                                                              1 configuration error)
#   layout.sh fingerprints                                     one `layout|rule|path|msg` line per violation
#
# Name styles (checked by pure awk regexes, ASCII only; one example each):
#   snake_case  user_account   ^[a-z][a-z0-9]*(_[a-z0-9]+)*$
#   kebab-case  user-account   ^[a-z][a-z0-9]*(-[a-z0-9]+)*$
#   camelCase   userAccount    ^[a-z][a-z0-9]*([A-Z][a-z0-9]*)*$
#   PascalCase  UserAccount    ^[A-Z][a-z0-9]*([A-Z][a-z0-9]*)*$
# Exempt (never checked): empty, ^_*[0-9]*_*$ and dunder ^__[a-z0-9_]+__$. Leading `_` is stripped
# for the match only. A dotted .NET directory (App.Domain) is checked per segment.
#
# Bash 3.2 + BSD awk + POSIX tools only; no jq, Python or Node. Awk helper programs are written to
# a temp dir at run time (the guard bans helper scripts in other languages under scripts/).
# Nothing here writes to the repository.

set -u

SD_SCRIPTS="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
USAGE="usage: layout.sh check [--scope file|closure|full] [--stack <comma-list>] [FILES...]"
TMP=""
TAB="$(printf '\t')"
DEF_EXCL='**/node_modules/ **/bin/ **/obj/ **/.venv/ **/dist/ **/migrations/ **/Migrations/ *.config.* conftest.py setup.py *.d.ts'
LAYERS="domain application infrastructure interfaces"

cleanup() { [ -n "$TMP" ] && rm -rf "$TMP"; }
trap cleanup EXIT

mk_tmp() {
  [ -n "$TMP" ] && return 0
  TMP="$(mktemp -d 2>/dev/null || mktemp -d -t sdlayout)" || { echo "layout.sh: no temp dir" >&2; exit 1; }
  write_awk
}

# write_awk: the awk programs, kept in files so Bash 3.2 never parses them inside $(...).
write_awk() {
  cat >"$TMP/lib.awk" <<'EOF'
function dirname(p) { if (match(p, /\/[^\/]*$/)) return substr(p, 1, RSTART - 1); return "" }
function basename(p) { if (match(p, /[^\/]*$/)) return substr(p, RSTART); return p }
function lastext(base) { if (match(base, /\.[^.]*$/)) return substr(base, RSTART + 1); return "" }
function firstname(base,   i) { i = index(base, "."); return (i > 0) ? substr(base, 1, i - 1) : base }
# glob2re: kind letter (B base name / P path) + anchored ERE. See contract section 10 glob rules.
function glob2re(g,   i, c, n, out, kind, dirp, lead) {
  kind = (index(g, "/") > 0) ? "P" : "B"
  lead = ""
  if (substr(g, 1, 3) == "**/") { lead = "(.*/)?"; g = substr(g, 4) }
  dirp = 0
  if (kind == "P" && substr(g, length(g)) == "/") { dirp = 1; g = substr(g, 1, length(g) - 1) }
  out = ""; n = length(g)
  for (i = 1; i <= n; i++) {
    c = substr(g, i, 1)
    if (c == "*") {
      if (substr(g, i + 1, 1) == "*") { out = out ".*"; i++ } else out = out "[^/]*"
    } else if (index(".+()[]{}|^$\\?", c) > 0) out = out "\\" c
    else out = out c
  }
  return kind "^" lead out (dirp ? "/.*" : "") "$"
}
function gmatch(re, path, base) { return (((substr(re, 1, 1) == "B") ? base : path) ~ substr(re, 2)) }
function exempt(name) { return (name == "" || name ~ /^_*[0-9]*_*$/ || name ~ /^__[a-z0-9_]+__$/) }
function stylere(style, name) {
  if (style == "snake_case") return (name ~ /^[a-z][a-z0-9]*(_[a-z0-9]+)*$/)
  if (style == "kebab-case") return (name ~ /^[a-z][a-z0-9]*(-[a-z0-9]+)*$/)
  if (style == "camelCase") return (name ~ /^[a-z][a-z0-9]*([A-Z][a-z0-9]*)*$/)
  if (style == "PascalCase") return (name ~ /^[A-Z][a-z0-9]*([A-Z][a-z0-9]*)*$/)
  return 0
}
function conforms(name, style,   n) {
  if (exempt(name)) return 1
  n = name; sub(/^_+/, "", n)
  return stylere(style, n)
}
# ctest: does path look like a test by the stack convention (contract section 10).
function ctest(s, p, base,   d) {
  if (s == "python") return (base ~ /^test_.*\.py$/ || base ~ /_test\.py$/)
  if (s == "typescript") return (base ~ /\.(test|spec)\.tsx?$/)
  if (s == "dotnet") { d = "/" substr(p, 1, length(p) - length(base)); return (d ~ /\.Tests\//) }
  return 0
}
EOF
  cat >"$TMP/parse.awk" <<'EOF'
function bad(why) { printf "E\t%d\t%s\n", FNR, why; err = 1 }
function normdir(d) { sub(/^\.\//, "", d); sub(/\/+$/, "", d); return d }
{
  sub(/\r$/, "")
  line = $0
  i = index(line, "#")
  if (i > 0) line = substr(line, 1, i - 1)
  $0 = line
  if (NF == 0) next
  d = $1
  if (d == "layer") {
    if (NF != 4) { bad("malformed layer line (expected: layer <stack> <layer> <dir>)"); next }
    if ($3 != "domain" && $3 != "application" && $3 != "infrastructure" && $3 != "interfaces") { bad("unknown layer " $3); next }
    printf "L\t%s\t%s\t%s\t%d\n", $2, $3, normdir($4), FNR
  } else if (d == "source") {
    if (NF < 3) { bad("malformed source line (expected: source <stack> <ext>...)"); next }
    ex = ""
    for (j = 3; j <= NF; j++) { e = $j; sub(/^\./, "", e); ex = ex (ex == "" ? "" : " ") e }
    printf "S\t%s\t%s\n", $2, ex
  } else if (d == "naming") {
    if (NF != 4) { bad("malformed naming line (expected: naming <stack> file|dir <style>)"); next }
    if ($3 != "file" && $3 != "dir") { bad("naming kind must be file or dir, got " $3); next }
    if ($4 != "snake_case" && $4 != "kebab-case" && $4 != "camelCase" && $4 != "PascalCase") { bad("unknown naming style " $4); next }
    printf "N\t%s\t%s\t%s\n", $2, $3, $4
  } else if (d == "tests") {
    if (NF != 3) { bad("malformed tests line (expected: tests <stack> <pattern>)"); next }
    printf "T\t%s\t%s\n", $2, $3
  } else if (d == "exclude") {
    if (NF != 2) { bad("malformed exclude line (expected: exclude <glob>)"); next }
    printf "X\t%s\n", $2
  } else bad("unknown directive " d)
}
EOF
  cat >"$TMP/check.awk" <<'EOF'
function reg(s) { if (!(s in known)) { known[s] = 1; sn[++ns] = s } }
function inlayer(s, p,   k, d) {
  for (k = 1; k <= nl[s]; k++) { d = ldir[s, k]; if (p == d || substr(p, 1, length(d) + 1) == d "/") return 1 }
  return 0
}
function commonparent(s,   i, k, n, m, a, c, cn, first, j, r) {
  first = 1; cn = 0
  for (i = 1; i <= nl[s]; i++) {
    n = split(ldir[s, i], a, "/"); m = n - 1
    if (first) { for (j = 1; j <= m; j++) c[j] = a[j]; cn = m; first = 0 }
    else { k = 0; while (k < cn && k < m && c[k + 1] == a[k + 1]) k++; cn = k }
  }
  r = ""
  for (j = 1; j <= cn; j++) r = r (j > 1 ? "/" : "") c[j]
  return r
}
function init(   i, s, k, d, e, n, defs) {
  for (i = 1; i <= ns; i++) {
    s = sn[i]
    active[s] = (sf == "" || index(sf, "," s ",") > 0)
    if (!(s in hasdecl)) {
      if (s == "python") srcext[s, "py"] = 1
      else if (s == "typescript") { srcext[s, "ts"] = 1; srcext[s, "tsx"] = 1 }
      else if (s == "dotnet") srcext[s, "cs"] = 1
    }
    root[s] = (nl[s] > 0) ? commonparent(s) : ""
    for (k = 1; k <= nl[s]; k++) {
      d = ldir[s, k]
      while (match(d, /\/[^\/]*$/)) { d = substr(d, 1, RSTART - 1); anc[s, d] = 1 }
    }
  }
  inited = 1
}
function emit(line) { print line }
FILENAME == dirf {
  t = $1; s = $2
  if (t == "L") { reg(s); k = ++nl[s]; llay[s, k] = $3; ldir[s, k] = $4 }
  else if (t == "S") { reg(s); hasdecl[s] = 1; n = split($3, e, " "); for (i = 1; i <= n; i++) srcext[s, e[i]] = 1 }
  else if (t == "N") { reg(s); nstyle[s, $3] = $4 }
  else if (t == "T") { reg(s); k = ++nt[s]; tre[s, k] = glob2re($3) }
  else if (t == "X") { k = ++nx; xre[k] = glob2re($2) }
  next
}
{
  if (!inited) init()
  p = $0
  if (p == "") next
  base = basename(p)
  for (k = 1; k <= nx; k++) if (gmatch(xre[k], p, base)) next
  ext = lastext(base)
  fname = firstname(base)
  dn = dirname(p)
  for (si = 1; si <= ns; si++) {
    s = sn[si]
    if (!active[s]) continue
    if (!((s, ext) in srcext)) continue
    ct = ctest(s, p, base)
    ttest = 0
    for (k = 1; k <= nt[s]; k++) if (gmatch(tre[s, k], p, base)) { ttest = 1; break }
    r = root[s]
    il = inlayer(s, p)
    if (r != "") inroot = (substr(p, 1, length(r) + 1) == r "/")
    else inroot = il
    if (mode == "detect") {
      if (ct) printf "T\t%s\t%s\n", s, p
      if (inroot) {
        printf "F\t%s\t%s\n", s, fname
        rel = (r == "") ? dn : ((dn == r) ? "" : substr(dn, length(r) + 2))
        if (rel != "" && !((s, rel) in seendir)) {
          seendir[s, rel] = 1
          n = split(rel, comp, "/")
          for (i = 1; i <= n; i++) { m = split(comp[i], seg, "."); for (j = 1; j <= m; j++) printf "D\t%s\t%s\t%s\n", s, rel, seg[j] }
        }
      }
      continue
    }
    if (ct && !ttest) emit(p ":1 layout/test-location " s " test file outside the declared test locations")
    istest = (ct || ttest)
    if (r != "" && inroot && !il && !istest && !((s, dn) in anc))
      emit(p ":1 layout/misplaced " s " source file outside every " s " layer")
    if (inroot) {
      st = nstyle[s, "file"]
      if (st != "" && !conforms(fname, st)) emit(p ":1 layout/naming " s " file " fname " is not " st)
      st = nstyle[s, "dir"]
      if (st != "") {
        rel = (r == "") ? dn : ((dn == r) ? "" : substr(dn, length(r) + 2))
        if (rel != "") {
          n = split(rel, comp, "/")
          for (i = 1; i <= n; i++) {
            m = split(comp[i], seg, ".")
            for (j = 1; j <= m; j++)
              if (!conforms(seg[j], st)) emit(p ":1 layout/naming " s " dir " seg[j] " is not " st)
          }
        }
      }
    }
  }
}
EOF
  cat >"$TMP/layerdirs.awk" <<'EOF'
# input: file list; -v s=<stack> -v exts=" py " ; output: layer TAB dir (outermost only)
BEGIN {
  nd = split(defexcl, dg, " ")
  for (i = 1; i <= nd; i++) dre[i] = glob2re(dg[i])
}
{
  p = $0
  base = basename(p)
  for (i = 1; i <= nd; i++) if (gmatch(dre[i], p, base)) next
  if (index(exts, " " lastext(base) " ") == 0) next
  if (ctest(s, p, base)) next
  n = split(dirname(p), a, "/")
  built = ""
  skip = 0
  for (i = 1; i <= n; i++) if (a[i] == "tests" || a[i] == "test" || a[i] == "__tests__") skip = 1
  if (skip) next
  for (i = 1; i <= n; i++) {
    built = built (i > 1 ? "/" : "") a[i]
    l = tolower(a[i])
    if (l == "domain" || l == "application" || l == "infrastructure" || l == "interfaces") cand[built] = l
  }
}
END {
  for (d in cand) {
    x = d; drop = 0
    while (match(x, /\/[^\/]*$/)) { x = substr(x, 1, RSTART - 1); if (x in cand) { drop = 1; break } }
    if (!drop) printf "%s\t%s\n", cand[d], d
  }
}
EOF
  cat >"$TMP/dotnet.awk" <<'EOF'
# input: .csproj paths; output: R TAB root-name, then L TAB layer TAB dir
function layerof(seg,   l) {
  l = tolower(seg)
  if (l == "domain") return "domain"
  if (l == "application") return "application"
  if (l == "infrastructure") return "infrastructure"
  if (l == "api" || l == "web" || l == "presentation" || l == "interfaces") return "interfaces"
  return ""
}
{
  p = $0
  name = basename(p); sub(/\.csproj$/, "", name)
  n = split(name, sg, ".")
  if (sg[n] ~ /^Tests?$/) next
  fi = 0
  for (i = 1; i <= n; i++) if (layerof(sg[i]) != "") { fi = i; break }
  if (fi == 0) next
  np++
  pdir[np] = dirname(p); pn[np] = n; pf[np] = fi
  for (i = 1; i <= n; i++) pseg[np, i] = sg[i]
}
END {
  if (np == 0) exit
  cp = pn[1]
  for (k = 2; k <= np; k++) { m = 0; while (m < cp && m < pn[k] && pseg[1, m + 1] == pseg[k, m + 1]) m++; cp = m }
  for (k = 1; k <= np; k++) if (pf[k] - 1 < cp) cp = pf[k] - 1
  r = ""
  for (i = 1; i <= cp; i++) r = r (i > 1 ? "." : "") pseg[1, i]
  printf "R\t%s\n", r
  for (k = 1; k <= np; k++) {
    for (i = cp + 1; i <= pn[k]; i++) if (layerof(pseg[k, i]) != "") { printf "L\t%s\t%s\n", layerof(pseg[k, i]), pdir[k]; break }
  }
}
EOF
  cat >"$TMP/names.awk" <<'EOF'
# input: F/D lines from check.awk detect mode; -v s=<stack>
function cls(name,   n, c, st, i) {
  if (exempt(name)) return ""
  n = name; sub(/^_+/, "", n)
  c = 0; st = ""
  for (i = 1; i <= 4; i++) if (stylere(sty[i], n)) { c++; st = sty[i] }
  return (c == 1) ? st : ""
}
function pick(kind, tot,   i) {
  for (i = 1; i <= 4; i++) if (tot >= 5 && cnt[kind, sty[i]] * 100 >= 80 * tot) { print kind, sty[i]; return }
  print kind, "none"
}
BEGIN { sty[1] = "snake_case"; sty[2] = "kebab-case"; sty[3] = "camelCase"; sty[4] = "PascalCase" }
$1 == "F" && $2 == s { c = cls($3); if (c != "") { cnt["file", c]++; fn++ } }
$1 == "D" && $2 == s { c = cls($4); if (c != "") { cnt["dir", c]++; dn++ } }
END { pick("file", fn); pick("dir", dn) }
EOF
  cat >"$TMP/tests.awk" <<'EOF'
# input: T lines; -v s=<stack> -v cands="a|b|@coloc"; prints the first candidate covering >= 80%
BEGIN { nc = split(cands, cd, "|"); for (k = 1; k <= nc; k++) if (cd[k] != "@coloc") cre[k] = glob2re(cd[k]) }
$1 == "T" && $2 == s {
  n++; p = $3; base = basename(p); any = 0
  for (k = 1; k <= nc; k++) if (cd[k] != "@coloc" && gmatch(cre[k], p, base)) { cov[k]++; any = 1 }
  if (!any) coloc++
}
END {
  for (k = 1; k <= nc; k++) {
    c = (cd[k] == "@coloc") ? coloc : cov[k]
    if (n > 0 && c * 100 >= 80 * n) { print cd[k]; exit }
  }
  print "none"
}
EOF
}

# list_files: repo-relative paths, one per line, sorted. git when available, else find.
list_files() {
  if git rev-parse --is-inside-work-tree >/dev/null 2>&1; then
    git -c core.quotepath=off ls-files --cached --others --exclude-standard 2>/dev/null | LC_ALL=C sort -u >"$TMP/raw"
    git -c core.quotepath=off ls-files --deleted 2>/dev/null | LC_ALL=C sort -u >"$TMP/deleted"
    if [ -s "$TMP/deleted" ]; then
      grep -vxF -f "$TMP/deleted" "$TMP/raw"
    else
      cat "$TMP/raw"
    fi
  else
    find . \( -name .git -o -name node_modules -o -name bin -o -name obj -o -name .venv -o -name dist \
      -o -name migrations -o -name Migrations \) -prune -o -type f -print 2>/dev/null |
      sed 's|^\./||' | LC_ALL=C sort -u
  fi
}

# ---------------------------------------------------------------------------------------------
# check
# ---------------------------------------------------------------------------------------------
cmd_check() {
  local scope=full sf="" v orig top f rc
  mk_tmp
  : >"$TMP/args"
  while [ $# -gt 0 ]; do
    case "$1" in
      --scope)
        [ $# -ge 2 ] || { echo "$USAGE" >&2; return 1; }
        case "$2" in file | closure | full) scope="$2" ;; *) echo "$USAGE" >&2; return 1 ;; esac
        shift 2 ;;
      --stack)
        [ $# -ge 2 ] || { echo "$USAGE" >&2; return 1; }
        v="$2"
        case "$v" in
          '' | *[!a-z0-9_,-]* | ,* | *, | *,,*) echo "$USAGE" >&2; return 1 ;;
        esac
        sf="$sf${sf:+,}$v"
        shift 2 ;;
      --) shift; while [ $# -gt 0 ]; do printf '%s\n' "$1" >>"$TMP/args"; shift; done ;;
      -*) echo "$USAGE" >&2; return 1 ;;
      *) printf '%s\n' "$1" >>"$TMP/args"; shift ;;
    esac
  done
  orig="$(pwd -P)"
  top="$(git rev-parse --show-toplevel 2>/dev/null)"
  if [ -n "$top" ]; then cd "$top" || return 1; else top="$orig"; fi
  [ -f design/layout.txt ] || return 0

  LC_ALL=C awk -f "$TMP/parse.awk" design/layout.txt >"$TMP/dir" || return 1
  if grep -q '^E' "$TMP/dir"; then
    awk -F "$TAB" '$1 == "E" { printf "layout.txt:%s: %s\n", $2, $3 }' "$TMP/dir" >&2
    return 1
  fi
  [ -n "$sf" ] && sf=",$sf,"
  # directives of the selected stacks; none selected -> nothing to check
  if [ -n "$sf" ]; then
    awk -F "$TAB" -v sf="$sf" '$1 == "X" || index(sf, "," $2 ",") > 0' "$TMP/dir" >"$TMP/dir.f"
    if ! grep -q '^[LSNT]' "$TMP/dir.f"; then return 0; fi
  else
    cp "$TMP/dir" "$TMP/dir.f"
    if ! grep -q '^[LSNT]' "$TMP/dir.f"; then return 0; fi
  fi

  : >"$TMP/out"
  if [ "$scope" = file ]; then
    : >"$TMP/list"
    while IFS= read -r f; do
      [ -n "$f" ] || continue
      case "$f" in
        /*) ;;
        *) f="$orig/$f" ;;
      esac
      if [ -n "$top" ]; then
        case "$f" in "$top"/*) f="${f#"$top"/}" ;; esac
      fi
      f="${f#./}"
      [ -f "$f" ] && printf '%s\n' "$f" >>"$TMP/list"
    done <"$TMP/args"
  else
    list_files >"$TMP/list"
    # layout/missing-layer: declared layer dirs that do not exist
    awk -F "$TAB" '$1 == "L" { print $5 "\t" $2 "\t" $3 "\t" $4 }' "$TMP/dir.f" |
      while IFS="$TAB" read -r n s l d; do
        [ -d "$d" ] || printf 'design/layout.txt:%s layout/missing-layer %s %s %s\n' "$n" "$s" "$l" "$d"
      done >>"$TMP/out"
  fi
  LC_ALL=C awk -v dirf="$TMP/dir.f" -v sf="$sf" -v mode=check -f "$TMP/lib.awk" -f "$TMP/check.awk" \
    "$TMP/dir.f" "$TMP/list" >>"$TMP/out"
  rc=$?
  [ "$rc" = 0 ] || return 1
  LC_ALL=C sort -u "$TMP/out" >"$TMP/out.s"
  if [ -s "$TMP/out.s" ]; then
    cat "$TMP/out.s"
    return 2
  fi
  return 0
}

cmd_fingerprints() {
  # shellcheck source=lib/common.sh
  . "$SD_SCRIPTS/lib/common.sh"
  local rc
  mk_tmp
  cmd_check --scope full >"$TMP/fp.out"
  rc=$?
  if [ "$rc" = 1 ]; then return 1; fi
  [ -s "$TMP/fp.out" ] || return 0
  sd_fingerprint_normalize layout <"$TMP/fp.out"
}

# ---------------------------------------------------------------------------------------------
# detect
# ---------------------------------------------------------------------------------------------
pascal_name() { # dotted name -> PascalCase per segment (contract section 10)
  printf '%s\n' "$1" | awk '{
    n = split($0, d, "."); out = ""
    for (i = 1; i <= n; i++) {
      m = split(d[i], p, /[-_ ]+/); s = ""
      for (j = 1; j <= m; j++) if (p[j] != "") s = s toupper(substr(p[j], 1, 1)) substr(p[j], 2)
      if (s ~ /^[0-9]/) s = "N" s
      if (s != "") out = out (out == "" ? "" : ".") s
    }
    print out }'
}

cmd_detect() {
  local root="${1:-.}" stacks s exts std_style dirs d tag base pkg first dname
  local sln lyr label fstyle dstyle tcand win ftag
  if [ ! -d "$root" ]; then echo "layout.sh: root not found: $root" >&2; return 1; fi
  cd "$root" || return 1
  mk_tmp
  stacks="$(bash "$SD_SCRIPTS/detect.sh" . 2>/dev/null | sed -n 's/.*"stacks":\[\([^]]*\)\].*/\1/p' | tr -d '" ' | tr ',' ' ')"
  list_files >"$TMP/files"
  : >"$TMP/an.dir"
  for s in $stacks; do
    case "$s" in
      python) exts="py" ;;
      typescript) exts="ts tsx" ;;
      dotnet) exts="cs" ;;
      *) continue ;;
    esac
    : >"$TMP/lay.$s"
    : >"$TMP/ld.$s"
    if [ "$s" = dotnet ]; then
      grep '\.csproj$' "$TMP/files" | LC_ALL=C awk -f "$TMP/lib.awk" -f "$TMP/dotnet.awk" >"$TMP/dn.out"
      awk -F "$TAB" '$1 == "L" { print $2 "\t" $3 }' "$TMP/dn.out" | LC_ALL=C sort -u >"$TMP/ld.$s"
    else
      LC_ALL=C awk -v s="$s" -v exts=" $exts " -v defexcl="$DEF_EXCL" -f "$TMP/lib.awk" -f "$TMP/layerdirs.awk" \
        "$TMP/files" | LC_ALL=C sort -u >"$TMP/ld.$s"
    fi
    # standard base for suggested layer dirs
    first="$(awk -F "$TAB" 'NR == 1 { print $2 }' "$TMP/ld.$s")"
    case "$s" in
      python)
        if [ -n "$first" ]; then base="$(dirname "$first")"; [ "$base" = . ] && base=""
        else
          pkg="$(grep -E '^src/[^/]+/__init__\.py$' "$TMP/files" | head -1 | sed 's|/__init__\.py$||')"
          [ -n "$pkg" ] || pkg="$(grep -E '^[^/]+/__init__\.py$' "$TMP/files" | grep -vE '^(tests?|docs|scripts|tools)/' | head -1 | sed 's|/__init__\.py$||')"
          [ -n "$pkg" ] || pkg=app
          base="$pkg"
        fi ;;
      typescript)
        if [ -n "$first" ]; then base="$(dirname "$first")"; [ "$base" = . ] && base=""; else base=src; fi ;;
      dotnet)
        sln="$(ls ./*.sln ./*.slnx 2>/dev/null | sed 's|^\./||' | LC_ALL=C sort | head -1)"
        if [ -n "$sln" ]; then dname="$(pascal_name "${sln%.*}")"
        else dname="$(pascal_name "$(basename "$(pwd -P)")")"; fi
        base=src ;;
    esac
    for lyr in $LAYERS; do
      dirs="$(awk -F "$TAB" -v l="$lyr" '$1 == l { print $2 }' "$TMP/ld.$s" | LC_ALL=C sort -u)"
      if [ -n "$dirs" ]; then
        printf '%s\n' "$dirs" | while IFS= read -r d; do
          printf '%s\t%s\t%s\n' "$lyr" "$d" detected
        done >>"$TMP/lay.$s"
      else
        if [ "$s" = dotnet ]; then
          case "$lyr" in
            domain) label=Domain ;; application) label=Application ;;
            infrastructure) label=Infrastructure ;; *) label=Api ;;
          esac
          d="$base/$dname.$label"
        else
          d="${base:+$base/}$lyr"
        fi
        printf '%s\t%s\t%s\n' "$lyr" "$d" suggested >>"$TMP/lay.$s"
      fi
    done
    awk -F "$TAB" -v s="$s" '{ print "L\t" s "\t" $1 "\t" $2 "\t0" }' "$TMP/lay.$s" >>"$TMP/an.dir"
    printf 'S\t%s\t%s\n' "$s" "$exts" >>"$TMP/an.dir"
  done
  for d in $DEF_EXCL; do printf 'X\t%s\n' "$d" >>"$TMP/an.dir"; done
  LC_ALL=C awk -v dirf="$TMP/an.dir" -v sf="" -v mode=detect -f "$TMP/lib.awk" -f "$TMP/check.awk" \
    "$TMP/an.dir" "$TMP/files" >"$TMP/an.out"

  cat <<'EOF'
# design/layout.txt: where each stack's source lives and how it is named (software-design).
# The layout unit of the gate enforces it: layout/missing-layer, layout/misplaced, layout/naming,
# layout/test-location. Every directive below was written by `layout.sh detect`:
#   # detected   found in this repository
#   # suggested  the stack standard, nothing matching exists yet
# Edit freely. Paths are repo-relative with `/`; layer is domain|application|infrastructure|interfaces.
# Reference: references/contract.md sections 10 and 11.
EOF
  for s in $stacks; do
    case "$s" in
      python) exts="py"; std_style=snake_case; tcand='tests/|test/|@coloc' ;;
      typescript) exts="ts tsx"; std_style=kebab-case; tcand='**/__tests__/|tests/|test/|@coloc' ;;
      dotnet) exts="cs"; std_style=PascalCase; tcand='tests/*.Tests/|test/*.Tests/|src/*.Tests/' ;;
      *) continue ;;
    esac
    printf '\n'
    while IFS="$TAB" read -r lyr d tag; do
      printf 'layer %s %s %s  # %s\n' "$s" "$lyr" "$d" "$tag"
    done <"$TMP/lay.$s"
    printf 'source %s %s  # suggested\n' "$s" "$exts"
    LC_ALL=C awk -v s="$s" -f "$TMP/lib.awk" -f "$TMP/names.awk" "$TMP/an.out" >"$TMP/nm.$s"
    fstyle="$(awk '$1 == "file" { print $2 }' "$TMP/nm.$s")"
    dstyle="$(awk '$1 == "dir" { print $2 }' "$TMP/nm.$s")"
    ftag=detected
    if [ "$fstyle" = none ]; then fstyle="$std_style"; ftag=suggested; fi
    printf 'naming %s file %s  # %s\n' "$s" "$fstyle" "$ftag"
    ftag=detected
    if [ "$dstyle" = none ]; then dstyle="$std_style"; ftag=suggested; fi
    printf 'naming %s dir %s  # %s\n' "$s" "$dstyle" "$ftag"
    win="$(LC_ALL=C awk -v s="$s" -v cands="$tcand" -f "$TMP/lib.awk" -f "$TMP/tests.awk" "$TMP/an.out")"
    case "$win" in
      none)
        case "$s" in
          python) printf 'tests python tests/  # suggested\n' ;;
          typescript) printf 'tests typescript *.test.ts  # suggested\ntests typescript *.test.tsx  # suggested\n' ;;
          dotnet) printf 'tests dotnet tests/*.Tests/  # suggested\n' ;;
        esac ;;
      @coloc)
        case "$s" in
          python) printf 'tests python test_*.py  # detected\ntests python *_test.py  # detected\n' ;;
          typescript)
            printf 'tests typescript *.test.ts  # detected\ntests typescript *.test.tsx  # detected\n'
            if awk -F "$TAB" -v s="$s" '$1 == "T" && $2 == s && $3 ~ /\.spec\.tsx?$/ { f = 1 } END { exit !f }' "$TMP/an.out"; then
              printf 'tests typescript *.spec.ts  # detected\ntests typescript *.spec.tsx  # detected\n'
            fi ;;
        esac ;;
      *) printf 'tests %s %s  # detected\n' "$s" "$win" ;;
    esac
  done
  printf '\n'
  for d in $DEF_EXCL; do printf 'exclude %s  # suggested\n' "$d"; done
  return 0
}

main() {
  local sub="${1:-}"
  [ $# -gt 0 ] && shift
  case "$sub" in
    detect) cmd_detect "$@" ;;
    check) cmd_check "$@" ;;
    fingerprints)
      if [ $# -gt 0 ]; then echo "usage: layout.sh fingerprints" >&2; return 1; fi
      cmd_fingerprints ;;
    *) echo "usage: layout.sh detect [<root>] | check [--scope file|closure|full] [--stack <comma-list>] [FILES...] | fingerprints" >&2
       return 1 ;;
  esac
}

main "$@"
exit $?
