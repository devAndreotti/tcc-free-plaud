# Changelog

## Unreleased

- Added a GDScript class catalog to `escolio mcp selecionar` (`--catalogo-gd`, `--catalogo-excluir`): one note per `class_name` in `_codigo/` with its `##` header comment, public functions and signals, rewritten only when it changes. `python -m escolio.mcp` starts the server without loading the whole CLI; heavy imports (chromadb, torch) wait for the first search, so a busy machine no longer misses the 30 s connect window. `--catalogo-py` does the same for Python modules (docstring, public functions and classes).
- Added repository synonyms to the MCP lexical search (`ESCOLIO_MCP_SINONIMOS`, groups of words that mean the same thing); the vector search keeps the question as asked. The docs now register the server through the venv executable: `uv run` waited on the uv lock while the sync timer reindexed and missed Claude Code's 30 s startup limit.
- Added `escolio mcp serve`, an MCP server (extra `mcp`) with `buscar_trechos`, `ler_nota` and `avaliar_busca`. It only retrieves; the answer and the abstention stay with the calling agent.
- Added the MCP usage log (JSONL), `escolio mcp resumo` (hit rate in real use) and `escolio mcp dataset` (real, agent-graded questions exported in the benchmark format).
- Added `escolio mcp selecionar` and `scripts/mcp-sincronizar-repo.sh`: index only a repository's docs and live specs (recent real work or open tasks, ignoring mass commits), with a manifest of what was left out and why.
- Fixed the OCR repair in the text normalizer gluing typed Portuguese words ("não há" → "nãohá", "eu vou" → "euvou", "API antiga" → "apiantiga"): complete short words, acronyms, names, roman numerals and code lines are no longer merged; broken OCR headings are still repaired.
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
