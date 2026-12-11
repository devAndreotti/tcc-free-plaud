"""As ferramentas do servidor MCP como funções comuns (testáveis sem o protocolo).

Só recuperação: quem pergunta é outro agente (Claude, Codex...), que lê os trechos, decide e se abstém sozinho.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path

from escolio.app.config import Settings
from escolio.corpus.ask import retrieve_corpus_hits
from escolio.mcp import registro, sinonimos
from escolio.providers.embed import Embedder
from escolio.retrieval.rerank import Reranker
from escolio.storage.sqlite import (
    get_notes_by_id,
    init_sqlite,
    list_chunk_ids,
    note_ids_under_root,
)
from escolio.storage.vector import LocalVectorStore

MAX_TOP_K = 20
MAX_LEITURA = 20_000


@dataclass
class Contexto:
    settings: Settings
    registro: Path
    raiz: Path | None = None
    embedder: Embedder | None = None
    vector_store: LocalVectorStore | None = None
    reranker: Reranker | None = None
    sinonimos: sinonimos.Grupos = ()


def _caminho(ctx: Contexto, fonte: Path) -> str:
    """Caminho relativo à raiz do repositório indexado (o que o agente abre), ou o absoluto fora dela."""
    if ctx.raiz is not None and fonte.is_relative_to(ctx.raiz):
        return fonte.relative_to(ctx.raiz).as_posix()
    return fonte.as_posix()


def buscar_trechos(ctx: Contexto, consulta: str, top_k: int = 6, pasta: str | None = None) -> dict:
    if not consulta.strip():
        raise ValueError('consulta vazia')
    top_k = max(1, min(top_k, MAX_TOP_K))
    busca_id = uuid.uuid4().hex[:12]
    connection = init_sqlite(ctx.settings.sqlite_path)
    try:
        escopo = None
        if pasta:
            base = ctx.raiz / pasta if ctx.raiz is not None else Path(pasta)
            escopo = frozenset(note_ids_under_root(connection, str(base)))
        hits = []
        if escopo is None or escopo:
            hits, _ = retrieve_corpus_hits(
                consulta,
                connection=connection,
                valid_chunk_ids=list_chunk_ids(connection),
                top_k=top_k,
                strategy='hybrid' if ctx.embedder is not None else 'lexical',
                vector_store=ctx.vector_store,
                embedder=ctx.embedder,
                note_ids=escopo,
                reranker=ctx.reranker,
                lexical_query=sinonimos.expandir(consulta, ctx.sinonimos),
            )
        notas = get_notes_by_id(connection, [hit.chunk.note_id for hit in hits])
    finally:
        connection.close()
    trechos = [
        {
            'posicao': posicao,
            'note_id': hit.chunk.note_id,
            'titulo': notas[hit.chunk.note_id].title,
            'caminho': _caminho(ctx, notas[hit.chunk.note_id].source_path),
            'char_start': hit.chunk.char_start,
            'char_end': hit.chunk.char_end,
            'score': round(hit.score, 4),
            'trecho': hit.chunk.chunk_text,
        }
        for posicao, hit in enumerate(hits, start=1)
        if hit.chunk.note_id in notas
    ]
    registro.registrar(
        ctx.registro,
        {
            'tipo': 'busca',
            'busca_id': busca_id,
            'consulta': consulta,
            'top_k': top_k,
            'pasta': pasta,
            'note_ids': [t['note_id'] for t in trechos],
            'caminhos': [t['caminho'] for t in trechos],
        },
    )
    return {'busca_id': busca_id, 'trechos': trechos}


def ler_nota(ctx: Contexto, note_id: str, char_start: int = 0, char_end: int | None = None, busca_id: str | None = None) -> dict:
    connection = init_sqlite(ctx.settings.sqlite_path)
    try:
        nota = get_notes_by_id(connection, [note_id]).get(note_id)
    finally:
        connection.close()
    if nota is None:
        raise ValueError(f'nota {note_id} não existe no corpus')
    texto = nota.normalized_text
    inicio = max(0, char_start)
    fim = min(len(texto), char_end if char_end is not None else len(texto), inicio + MAX_LEITURA)
    registro.registrar(ctx.registro, {'tipo': 'leitura', 'busca_id': busca_id, 'note_id': note_id})
    return {
        'note_id': note_id,
        'titulo': nota.title,
        'caminho': _caminho(ctx, nota.source_path),
        'tamanho': len(texto),
        'char_start': inicio,
        'char_end': fim,
        'truncado': fim < (char_end if char_end is not None else len(texto)),
        'texto': texto[inicio:fim],
    }


def avaliar_busca(
    ctx: Contexto,
    busca_id: str,
    resultado: str,
    note_id_certo: str | None = None,
    trecho_certo: str | None = None,
    comentario: str | None = None,
) -> dict:
    if resultado not in registro.RESULTADOS:
        raise ValueError(f'resultado deve ser um de: {", ".join(registro.RESULTADOS)}')
    if busca_id not in registro.buscas_por_id(registro.ler(ctx.registro)):
        raise ValueError(f'busca {busca_id} não foi registrada')
    registro.registrar(
        ctx.registro,
        {
            'tipo': 'avaliacao',
            'busca_id': busca_id,
            'resultado': resultado,
            'note_id_certo': note_id_certo,
            'trecho_certo': trecho_certo,
            'comentario': comentario,
        },
    )
    return {'ok': True, 'busca_id': busca_id, 'resultado': resultado}
