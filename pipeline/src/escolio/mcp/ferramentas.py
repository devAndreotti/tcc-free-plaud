"""As ferramentas do servidor MCP como funções comuns (testáveis sem o protocolo).

Só recuperação: quem pergunta é outro agente (Claude, Codex...), que lê os trechos, decide e se abstém sozinho.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from escolio.app.config import Settings
from escolio.corpus.ask import retrieve_corpus_hits
from escolio.mcp import catalogo, registro, sinonimos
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
# Vários trechos da mesma nota ocupariam as vagas; a busca traz mais trechos que o pedido e fica com o melhor de cada nota.
FATOR_POOL = 3
# Pastas à parte (`Contexto.secoes`): quantas notas voltam de cada uma e quantos caracteres do trecho.
NOTAS_POR_SECAO = 5
POOL_SECAO = 50
TRECHO_SECAO = 400
ARQUIVO_INDEXACAO = 'ultima-indexacao.json'
# O timer de sincronização roda a cada 30 min; mais de 1 h sem indexar é o timer parado ou falhando.
IDADE_AVISO_HORAS = 1.0
MAX_ITENS_LISTA = 12
RESUMO_CODIGO = 120
CANDIDATOS_JA_EXISTE = 5
# `ja_existe` busca mais candidatos do que devolve e, havendo reavaliador, pontua os melhores com ele.
POOL_JA_EXISTE = 6
# Trechos que a busca fatia antes de ficar com um por nota: a profundidade do RRF muda os scores e, com mais trechos, o 1º
# candidato piorava (top1 20/56 contra 24/56 com 9 trechos, medido em 12/12/2026).
TRECHOS_JA_EXISTE = 9
TEXTO_REAVALIACAO = 600
ESCALA_RRF = 60
PESO_REAVALIACAO = 2.0
# Veredito por relevância (cross-encoder `BAAI/bge-reranker-v2-m3`, probabilidade de 0 a 1 do par consulta-nota). Medido
# em 12/12/2026 nas 61 consultas rotuladas (`data/datasets/ja_existe_memory_apartment`): o 1º candidato reordenado com
# relevância >= 0,03 é o certo em 19 de 32 casos (59%); abaixo de 0,003 só 4 de 13 (31%), e 2 dos 5 `nao_existe` ficam aí.
# O 1º certo passou de 24/56 (RRF) para 30/56; o recall@3 ficou em 40/56 e o recall@5 em 42/56. Sem fronteira limpa: `nenhum`
# não prova que nada existe (7 `parcial` e 4 `existe` também caíram nele, contra 2 `nao_existe`).
# Heurística calibrada na mesma amostra: confira o candidato antes de decidir.
LIMIAR_RELEVANCIA_PROVAVEL = 0.03
LIMIAR_RELEVANCIA_TALVEZ = 0.003
# Limiares do `veredito` por RRF (sem reavaliador): HEURÍSTICA. Medidos em 12/12/2026 com 61 consultas reais rotuladas
# (`data/datasets/ja_existe_memory_apartment`): os 61 vereditos saíram `provavel` (o 1º candidato pontua 0,0307 a 0,0410),
# 34 existe / 22 parcial / 5 nao_existe; a AUC do score do 1º para separar nao_existe é 0,50 e o recall@3 é 40/56. Nenhum
# limiar novo separa essas classes (nao_existe vai de 0,0346 a 0,0410, dentro da faixa de existe), então os valores
# ficam: mexer neles sem outro sinal só troca falso `provavel` por `existe` perdido. A escala vem do RRF de `retrieval/search.py`: cada lista soma peso/(60 + posição), com peso
# 1,5 no lexical e 1,0 no vetor. Um só 1º lugar vale no máximo 1,5/61 = 0,0246 (lexical) ou 1/61 = 0,0164 (vetor); estar
# nas duas listas no topo soma até 2,5/61 = 0,041.
#  - PROVAVEL (>= 0,030): só se alcança aparecendo nas DUAS listas, com ao menos uma bem posicionada (ex.: 1º lexical
#    + qualquer posição até ~125º no vetor; 1º no vetor + lexical até ~50º). Palavra e sentido concordam: quase
#    sempre é o que se procura.
#  - TALVEZ (>= 0,015): numa lista só, no topo (lexical até ~40º; vetor até ~6º). Algo parecido existe, mas confira
#    antes de reaproveitar.
#  - abaixo disso, o candidato é ruído do RRF: NENHUM.
# Sem embedder (só lexical) o score é a contagem de termos, outra escala: o veredito vira só "talvez" ou "nenhum".
LIMIAR_PROVAVEL = 0.030
LIMIAR_TALVEZ = 0.015


@dataclass
class Contexto:
    settings: Settings
    registro: Path
    raiz: Path | None = None
    embedder: Embedder | None = None
    vector_store: LocalVectorStore | None = None
    reranker: Reranker | None = None
    # Pontua (consulta, nota) só para o `ja_existe`: reordena os candidatos e dá o veredito. Opcional (ESCOLIO_MCP_REAVALIAR).
    reavaliador: Reranker | None = None
    sinonimos: sinonimos.Grupos = ()
    # Subpastas (relativas à raiz) buscadas também à parte, para o que as outras notas soterram: o catálogo de
    # classes, as skills. Cada uma devolve até NOTAS_POR_SECAO notas em `outras_pastas`, sem repetir as de `trechos`.
    secoes: tuple[str, ...] = ()


# `list_chunk_ids` lê a tabela inteira (milhares de linhas) e antes rodava em toda busca. Guardado por arquivo do banco e
# invalidado quando a data de modificação ou o tamanho mudam (a reindexação do timer grava o arquivo).
_CHUNKS: dict[str, tuple[tuple[int, int], set[str]]] = {}


def _chunk_ids(ctx: Contexto, connection) -> set[str]:
    caminho = ctx.settings.sqlite_path
    try:
        stat = caminho.stat()
    except OSError:
        return list_chunk_ids(connection)
    chave = (stat.st_mtime_ns, stat.st_size)
    guardado = _CHUNKS.get(str(caminho))
    if guardado is not None and guardado[0] == chave:
        return guardado[1]
    ids = list_chunk_ids(connection)
    _CHUNKS[str(caminho)] = (chave, ids)
    return ids


def _agora() -> datetime:
    return datetime.now(UTC)


def indice(ctx: Contexto) -> dict:
    """Frescor do índice: quando a sincronização terminou a última indexação e há quantas horas (`aviso` se > 1 h)."""
    arquivo = ctx.settings.data_dir / ARQUIVO_INDEXACAO
    try:
        indexado = datetime.fromtimestamp(arquivo.stat().st_mtime, UTC)
    except OSError:
        return {'indexado_em': None, 'idade_horas': None, 'aviso': 'sem registro da última indexação: frescor do índice desconhecido'}
    horas = round(max(0.0, (_agora() - indexado).total_seconds()) / 3600, 1)
    resposta: dict = {'indexado_em': indexado.isoformat(timespec='seconds'), 'idade_horas': horas}
    if horas > IDADE_AVISO_HORAS:
        resposta['aviso'] = f'índice com {horas} h: o que mudou no repositório desde então pode não aparecer'
    return resposta


def _caminho(ctx: Contexto, fonte: Path) -> str:
    """Caminho relativo à raiz do repositório indexado (o que o agente abre), ou o absoluto fora dela."""
    if ctx.raiz is not None and fonte.is_relative_to(ctx.raiz):
        return fonte.relative_to(ctx.raiz).as_posix()
    return fonte.as_posix()


def _recuperar(
    ctx: Contexto, connection, consulta: str, limite: int, escopo: frozenset[str] | None, trechos: int | None = None
) -> list:
    """Os `limite` melhores trechos da busca híbrida (lexical sem embedder) no escopo, um por nota."""
    if escopo is not None and not escopo:
        return []
    hits, _ = retrieve_corpus_hits(
        consulta,
        connection=connection,
        valid_chunk_ids=_chunk_ids(ctx, connection),
        top_k=trechos or limite * FATOR_POOL,
        strategy='hybrid' if ctx.embedder is not None else 'lexical',
        vector_store=ctx.vector_store,
        embedder=ctx.embedder,
        note_ids=escopo,
        reranker=ctx.reranker,
        lexical_query=sinonimos.expandir(consulta, ctx.sinonimos),
    )
    vistas: set[str] = set()
    unicas = []
    for hit in hits:
        if hit.chunk.note_id not in vistas:
            vistas.add(hit.chunk.note_id)
            unicas.append(hit)
    return unicas[:limite]


def _trechos(ctx: Contexto, hits: list, notas: dict, limite_texto: int | None = None) -> list[dict]:
    # Um trecho cuja nota sumiu do banco (vetor antigo, reindexação no meio) é pulado, não derruba a busca.
    hits = [hit for hit in hits if hit.chunk.note_id in notas]
    return [
        {
            'posicao': posicao,
            'note_id': hit.chunk.note_id,
            'titulo': notas[hit.chunk.note_id].title,
            'caminho': _caminho(ctx, notas[hit.chunk.note_id].source_path),
            'char_start': hit.chunk.char_start,
            'char_end': hit.chunk.char_end,
            'score': round(hit.score, 4),
            'trecho': hit.chunk.chunk_text
            if limite_texto is None or len(hit.chunk.chunk_text) <= limite_texto
            else hit.chunk.chunk_text[:limite_texto].rstrip() + '…',
        }
        for posicao, hit in enumerate(hits, start=1)
    ]


def _feedback(ctx: Contexto, busca_anterior_id: str | None, busca_anterior_util: bool | None) -> None:
    """A utilidade da busca anterior, dita junto da próxima chamada (sem chamada extra). Id desconhecido é ignorado."""
    if busca_anterior_util is None or not busca_anterior_id:
        return
    if busca_anterior_id in registro.buscas_por_id(registro.ler(ctx.registro)):
        registro.registrar(
            ctx.registro, {'tipo': 'feedback', 'busca_id': busca_anterior_id, 'util': bool(busca_anterior_util)}
        )


def buscar_trechos(
    ctx: Contexto,
    consulta: str,
    top_k: int = 6,
    pasta: str | None = None,
    busca_anterior_util: bool | None = None,
    busca_anterior_id: str | None = None,
) -> dict:
    if not consulta.strip():
        raise ValueError('consulta vazia')
    _feedback(ctx, busca_anterior_id, busca_anterior_util)
    top_k = max(1, min(top_k, MAX_TOP_K))
    busca_id = uuid.uuid4().hex[:12]
    connection = init_sqlite(ctx.settings.sqlite_path)
    try:
        escopo = None
        if pasta:
            base = ctx.raiz / pasta if ctx.raiz is not None else Path(pasta)
            escopo = frozenset(note_ids_under_root(connection, str(base)))
        hits = _recuperar(ctx, connection, consulta, top_k, escopo)
        vistas = {hit.chunk.note_id for hit in hits}
        outras: dict[str, list] = {}
        if not pasta and ctx.raiz is not None:
            for secao in ctx.secoes:
                escopo_secao = frozenset(note_ids_under_root(connection, str(ctx.raiz / secao))) - vistas
                achados = _recuperar(ctx, connection, consulta, NOTAS_POR_SECAO, escopo_secao, POOL_SECAO)
                if achados:
                    outras[secao] = achados
        notas = get_notes_by_id(connection, [hit.chunk.note_id for lista in (hits, *outras.values()) for hit in lista])
    finally:
        connection.close()
    trechos = _trechos(ctx, hits, notas)
    resposta: dict = {'busca_id': busca_id, 'indice': indice(ctx), 'trechos': trechos}
    por_pasta = {secao: _trechos(ctx, achados, notas, TRECHO_SECAO) for secao, achados in outras.items()}
    if por_pasta:
        resposta['outras_pastas'] = por_pasta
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
            'outras_pastas': {secao: [t['caminho'] for t in lista] for secao, lista in por_pasta.items()},
        },
    )
    return resposta


_FUNCOES = re.compile(r'Funções públicas: (.+?)\.\s*$', re.MULTILINE)
_SINAIS = re.compile(r'Sinais: (.+?)\.\s*$', re.MULTILINE)
_CLASSES = re.compile(r'Classes: (.+?)\.\s*$', re.MULTILINE)
_ESTENDE = re.compile(r'estende `([^`]+)`')
_NOMES = re.compile(r'`([^`]+?)(?:\(\))?`')
_SUFIXO_TIPO = {'gd': '.gd.md', 'py': '.py.md'}


def _lista(regex: re.Pattern, texto: str) -> list[str]:
    achado = regex.search(texto)
    return _NOMES.findall(achado.group(1))[:MAX_ITENS_LISTA] if achado else []


def _resumo_codigo(texto: str) -> str:
    """A primeira frase do comentário da nota do catálogo (o que vem entre o cabeçalho e as listas)."""
    for paragrafo in texto.split('\n\n')[2:]:
        if not paragrafo.startswith(('Funções públicas:', 'Sinais:', 'Classes:', 'Termos:')):
            primeira = paragrafo.strip().replace('\n', ' ')
            return primeira if len(primeira) <= RESUMO_CODIGO else primeira[:RESUMO_CODIGO].rstrip() + '…'
    return ''


def _item_codigo(nota, hit) -> dict:
    texto = nota.normalized_text
    caminho = nota.source_path.as_posix()
    # `<raiz>/_codigo/game/x.gd.md` -> `game/x.gd`: o caminho que o agente abre no repositório.
    aberto = caminho.split(f'/{catalogo.PREFIXO}', 1)[-1].removeprefix(catalogo.PREFIXO).removesuffix('.md')
    item: dict = {'caminho': aberto, 'nome': nota.title, 'score': round(hit.score, 4)}
    if (estende := _ESTENDE.search(texto)) is not None:
        item['estende'] = estende.group(1)
    for chave, regex in (('funcoes', _FUNCOES), ('sinais', _SINAIS), ('classes', _CLASSES)):
        if lista := _lista(regex, texto):
            item[chave] = lista
    if resumo := _resumo_codigo(texto):
        item['resumo'] = resumo
    return item


def _codigo(
    ctx: Contexto, connection, consulta: str, tipo: str | None, limite: int, trechos: int | None = None
) -> list[tuple[str, dict]]:
    """Os melhores itens do catálogo `_codigo/` para a consulta: [(note_id, item)]."""
    if ctx.raiz is None:
        raise ValueError('achar_codigo precisa de ESCOLIO_MCP_RAIZ (a raiz do repositório indexado)')
    if tipo is not None and tipo not in _SUFIXO_TIPO:
        raise ValueError(f'tipo deve ser um de: {", ".join(_SUFIXO_TIPO)}')
    escopo = note_ids_under_root(connection, str(ctx.raiz / catalogo.PREFIXO.rstrip('/')))
    if tipo is not None:
        sufixo = _SUFIXO_TIPO[tipo]
        linhas = connection.execute('SELECT note_id, source_path FROM notes').fetchall()
        escopo &= {str(r['note_id']) for r in linhas if str(r['source_path']).endswith(sufixo)}
    hits = _recuperar(ctx, connection, consulta, limite, frozenset(escopo), trechos)
    notas = get_notes_by_id(connection, [hit.chunk.note_id for hit in hits])
    return [(hit.chunk.note_id, _item_codigo(notas[hit.chunk.note_id], hit)) for hit in hits if hit.chunk.note_id in notas]


def _registrar_busca(ctx: Contexto, ferramenta: str, consulta: str, note_ids: list[str], caminhos: list[str]) -> str:
    busca_id = uuid.uuid4().hex[:12]
    registro.registrar(
        ctx.registro,
        {
            'tipo': 'busca',
            'busca_id': busca_id,
            'ferramenta': ferramenta,
            'consulta': consulta,
            'note_ids': note_ids,
            'caminhos': caminhos,
        },
    )
    return busca_id


def achar_codigo(
    ctx: Contexto,
    consulta: str,
    tipo: str | None = None,
    limite: int = 5,
    busca_anterior_util: bool | None = None,
    busca_anterior_id: str | None = None,
) -> dict:
    if not consulta.strip():
        raise ValueError('consulta vazia')
    _feedback(ctx, busca_anterior_id, busca_anterior_util)
    limite = max(1, min(limite, MAX_TOP_K))
    connection = init_sqlite(ctx.settings.sqlite_path)
    try:
        achados = _codigo(ctx, connection, consulta, tipo, limite)
    finally:
        connection.close()
    busca_id = _registrar_busca(ctx, 'achar_codigo', consulta, [n for n, _ in achados], [i['caminho'] for _, i in achados])
    return {'busca_id': busca_id, 'indice': indice(ctx), 'codigo': [item for _, item in achados]}


def _veredito(score: float | None, hibrido: bool) -> str:
    if score is None or score < (LIMIAR_TALVEZ if hibrido else 0.5):
        return 'nenhum'
    if not hibrido:
        return 'talvez'
    return 'provavel' if score >= LIMIAR_PROVAVEL else 'talvez'


def _veredito_relevancia(relevancia: float | None) -> str:
    if relevancia is None or relevancia < LIMIAR_RELEVANCIA_TALVEZ:
        return 'nenhum'
    return 'provavel' if relevancia >= LIMIAR_RELEVANCIA_PROVAVEL else 'talvez'


def _reavaliar(ctx: Contexto, descricao: str, candidatos: list[tuple[str, dict]], notas: dict) -> bool:
    """Põe `relevancia` nos melhores candidatos e os reordena; False se não há reavaliador ou ele falhou."""
    if ctx.reavaliador is None or not candidatos:
        return False
    pool = candidatos[:POOL_JA_EXISTE]
    try:
        pontos = ctx.reavaliador.score(descricao, [notas[n].normalized_text[:TEXTO_REAVALIACAO] for n, _ in pool])
    except Exception:
        return False
    for (_, candidato), ponto in zip(pool, pontos, strict=True):
        candidato['relevancia'] = round(ponto, 4)
    pool.sort(key=lambda par: par[1]['score'] * ESCALA_RRF + PESO_REAVALIACAO * par[1]['relevancia'], reverse=True)
    candidatos[:POOL_JA_EXISTE] = pool
    return True


def ja_existe(
    ctx: Contexto, descricao: str, busca_anterior_util: bool | None = None, busca_anterior_id: str | None = None
) -> dict:
    if not descricao.strip():
        raise ValueError('descrição vazia')
    _feedback(ctx, busca_anterior_id, busca_anterior_util)
    connection = init_sqlite(ctx.settings.sqlite_path)
    try:
        codigo = _codigo(ctx, connection, descricao, None, POOL_JA_EXISTE, TRECHOS_JA_EXISTE) if ctx.raiz is not None else []
        gerais = _recuperar(ctx, connection, descricao, POOL_JA_EXISTE, None, TRECHOS_JA_EXISTE)
        notas = get_notes_by_id(connection, [hit.chunk.note_id for hit in gerais] + [n for n, _ in codigo])
    finally:
        connection.close()
    candidatos: dict[str, dict] = {}
    for note_id, item in codigo:
        candidatos[note_id] = {'origem': 'codigo', **item}
    for hit in gerais:
        nota = notas.get(hit.chunk.note_id)
        if nota is None or hit.chunk.note_id in candidatos:
            continue
        candidatos[hit.chunk.note_id] = {
            'origem': 'doc',
            'caminho': _caminho(ctx, nota.source_path),
            'nome': nota.title,
            'score': round(hit.score, 4),
        }
    ordenados = sorted(candidatos.items(), key=lambda par: par[1]['score'], reverse=True)
    reavaliado = _reavaliar(ctx, descricao, ordenados, notas)
    melhores = ordenados[:CANDIDATOS_JA_EXISTE]
    busca_id = _registrar_busca(ctx, 'ja_existe', descricao, [n for n, _ in melhores], [c['caminho'] for _, c in melhores])
    if reavaliado:
        veredito = _veredito_relevancia(melhores[0][1]['relevancia'])
    else:
        veredito = _veredito(melhores[0][1]['score'] if melhores else None, ctx.embedder is not None)
    return {
        'busca_id': busca_id,
        'indice': indice(ctx),
        'veredito': veredito,
        'candidatos': [c for _, c in melhores],
    }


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
    if busca_id:
        # Ler uma nota da busca é voto implícito de que ela serviu: o agente raramente chama `avaliar_busca`.
        registro.registrar(ctx.registro, {'tipo': 'implicito', 'busca_id': busca_id, 'note_id': note_id})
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
