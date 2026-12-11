"""Servidor MCP (stdio) do corpus: `escolio mcp serve`. Precisa do extra `mcp` (`uv sync --extra mcp`).

Variáveis além das ESCOLIO_* de sempre: ESCOLIO_MCP_RAIZ (raiz do repositório indexado: caminhos saem relativos a ela)
ESCOLIO_MCP_REGISTRO (arquivo JSONL do uso; padrão `<data_dir>/mcp/uso.jsonl`), ESCOLIO_MCP_INSTRUCOES (regras do
corpus somadas às instruções, ex.: qual arquivo vence quando dois discordam) e ESCOLIO_MCP_SINONIMOS (JSON de grupos
de sinônimos para a busca lexical; caminho relativo vale a partir da raiz). ESCOLIO_MCP_SECOES lista, separadas por
vírgula, subpastas da raiz que a busca também consulta à parte (ex.: `_codigo,.claude/skills`): o que as outras notas
soterram volta em `outras_pastas`.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from escolio.app.config import Settings
    from escolio.mcp import ferramentas

# Os imports pesados (chromadb, torch, o resto do Escólio) ficam dentro das funções: com a máquina ocupada, só eles
# levavam a partida além dos 30 s que o Claude Code espera pelo `initialize`. Um teste garante que continuem fora.

INSTRUCOES = (
    'Busca nos documentos indexados (specs, docs, notas). Fluxo: buscar_trechos -> ler o que importa (ler_nota para '
    'mais contexto) -> responder citando o caminho. Se vier `outras_pastas` (código, skills), confira-as antes de criar '
    'algo novo: são notas que as specs soterrariam. Se os trechos não respondem, diga que não achou: não complete com '
    'suposição. Ao terminar, chame avaliar_busca com o busca_id: certo, parcial, errado (com a nota certa, se souber) '
    'ou nao_existe. Isso vira o dataset que mede e melhora a busca.'
)


def contexto_padrao(settings: Settings | None = None) -> ferramentas.Contexto:
    from escolio.app.config import get_settings
    from escolio.mcp import ferramentas, sinonimos
    from escolio.providers.embed import get_embedder
    from escolio.retrieval.rerank import reranker_from_settings
    from escolio.storage.vector import LocalVectorStore

    settings = settings or get_settings()
    raiz = os.environ.get('ESCOLIO_MCP_RAIZ')
    registro = os.environ.get('ESCOLIO_MCP_REGISTRO') or settings.data_dir / 'mcp' / 'uso.jsonl'
    arquivo_sinonimos = os.environ.get('ESCOLIO_MCP_SINONIMOS')
    caminho_sinonimos = (Path(raiz) if raiz else Path()) / arquivo_sinonimos if arquivo_sinonimos else None
    return ferramentas.Contexto(
        settings=settings,
        registro=Path(registro),
        raiz=Path(raiz).resolve() if raiz else None,
        embedder=get_embedder(settings.embedding_model, device=settings.embedding_device),
        vector_store=LocalVectorStore(settings.vector_store_dir, collection_name=settings.vector_collection_name),
        reranker=reranker_from_settings(settings),
        sinonimos=sinonimos.carregar(caminho_sinonimos),
        secoes=tuple(p for p in (parte.strip().strip('/') for parte in os.environ.get('ESCOLIO_MCP_SECOES', '').split(',')) if p),
    )


def criar_servidor(ctx: ferramentas.Contexto | Callable[[], ferramentas.Contexto]):
    """O servidor com as três ferramentas. Com uma função no lugar do contexto, ele só é montado na primeira chamada.

    Montar o contexto carrega o modelo de embedding (20 s em CPU com a máquina ocupada). Feito antes do `initialize`,
    estourava os 30 s que o Claude Code espera pela conexão; preguiçoso, a conexão é imediata e só a primeira busca
    espera o modelo.
    """
    from mcp.server.mcpserver import MCPServer
    from mcp.types import ToolAnnotations

    # Sem as anotações, clientes com aprovação "nunca" (Codex) recusam a chamada; leitura não pede aprovação.
    leitura_apenas = ToolAnnotations(read_only_hint=True, idempotent_hint=True, open_world_hint=False)
    registra_avaliacao = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False)

    pronto: list[ferramentas.Contexto] = [] if callable(ctx) else [ctx]

    def contexto() -> ferramentas.Contexto:
        if not pronto:
            pronto.append(ctx())  # type: ignore[operator]
        return pronto[0]

    extra = os.environ.get('ESCOLIO_MCP_INSTRUCOES', '').strip()
    servidor = MCPServer('escolio', instructions=f'{INSTRUCOES} {extra}'.strip())

    @servidor.tool(annotations=leitura_apenas)
    def buscar_trechos(consulta: str, top_k: int = 6, pasta: str | None = None) -> dict:
        """Busca trechos nos documentos indexados (BM25 + vetor, fusão RRF), do mais ao menos relevante.

        Pergunte em português ou inglês, com as palavras que o documento usaria. `pasta` restringe a uma subpasta
        (ex.: "specs/085-procedural-ou-unico"). Devolve `busca_id` e os trechos (uma nota por trecho) com caminho e
        offsets; não gera resposta. Sem `pasta`, pode vir também `outras_pastas`: as melhores notas de pastas que o
        servidor busca à parte (código, skills), que as demais notas soterrariam. Olhe-as antes de criar algo novo.
        Guarde o busca_id para `avaliar_busca`.
        """
        from escolio.mcp import ferramentas

        return ferramentas.buscar_trechos(contexto(), consulta, top_k=top_k, pasta=pasta)

    @servidor.tool(annotations=leitura_apenas)
    def ler_nota(note_id: str, char_start: int = 0, char_end: int | None = None, busca_id: str | None = None) -> dict:
        """Lê o texto de uma nota (inteira ou de char_start a char_end, até 20 mil caracteres) para ampliar o contexto."""
        from escolio.mcp import ferramentas

        return ferramentas.ler_nota(contexto(), note_id, char_start=char_start, char_end=char_end, busca_id=busca_id)

    @servidor.tool(annotations=registra_avaliacao)
    def avaliar_busca(
        busca_id: str,
        resultado: str,
        note_id_certo: str | None = None,
        trecho_certo: str | None = None,
        comentario: str | None = None,
    ) -> dict:
        """Diz se a busca serviu: resultado = certo | parcial | errado | nao_existe.

        Em `errado` ou `parcial`, informe note_id_certo se achou a nota por outro caminho; `trecho_certo` é a frase
        exata que respondia. `nao_existe`: o corpus não tem a resposta.
        """
        from escolio.mcp import ferramentas

        return ferramentas.avaliar_busca(
            contexto(), busca_id, resultado, note_id_certo=note_id_certo, trecho_certo=trecho_certo, comentario=comentario
        )

    return servidor


def main() -> None:  # pragma: no cover - sobe o processo stdio
    criar_servidor(contexto_padrao).run()
