#!/usr/bin/env bash
# preflight.sh [root] - check the toolchain for each detected stack.
# Silent exit 0 when everything is present; otherwise one `missing: <tool> (<hint>)` line per tool.
# A pass is cached in <root>/design/.preflight-<hash> (hash of manifests and lockfiles).
set -u

root="${1:-.}"
if [ ! -d "$root" ]; then
  echo "software-design: root not found: $root" >&2
  exit 1
fi
here=$(cd "$(dirname "$0")" && pwd)
cd "$root" 2>/dev/null || { echo "software-design: root not found: $root" >&2; exit 1; }

profile=$(bash "$here/detect.sh" . 2>/dev/null); rc=$?
case "$profile" in
  '{"stacks":['*'"monorepo":'*'}') [ "$rc" -eq 0 ] || rc=1 ;;
  *) [ "$rc" -ne 0 ] || rc=1 ;;
esac
if [ "$rc" -ne 0 ]; then echo "software-design: preflight: detect failed ($rc)" >&2; exit 1; fi
stacks=$(printf '%s' "$profile" | sed -e 's/.*"stacks":\[\([^]]*\)\].*/\1/' -e 's/"//g' -e 's/,/ /g')
case "$profile" in *'"stacks":[]'*) stacks="" ;; esac
[ -n "$stacks" ] || exit 0

hash=$(
  { printf '%s\n' "$stacks"
    find . -maxdepth 4 \( -name node_modules -o -name .git -o -name bin -o -name obj -o -name .venv -o -name dist \) -prune -o -type f \
      \( -name '*.sln' -o -name '*.slnx' -o -name '*.csproj' -o -name Directory.Build.props -o -name packages.lock.json \
         -o -name pyproject.toml -o -name 'requirements*.txt' -o -name .importlinter -o -name setup.cfg -o -name poetry.lock -o -name uv.lock \
         -o -name package.json -o -name package-lock.json -o -name pnpm-lock.yaml -o -name yarn.lock -o -name 'tsconfig*.json' \) -print 2>/dev/null \
      | LC_ALL=C sort | while IFS= read -r f; do printf '%s\n' "$f"; cat "$f" 2>/dev/null; done
  } | cksum | tr -s ' ' '-' | sed 's/-[0-9]*$//'
)
cache="design/.preflight-$hash"
[ -f "$cache" ] && exit 0

missing=""
need() { # tool hint
  command -v "$1" >/dev/null 2>&1 || missing="$missing""missing: $1 ($2)
"
}
for s in $stacks; do
  case "$s" in
    dotnet) need dotnet "install the .NET SDK: https://dot.net" ;;
    python) need python3 "install Python 3"; need ruff "pip install ruff"; need pyright "pip install pyright"
      [ -f .importlinter ] && need lint-imports "pip install import-linter" ;;
    typescript) need node "install Node.js"; need npx "install Node.js (ships npx)" ;;
  esac
done

if [ -n "$missing" ]; then
  printf '%s' "$missing"
  exit 0
fi
mkdir -p design 2>/dev/null && : > "$cache" 2>/dev/null
exit 0
