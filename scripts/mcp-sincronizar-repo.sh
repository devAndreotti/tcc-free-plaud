#!/usr/bin/env bash
# Mantém um corpus do Escólio com os documentos vivos de um repositório git, para o servidor MCP (escolio mcp serve).
#
#   scripts/mcp-sincronizar-repo.sh <url-do-repo> <pasta-base>
#   ex.: scripts/mcp-sincronizar-repo.sh https://github.com/dono/jogo.git ~/.local/share/escolio/jogo
#
# Em <pasta-base>: repo/ (clone parcial, resetado para a branch padrão a cada rodada: não edite), vista/ (só os
# arquivos escolhidos, é ela que se indexa e é a ESCOLIO_MCP_RAIZ do servidor), data/ (índice) e selecao.json (o que
# entrou, o que ficou fora e por quê). A indexação é incremental: arquivo igual é pulado, o que saiu da vista sai do
# índice.
#
# A seleção (escolio mcp selecionar) vem de variáveis, com estes padrões:
#   ESCOLIO_SEL_SEMPRE='docs/**/*.md'        sempre entra
#   ESCOLIO_SEL_UNIDADES='specs/*'           pastas julgadas uma a uma: entram se tiveram trabalho real em
#   ESCOLIO_SEL_DIAS=14                      ESCOLIO_SEL_DIAS dias, ou ESCOLIO_SEL_DIAS_ABERTAS (30) se têm tarefa aberta
#   ESCOLIO_SEL_EXCLUIR='**/tasks.md **/evidence/** **/pr_body.md **/prompt_for_ai.md **/checklists/**'
#   ESCOLIO_SEL_CATALOGO_GD='game/**/*.gd'   classes GDScript viram nota em _codigo/ (o comentário ## do topo)
#   ESCOLIO_SEL_CATALOGO_PY='scripts/**/*.py'  módulos Python viram nota em _codigo/ (a docstring e o que é público)
#   ESCOLIO_SEL_CATALOGO_EXCLUIR='game/review/** game/addons/** **/test_*.py'
#   ESCOLIO_SYNC_EXTRAS='scripts/catalogo/sinonimos.json'  baixados no clone, mas fora do índice (ex.: o arquivo de
#                                            ESCOLIO_MCP_SINONIMOS, apontado para <pasta-base>/repo/...)
# Embedding: ESCOLIO_EMBEDDING_MODEL (padrão: o multilíngue mpnet) e ESCOLIO_EMBEDDING_DEVICE (padrão: cpu).
set -euo pipefail

if [ "$#" -ne 2 ]; then
  sed -n '2,17p' "$0" >&2
  exit 2
fi

url="$1"
base="$2"
pipeline="$(cd "$(dirname "$0")/../pipeline" && pwd)"
sempre="${ESCOLIO_SEL_SEMPRE:-docs/**/*.md}"
unidades="${ESCOLIO_SEL_UNIDADES:-specs/*}"
excluir="${ESCOLIO_SEL_EXCLUIR:-**/tasks.md **/evidence/** **/pr_body.md **/prompt_for_ai.md **/checklists/**}"

# Clone com histórico (a data do trabalho real vem dele) mas sem conteúdo fora do que se lê.
mkdir -p "$base"
if [ ! -d "$base/repo/.git" ]; then
  git clone --quiet --filter=blob:none --no-checkout "$url" "$base/repo"
fi
padroes=()
args=()
set -f
for p in $sempre; do padroes+=("$p"); args+=(--sempre "$p"); done
for p in $unidades; do padroes+=("$p/**"); args+=(--unidade "$p"); done
for p in $excluir; do args+=(--excluir "$p"); done
for p in ${ESCOLIO_SYNC_EXTRAS:-}; do padroes+=("$p"); done
for p in ${ESCOLIO_SEL_CATALOGO_GD:-}; do padroes+=("$p"); args+=(--catalogo-gd "$p"); done
for p in ${ESCOLIO_SEL_CATALOGO_PY:-}; do padroes+=("$p"); args+=(--catalogo-py "$p"); done
for p in ${ESCOLIO_SEL_CATALOGO_EXCLUIR:-}; do args+=(--catalogo-excluir "$p"); done
set +f
git -C "$base/repo" sparse-checkout set --no-cone "${padroes[@]}"
git -C "$base/repo" fetch --quiet origin HEAD
git -C "$base/repo" reset --quiet --hard FETCH_HEAD

export ESCOLIO_DATA_DIR="$base/data"
export ESCOLIO_NOTES_DIR="$base/data/notes"
export ESCOLIO_RESULTS_DIR="$base/data/results"
export ESCOLIO_SQLITE_PATH="$base/data/escolio.sqlite3"
export ESCOLIO_VECTOR_STORE_DIR="$base/data/vector_store"
export ESCOLIO_EMBEDDING_MODEL="${ESCOLIO_EMBEDDING_MODEL:-sentence-transformer:sentence-transformers/paraphrase-multilingual-mpnet-base-v2}"
export ESCOLIO_EMBEDDING_DEVICE="${ESCOLIO_EMBEDDING_DEVICE:-cpu}"
mkdir -p "$base/data"

cd "$pipeline"
uv run --frozen escolio mcp selecionar "$base/repo" --vista "$base/vista" --manifesto "$base/selecao.json" \
  --dias "${ESCOLIO_SEL_DIAS:-14}" --dias-abertas "${ESCOLIO_SEL_DIAS_ABERTAS:-30}" "${args[@]}"
uv run --frozen escolio corpus index "$base/vista" --recursive >"$base/data/ultima-indexacao.json"
python3 -c 'import json,sys; d=json.load(open(sys.argv[1])); print({k: d[k] for k in ("status","total_found","indexed_count","unchanged_count","removed_count","failed_count")})' \
  "$base/data/ultima-indexacao.json"
