# Changelog

## Unreleased

- MCP: `ja_existe` returns up to 5 candidates (was 3) and can rerank them with a cross-encoder (`ESCOLIO_MCP_REAVALIAR=BAAI/bge-reranker-v2-m3`, off by default; ~2 GB and ~4 s per call on CPU). Measured on the 61 labeled real queries: first candidate correct 24 to 30 of 56, recall@3 unchanged at 40/56, recall@5 40 to 42/56. With reranking the verdict comes from the relevance (provavel >= 0.03, talvez >= 0.003, otherwise nenhum), so `nenhum` is reachable (32 provavel / 16 talvez / 13 nenhum, instead of 61 provavel), but it is not proof that nothing exists (11 of the 13 had something to reuse); without it the RRF verdict is unchanged. Cosine similarity and query focusing (stopword/verb removal plus fusion) were measured and dropped: neither beat the baseline. `medir.py` now prints recall@1/3/5, per-call latency and the relevance threshold table.
- MCP: measured `ja_existe` on 61 real agent queries labeled against the game repo (new dataset `data/datasets/ja_existe_memory_apartment` with `medir.py`): all 61 verdicts were `provavel` (34 existe, 22 parcial, 5 nao_existe), the top score does not separate the classes (AUC 0.50) and recall@3 is 40/56, so the 0.030/0.015 thresholds are kept; the finding is documented in `docs/mcp.md` and next to the constants.
- MCP: every class catalog note (`_codigo/`) now has a `Termos:` line in Portuguese and English derived deterministically from the code (`extends` kind, non-comment usage such as Tween/VoxelGI, path segments, and identifiers split from snake_case/CamelCase through a small EN-PT glossary), so Portuguese queries like "tremer uma janela da interface" or "iluminação global" reach UI and GI code; `achar_codigo` summaries skip the line.
- MCP: new tools `achar_codigo` (searches only the `_codigo/` class catalog, optional `tipo` gd/py, returns repo-relative path, extends, public functions/signals and score) and `ja_existe` (call before creating a script/asset/animation: up to 3 candidates and a heuristic `veredito` provavel/talvez/nenhum on the RRF score scale). Every search response now carries `indice` (`indexado_em`, `idade_horas`, `aviso` after 1 h) from `ultima-indexacao.json`. Searches accept `busca_anterior_util` + `busca_anterior_id` and `ler_nota` with `busca_id` logs an implicit hit; `escolio mcp relatorio` summarizes explicit/implicit hits and queries nobody read. The valid chunk-id set is cached per SQLite file mtime instead of reloaded on every search.
- Improved MCP search: `buscar_trechos` now returns one chunk per note (a 3x candidate pool is fetched and deduplicated, so a long note no longer fills the slots and `top_k=6` is as good as `top_k=10`), and `ESCOLIO_MCP_SECOES` (comma-separated subfolders) adds `outras_pastas`: the best notes of folders that specs would otherwise bury (class catalog, skills). On 19 real questions at `top_k=6`: top1 7 to 10, top5 11 to 15, MRR 0.44 to 0.60.
- MCP tools now carry `ToolAnnotations` (`buscar_trechos`, `ler_nota`: read-only, idempotent; `avaliar_busca`: non-destructive write), so clients with approval policy "never" (Codex) no longer reject them.
- Added a GDScript class catalog to `escolio mcp selecionar` (`--catalogo-gd`, `--catalogo-excluir`): one note per `class_name` in `_codigo/` with its `##` header comment, public functions and signals, rewritten only when it changes. `python -m escolio.mcp` starts the server without loading the whole CLI; heavy imports (chromadb, torch) wait for the first search, so a busy machine no longer misses the 30 s connect window. `--catalogo-py` does the same for Python modules (docstring, public functions and classes).
- Added repository synonyms to the MCP lexical search (`ESCOLIO_MCP_SINONIMOS`, groups of words that mean the same thing); the vector search keeps the question as asked. The docs now register the server through the venv executable: `uv run` waited on the uv lock while the sync timer reindexed and missed Claude Code's 30 s startup limit.
- Added `escolio mcp serve`, an MCP server (extra `mcp`) with `buscar_trechos`, `ler_nota` and `avaliar_busca`. It only retrieves; the answer and the abstention stay with the calling agent.
- Added the MCP usage log (JSONL), `escolio mcp resumo` (hit rate in real use) and `escolio mcp dataset` (real, agent-graded questions exported in the benchmark format).
- Added `escolio mcp selecionar` and `scripts/mcp-sincronizar-repo.sh`: index only a repository's docs and live specs (recent real work or open tasks, ignoring mass commits), with a manifest of what was left out and why.
- Added regression tests: the text normalizer keeps typed Portuguese words apart ("não há", "eu vou", "API antiga", roman numerals, code lines).
- Fixed corpus status reporting every vector as an embedding model mismatch (and a healthy corpus as inconsistent) when the model is configured as `sentence-transformer:<name>`.
- Renamed the project to Escólio (command `escolio`, wrapper `./es` / `es.ps1`, package `escolio`, app initials "ES").
- Kept compatibility with the old free-plaud names: `FREE_PLAUD_*` variables (env and `.env`, `ESCOLIO_*` wins), `free_plaud.sqlite3` when `escolio.sqlite3` is missing, `free_plaud_chunks` collection when `escolio_chunks` is missing, `free-plaud:*` localStorage keys migrated on read, and `FREE_PLAUD_ANSWER_API_KEY` migrated to `ESCOLIO_ANSWER_API_KEY` when saving.
- Added structured `PDF_PARSE_FAILED` handling for corrupted PDF ingestion.
- Added corpus status detection for embedding model mismatch between indexed vectors and current settings.
- Added validation to reject invalid chunk overlap settings before indexing.
- Fixed corpus reset to fail loudly on Chroma delete errors and preserve SQLite when vector reset fails.
- Sanitized provider failure limitations to avoid leaking raw remote error payloads.

## 1.0.0 - 2026-05-24

- Added machine-readable policy/state contract.
- Added deterministic repo bootstrap for LICENSE, FUNDING, Dependabot, and README scaffold.
- Added Docker image gate with Docker Image Doctor integration and static fallback.
- Added PR snapshot and CI diagnosis scripts for `babysit-pr`.
- Added CommonJS-compatible scripts with no `type=module` requirement.
- Added v1 smoke tests and release readiness checks.
