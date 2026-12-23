#!/usr/bin/env bash
# detect.sh [--write] [root] - print the software-design profile (contract section 1) as JSON.
# Bash 3.2 + POSIX tools only; no jq. --write also writes <root>/design/profile.json.
set -u
SD_DIR="$(cd "$(dirname "$0")" && pwd)"

write=0
root=""
for a in "$@"; do
  case "$a" in
    --write) write=1 ;;
    *) if [ -n "$root" ]; then echo "usage: detect.sh [--write] [root] (got more than one root)" >&2; exit 1; fi
       root="$a" ;;
  esac
done
[ -n "$root" ] || root="."

if [ ! -d "$root" ]; then
  echo "software-design: root not found: $root" >&2
  exit 1
fi
cd "$root" 2>/dev/null || { echo "software-design: root not found: $root" >&2; exit 1; }

tmp=$(mktemp -d 2>/dev/null || mktemp -d -t sdetect) || exit 0
trap 'rm -rf "$tmp"' EXIT
list="$tmp/files"

find . -maxdepth 4 \( -name node_modules -o -name .git -o -name bin -o -name obj \
  -o -name .venv -o -name dist \) -prune -o -type f -print0 2>/dev/null \
  | tr '\n\0' '\001\n' | sed 's|^\./||' | LC_ALL=C sort > "$list"

# JSON string escape: backslash, quote, \n (carried as \001 in the file list), \t, \r, other C0 controls
ctl_sed=""
for n in 2 3 4 5 6 7 8 11 12 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30 31; do
  ctl_sed="$ctl_sed -e s/$(printf "\\$(printf %03o "$n")")/\\\\u$(printf %04x "$n")/g"
done
jesc() {
  # reason: intentional word splitting of ctl_sed, a trusted list of sed -e arguments
  # shellcheck disable=SC2086
  printf '%s' "$1" | tr '\n' '\001' | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' \
    -e "s/$(printf '\001')/\\\\n/g" -e "s/$(printf '\t')/\\\\t/g" -e "s/$(printf '\r')/\\\\r/g" \
    -e "s/$(printf '\010')/\\\\b/g" -e "s/$(printf '\014')/\\\\f/g" $ctl_sed
}

has_dotnet=0; has_python=0; has_ts_pkg=0; has_ts_cfg=0
unsup=""
sig_dotnet=""; sig_python=""; sig_pkg=""; sig_cfg=""; sig_unsup=""; sig_host=""
monorepo=false
dirs=""; dn_sln=0; dn_dirs=""; dn_slns=""; dn_projs=""
host_rank=99; host_val="unknown"

add_unsup() { case " $unsup " in *" $1 "*) ;; *) unsup="$unsup $1" ;; esac; }
nl='
'
add_host() { # rank value path
  sig_host="$sig_host$3$nl"
  if [ "$1" -lt "$host_rank" ]; then host_rank=$1; host_val=$2; fi
}
add_dir() { d=$(dirname "$1"); case "$nl$dirs" in *"$nl$d$nl"*) ;; *) dirs="$dirs$d$nl" ;; esac; }

while IFS= read -r fp; do
  [ -n "$fp" ] || continue
  f=${fp//$(printf "\001")/$nl}
  b=${f##*/}
  case "$b" in
    *.sln|*.slnx|*.csproj|Directory.Build.props)
      has_dotnet=1; sig_dotnet="$sig_dotnet$fp$nl"
      case "$b" in
        *.sln|*.slnx) dn_sln=$((dn_sln+1)); dn_slns="$dn_slns$f$nl" ;;
        Directory.Build.props) ;;
        *) dn_projs="$dn_projs$f$nl" ;;
      esac ;;
    pyproject.toml|requirements*.txt|setup.cfg)
      has_python=1; sig_python="$sig_python$fp$nl"; add_dir "$fp" ;;
    package.json) has_ts_pkg=1; sig_pkg="$sig_pkg$fp$nl"; add_dir "$fp" ;;
    tsconfig*.json) has_ts_cfg=1; sig_cfg="$sig_cfg$fp$nl" ;;
    nx.json|turbo.json|pnpm-workspace.yaml)
      monorepo=true; sig_host="$sig_host$fp$nl" ;;
    pom.xml|build.gradle|build.gradle.*) add_unsup java; sig_unsup="$sig_unsup$fp$nl"; add_dir "$fp" ;;
    go.mod) add_unsup go; sig_unsup="$sig_unsup$fp$nl"; add_dir "$fp" ;;
  esac
  case "$b" in
    azure.yaml|azure.yml)
      v=$(grep -E '^[[:space:]]*host:' "$f" 2>/dev/null | head -1 | sed -e 's/^[^:]*:[[:space:]]*//' -e 's/[[:space:]#].*$//' -e "s/[\"']//g")
      case "$v" in
        appservice) add_host 1 app-service "$fp" ;;
        containerapp) add_host 1 container-apps "$fp" ;;
        function) add_host 1 functions "$fp" ;;
        aks) add_host 1 aks "$fp" ;;
      esac ;;
    host.json) add_host 2 functions "$fp" ;;
    *.bicep)
      if grep -qi "Microsoft.Web/sites" "$f" 2>/dev/null; then
        if grep -qi "functionapp" "$f" 2>/dev/null; then add_host 3 functions "$fp"; else add_host 3 app-service "$fp"; fi
      elif grep -qi "Microsoft.App/containerApps" "$f" 2>/dev/null; then add_host 3 container-apps "$fp"
      elif grep -qi "Microsoft.ContainerService/managedClusters" "$f" 2>/dev/null; then add_host 3 aks "$fp"
      fi ;;
    *.tf)
      if grep -qE 'azurerm_kubernetes_cluster' "$f" 2>/dev/null; then add_host 3 aks "$fp"
      elif grep -qE 'azurerm_(linux_|windows_)?function_app' "$f" 2>/dev/null; then add_host 3 functions "$fp"
      elif grep -qE 'azurerm_(linux_|windows_)?web_app|azurerm_app_service' "$f" 2>/dev/null; then add_host 3 app-service "$fp"
      elif grep -qE 'azurerm_container_app' "$f" 2>/dev/null; then add_host 3 container-apps "$fp"
      fi ;;
    Chart.yaml) add_host 3 aks "$fp" ;;
    serverless.yml|serverless.yaml|cdk.json) add_host 4 lambda "$fp" ;;
    template.yaml|template.yml)
      grep -q 'AWS::Serverless' "$f" 2>/dev/null && add_host 4 lambda "$fp" ;;
    Dockerfile|Dockerfile.*) add_host 6 container-apps "$fp" ;;
    *.yaml|*.yml)
      if grep -qE '^apiVersion:' "$f" 2>/dev/null && grep -qE '^kind:[[:space:]]*(Deployment|StatefulSet|DaemonSet|Ingress|CronJob)' "$f" 2>/dev/null; then
        add_host 3 aks "$fp"
      fi ;;
    *.json)
      grep -q '"containerDefinitions"' "$f" 2>/dev/null && add_host 5 ecs "$fp" ;;
  esac
done < "$list"

# TypeScript needs both package.json and a tsconfig
ts=0
[ "$has_ts_pkg" = 1 ] && [ "$has_ts_cfg" = 1 ] && ts=1
stacks=""
[ "$has_dotnet" = 1 ] && stacks="$stacks dotnet"
[ "$has_python" = 1 ] && stacks="$stacks python"
[ "$ts" = 1 ] && stacks="$stacks typescript"

# Hosting: a Dockerfile alone is a container-apps candidate; contract section 1 rank 6.
hosting=$host_val

# Mode: brownfield when source files exist for a detected stack
mode=greenfield
src=""
case "$stacks" in *dotnet*) src="$src|\.(cs|fs|vb)$" ;; esac
case "$stacks" in *python*) src="$src|\.py$" ;; esac
case "$stacks" in *typescript*) src="$src|\.(ts|tsx|js|jsx|mjs|cjs)$" ;; esac
case " $unsup " in *" go "*) src="$src|\.go$" ;; esac
case " $unsup " in *" java "*) src="$src|\.(java|kt)$" ;; esac
if [ -n "$src" ]; then
  grep -E "${src#|}" "$list" | grep -vE '(^|/)tsconfig[^/]*\.json$' >/dev/null 2>&1 && mode=brownfield
fi

# monorepo: more than one project dir, or more than one stack manifest family
nstacks=0
for _ in $stacks $unsup; do nstacks=$((nstacks+1)); done
ndirs=$(printf '%s' "$dirs" | grep -c .)
# a solution and the projects it lists are one root; a .csproj no solution lists adds its own root
norm_path() { # a/b/../c -> a/c
  np=""; oldifs=$IFS; IFS=/
  for seg in $1; do
    case "$seg" in
      "" | .) ;;
      ..) case "$np" in */*) np=${np%/*} ;; *) np="" ;; esac ;;
      *) np="$np${np:+/}$seg" ;;
    esac
  done
  IFS=$oldifs; printf '%s' "$np"
}
dn_listed="$nl"
while IFS= read -r sf; do
  [ -n "$sf" ] || continue
  sdir=$(dirname "$sf")
  case "$sf" in
    *.slnx) entries=$(sed -n 's/.*<Project[^>]*Path="\([^"]*\)".*/\1/p' "$sf" 2>/dev/null) ;;
    *) entries=$(sed -n 's/^Project([^)]*)[[:space:]]*=[[:space:]]*"[^"]*"[[:space:]]*,[[:space:]]*"\([^"]*\)".*/\1/p' "$sf" 2>/dev/null) ;;
  esac
  while IFS= read -r e; do
    e=$(printf '%s' "$e" | tr -d '\r' | tr '\\' '/')
    case "$e" in *.csproj) ;; *) continue ;; esac
    dn_listed="$dn_listed$(norm_path "$sdir/$e")$nl"
  done <<EOT
$entries
EOT
done <<EOT
$dn_slns
EOT
while IFS= read -r pf; do
  [ -n "$pf" ] || continue
  case "$dn_listed" in *"$nl$(norm_path "$pf")$nl"*) continue ;; esac
  d=$(dirname "$pf"); case "$nl$dn_dirs" in *"$nl$d$nl"*) ;; *) dn_dirs="$dn_dirs$d$nl" ;; esac
done <<EOT
$dn_projs
EOT
ndirs=$((ndirs+dn_sln+$(printf '%s' "$dn_dirs" | grep -c .)))
[ "$nstacks" -gt 1 ] && monorepo=true
[ "$ndirs" -gt 1 ] && monorepo=true

arr() { # words -> JSON array
  out=""
  for w in $1; do out="$out${out:+,}\"$(jesc "$w")\""; done
  printf '[%s]' "$out"
}
sigs=""
all="$sig_dotnet$sig_python$sig_pkg$sig_cfg$sig_unsup$sig_host"
sigjson=""
while IFS= read -r p; do
  [ -n "$p" ] || continue
  case "$nl$sigs" in *"$nl$p$nl"*) continue ;; esac
  sigs="$sigs$p$nl"
  sigjson="$sigjson${sigjson:+,}\"$(jesc "$p")\""
done <<EOT
$all
EOT

json=$(printf '{"stacks":%s,"unsupported":%s,"hosting":"%s","mode":"%s","signals":[%s],"monorepo":%s}' \
  "$(arr "$stacks")" "$(arr "$unsup")" "$hosting" "$mode" "$sigjson" "$monorepo")

printf '%s\n' "$json"
if [ "$write" = 1 ]; then
  mkdir -p design 2>/dev/null && printf '%s\n' "$json" > design/profile.json
  # design/layout.txt: written from the layout proposal only when absent, never overwritten.
  if [ ! -e design/layout.txt ] && [ -f "$SD_DIR/layout.sh" ]; then
    prop="$(bash "$SD_DIR/layout.sh" detect . 2>/dev/null)"
    if [ -n "$prop" ] && printf '%s\n' "$prop" > design/layout.txt; then
      echo "wrote: design/layout.txt" >&2
    fi
  fi
fi
exit 0
