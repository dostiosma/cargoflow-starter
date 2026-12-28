#!/usr/bin/env bash
# Reproduce la matriz A-L de `$node["resumen"].runIndex` en una carpeta temporal.
# Sintético: motor n8n-core y nodo IF de la etiqueta, sin servidor n8n. No modifica este repositorio.
# Requisitos: Linux x64, git, npm, sha256sum, acceso a github.com y registry.npmjs.org, y una versión
# de Node.js verificada. En otra plataforma, isolated-vm puede necesitar python3, make y g++.
set -euo pipefail
export LC_ALL=C
AQUI="$(cd "$(dirname "$0")" && pwd)"

N8N_TAG='n8n@2.34.4'
N8N_COMMIT='a2526d8e9e0c6c081f48f092152db3e5c938fe06'
NODE_VERIFICADAS='22.24.0 24.19.0'
IFV2_SHA256='3b21ff6d232d8a30b4ac708d53b8d51a75d94706d0f4feecdc9821126731be06'

falla() { echo "ERROR: $*" >&2; exit 1; }

for c in git node npm sha256sum; do command -v "$c" >/dev/null || falla "falta el comando $c"; done

NODE_V="$(node -p 'process.versions.node')"
case " $NODE_VERIFICADAS " in
  *" $NODE_V "*) ;;
  *)
    [ "${ARNES_NODE_NO_VERIFICADO:-0}" = 1 ] ||
      falla "Node.js $NODE_V no está verificado (verificadas: $NODE_VERIFICADAS). Para probar otra: ARNES_NODE_NO_VERIFICADO=1"
    echo "AVISO: Node.js $NODE_V no está verificado; no es una reproducción de lo registrado." >&2
    ;;
esac

(cd "$AQUI" && sha256sum --check --quiet SHA256SUMS) || falla "un artefacto no coincide con SHA256SUMS"

W="$(mktemp -d)"
trap 'rm -rf "$W"' EXIT

git clone -q --depth 1 --branch "$N8N_TAG" --filter=blob:none --no-checkout https://github.com/n8n-io/n8n.git "$W/n8n"
git -C "$W/n8n" sparse-checkout set --no-cone 'packages/nodes-base/nodes/If/' 'packages/nodes-base/utils/'
git -C "$W/n8n" checkout -q
[ "$(git -C "$W/n8n" rev-parse HEAD)" = "$N8N_COMMIT" ] || falla "la etiqueta $N8N_TAG no apunta a $N8N_COMMIT"

mkdir "$W/arnes"
cp "$AQUI/package.json" "$AQUI/package-lock.json" "$AQUI/harness.js" "$W/arnes/"
cd "$W/arnes"
npm ci --ignore-scripts --no-audit --no-fund --loglevel=error
npm rebuild isolated-vm --loglevel=error
node node_modules/esbuild/install.js
NODE_PATH="$PWD/node_modules" node_modules/.bin/esbuild "$W/n8n/packages/nodes-base/nodes/If/V2/IfV2.node.ts" \
  --bundle --platform=node --format=cjs --outfile=IfV2.js \
  --external:n8n-workflow --external:'lodash/*' --log-level=warning
echo "$IFV2_SHA256  IfV2.js" | sha256sum --check --quiet || falla "el nodo IF compilado no tiene la huella esperada"

if ! N8N_LOG_LEVEL=silent node --no-node-snapshot harness.js >bruto.txt 2>errores.txt; then
  tail -n 20 errores.txt >&2
  falla "el arnés terminó con error"
fi
grep -E '^(node |===|[A-L] \||modern|legacy)' bruto.txt | sed 's/[[:space:]]*$//' >salida.txt
cat salida.txt

# La primera línea declara las versiones; el resto debe ser idéntico a la salida registrada.
diff <(tail -n +2 "$AQUI/salida.txt") <(tail -n +2 salida.txt) || falla "la matriz no coincide con salida.txt"
echo "OK: la matriz coincide con salida.txt"
