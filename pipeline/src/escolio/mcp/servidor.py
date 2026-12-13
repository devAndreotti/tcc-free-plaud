"""Servidor MCP (stdio) do corpus: `escolio mcp serve`. Precisa do extra `mcp` (`uv sync --extra mcp`).

Variáveis além das ESCOLIO_* de sempre: ESCOLIO_MCP_RAIZ (raiz do repositório indexado: caminhos saem relativos a ela)
ESCOLIO_MCP_REGISTRO (arquivo JSONL do uso; padrão `<data_dir>/mcp/uso.jsonl`), ESCOLIO_MCP_INSTRUCOES (regras do
corpus somadas às instruções, ex.: qual arquivo vence quando dois discordam) e ESCOLIO_MCP_SINONIMOS (JSON de grupos
de sinônimos para a busca lexical; caminho relativo vale a partir da raiz). ESCOLIO_MCP_SECOES lista, separadas por
vírgula, subpastas da raiz que a busca também consulta à parte (ex.: `_codigo,.claude/skills`): o que as outras notas
soterram volta em `outras_pastas`. ESCOLIO_MCP_REAVALIAR (nome de um cross-encoder, ex.: `BAAI/bge-reranker-v2-m3`) liga a
reavaliação do `ja_existe`: reordena os candidatos e dá o veredito pela relevância (carrega ~2 GB; desligado por padrão).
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
    'Busca nos documentos indexados (specs, docs, notas) e no catálogo do código. Antes de criar script, asset ou '
    'animação, chame ja_existe. Para código, achar_codigo; para docs, buscar_trechos -> ler_nota -> responder citando '
    'o caminho. Cada resposta traz `indice` (quando o índice foi atualizado): se vier `aviso`, o repositório pode ter '
    'mudado. Se nada responde, diga que não achou: não complete com suposição. Feedback sem chamada extra: na próxima '
    'busca, passe busca_anterior_id + busca_anterior_util (a anterior serviu?); ler_nota com busca_id também conta. '
    'avaliar_busca (certo, parcial, errado, nao_existe) é opcional e vira o dataset que mede a busca.'
)


def _reavaliador(settings: Settings):
    """O cross-encoder do `ja_existe` (ESCOLIO_MCP_REAVALIAR = nome do modelo, ex.: `BAAI/bge-reranker-v2-m3`); vazio desliga."""
    from escolio.retrieval.rerank import reranker_from_settings

    modelo = os.environ.get('ESCOLIO_MCP_REAVALIAR', '').strip()
    return reranker_from_settings(settings.model_copy(update={'rerank_model': modelo})) if modelo else None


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
        reavaliador=_reavaliador(settings),
        sinonimos=sinonimos.carregar(caminho_sinonimos),
        secoes=tuple(p for p in (parte.strip().strip('/') for parte in os.environ.get('ESCOLIO_MCP_SECOES', '').split(',')) if p),
    )


def criar_servidor(ctx: ferramentas.Contexto | Callable[[], ferramentas.Contexto]):
    """O servidor com as ferramentas. Com uma função no lugar do contexto, ele só é montado na primeira chamada.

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
    def buscar_trechos(
        consulta: str,
        top_k: int = 6,
        pasta: str | None = None,
        busca_anterior_util: bool | None = None,
        busca_anterior_id: str | None = None,
    ) -> dict:
        """Busca trechos nos docs e specs indexados (BM25 + vetor), um por nota, do mais ao menos relevante.

        Pergunte em português ou inglês, com as palavras que o documento usaria. `pasta` restringe a uma subpasta
        (ex.: "specs/085-procedural-ou-unico"). Devolve `busca_id`, `indice` (frescor) e os trechos com caminho e
        offsets, mais `outras_pastas` (código, skills) quando configuradas. Não gera resposta. Para código ou para
        decidir se algo já existe, use achar_codigo / ja_existe. `busca_anterior_util` (+ `busca_anterior_id`): a busca
        anterior serviu? Responda aqui, sem chamada extra.
        """
        from escolio.mcp import ferramentas

        return ferramentas.buscar_trechos(
            contexto(), consulta, top_k=top_k, pasta=pasta,
            busca_anterior_util=busca_anterior_util, busca_anterior_id=busca_anterior_id,
        )

    @servidor.tool(annotations=leitura_apenas)
    def achar_codigo(
        consulta: str,
        tipo: str | None = None,
        limite: int = 5,
        busca_anterior_util: bool | None = None,
        busca_anterior_id: str | None = None,
    ) -> dict:
        """Acha classes GDScript e módulos Python do jogo pelo que fazem (catálogo `_codigo/`), sem texto longo.

        Descreva a função em palavras ("tocar som de passo conforme o piso"), não o nome da classe. `tipo`: "gd" ou
        "py" (omita para os dois). Cada item traz `caminho` (relativo ao repositório, pronto para abrir), `nome`,
        `estende`, `funcoes`, `sinais` ou `classes`, `resumo` curto e `score`. Abra o arquivo antes de reaproveitar.
        """
        from escolio.mcp import ferramentas

        return ferramentas.achar_codigo(
            contexto(), consulta, tipo=tipo, limite=limite,
            busca_anterior_util=busca_anterior_util, busca_anterior_id=busca_anterior_id,
        )

    @servidor.tool(annotations=leitura_apenas)
    def ja_existe(
        descricao: str, busca_anterior_util: bool | None = None, busca_anterior_id: str | None = None
    ) -> dict:
        """CHAME ANTES de criar um script, asset, animação ou classe: diz se o repositório já tem algo parecido.

        `descricao`: o que você ia criar, em uma frase. Devolve até 5 `candidatos` (código e docs, com `caminho`; com a
        reavaliação ligada, também `relevancia` de 0 a 1) e um `veredito`: "provavel" (reaproveite ou estenda o candidato),
        "talvez" (abra e confira) ou "nenhum" (nada parecido apareceu, o que não prova que não existe: repita com o
        substantivo concreto). O veredito é heurístico e erra: o 1º candidato é o certo em cerca da metade dos casos,
        então abra os candidatos antes de decidir.
        """
        from escolio.mcp import ferramentas

        return ferramentas.ja_existe(
            contexto(), descricao,
            busca_anterior_util=busca_anterior_util, busca_anterior_id=busca_anterior_id,
        )

    @servidor.tool(annotations=leitura_apenas)
    def ler_nota(note_id: str, char_start: int = 0, char_end: int | None = None, busca_id: str | None = None) -> dict:
        """Lê o texto de uma nota (inteira ou de char_start a char_end, até 20 mil caracteres) para ampliar o contexto.

        Passe o `busca_id` da busca que a achou: ler conta como sinal de que a busca serviu.
        """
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
