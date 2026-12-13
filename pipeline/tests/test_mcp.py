import asyncio
import json
import os
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path

import pytest
from typer.testing import CliRunner

from escolio.app.config import Settings
from escolio.cli import app
from escolio.corpus.service import index_corpus_path
from escolio.mcp import catalogo, ferramentas, registro, servidor, sinonimos
from escolio.storage.sqlite import init_sqlite
from escolio.storage.vector import LocalVectorStore


class FakeEmbedder:
    model_name = 'fake-hash'

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vector = [0.0] * 32
            for token in text.lower().split():
                vector[sum(ord(char) for char in token) % len(vector)] += 1.0
            vectors.append(vector)
        return vectors


NOTAS = {
    'specs/085-procedural/spec.md': '# Procedural ou único\n\nPontue o objeto: família vale mais dois pontos e '
    'aparecer três vezes vale mais dois. Soma quatro ou mais é procedural.',
    'specs/087-gente/spec.md': '# Gente\n\nOs corpos saem do roster de personagens com o esqueleto UAL. Gente de '
    'cilindro é defeito.',
    'docs/vento.md': '# Vento\n\nO vento é um só: WeatherState publica a direção e a brisa da casa regula a força.',
}


@pytest.fixture
def ctx(tmp_path: Path) -> ferramentas.Contexto:
    raiz = tmp_path / 'repo'
    for relativo, texto in NOTAS.items():
        arquivo = raiz / relativo
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        arquivo.write_text(texto, encoding='utf-8')
    settings = Settings(
        workspace_dir=tmp_path,
        data_dir=tmp_path / 'data',
        notes_dir=tmp_path / 'data' / 'notes',
        results_dir=tmp_path / 'data' / 'results',
        sqlite_path=tmp_path / 'data' / 'escolio.sqlite3',
        vector_store_dir=tmp_path / 'data' / 'vector_store',
        vector_collection_name='mcp_test',
        embedding_model='fake-hash',
        default_chunk_size=300,
        default_chunk_overlap=40,
    )
    store = LocalVectorStore(settings.vector_store_dir, collection_name=settings.vector_collection_name)
    connection = init_sqlite(settings.sqlite_path)
    resultado = index_corpus_path(
        raiz, settings=settings, connection=connection, vector_store=store, embedder=FakeEmbedder(), recursive=True
    )
    connection.close()
    assert resultado.indexed_count == 3
    return ferramentas.Contexto(
        settings=settings, registro=tmp_path / 'uso.jsonl', raiz=raiz.resolve(), embedder=FakeEmbedder(), vector_store=store
    )


def test_buscar_trechos_devolve_caminho_relativo_e_registra(ctx: ferramentas.Contexto) -> None:
    resposta = ferramentas.buscar_trechos(ctx, 'quantos pontos vale uma família no procedural', top_k=50)
    primeiro = resposta['trechos'][0]
    assert primeiro['caminho'] == 'specs/085-procedural/spec.md'
    assert primeiro['posicao'] == 1
    assert 'família' in primeiro['trecho']
    [evento] = registro.ler(ctx.registro)
    assert evento['tipo'] == 'busca'
    assert evento['busca_id'] == resposta['busca_id']
    assert evento['top_k'] == ferramentas.MAX_TOP_K
    assert evento['caminhos'][0] == 'specs/085-procedural/spec.md'


def test_buscar_trechos_restringe_a_pasta(ctx: ferramentas.Contexto) -> None:
    resposta = ferramentas.buscar_trechos(ctx, 'vento brisa gente roster', pasta='docs')
    assert {t['caminho'] for t in resposta['trechos']} == {'docs/vento.md'}
    assert ferramentas.buscar_trechos(ctx, 'vento', pasta='pasta_que_nao_existe')['trechos'] == []


def _indexar_nota(ctx: ferramentas.Contexto, relativo: str, texto: str) -> None:
    assert ctx.raiz is not None
    arquivo = ctx.raiz / relativo
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    arquivo.write_text(texto, encoding='utf-8')
    connection = init_sqlite(ctx.settings.sqlite_path)
    index_corpus_path(
        ctx.raiz, settings=ctx.settings, connection=connection, vector_store=ctx.vector_store, embedder=FakeEmbedder(),
        recursive=True,
    )
    connection.close()


def test_buscar_trechos_devolve_uma_nota_por_trecho(ctx: ferramentas.Contexto) -> None:
    # Nota longa em vários trechos: sem a deduplicação, ela sozinha ocuparia as vagas do top_k.
    _indexar_nota(ctx, 'docs/ventania.md', '# Ventania\n\n' + ' '.join(f'A ventania {i} sopra o vento forte.' for i in range(60)))
    resposta = ferramentas.buscar_trechos(ctx, 'vento ventania sopra vento forte', top_k=3)
    ids = [t['note_id'] for t in resposta['trechos']]
    assert len(ids) == len(set(ids))
    assert {'docs/ventania.md', 'docs/vento.md'} <= {t['caminho'] for t in resposta['trechos']}
    assert [t['posicao'] for t in resposta['trechos']] == list(range(1, len(ids) + 1))
    assert 'outras_pastas' not in resposta


def test_buscar_trechos_devolve_outras_pastas_sem_repetir_nem_vazar(
    ctx: ferramentas.Contexto, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ferramentas, 'TRECHO_SECAO', 100)
    _indexar_nota(ctx, '_codigo/game/house_breeze.gd.md', '# HouseBreeze\n\nClasse da brisa da casa: ' + 'regula o vento. ' * 80)
    com = replace(ctx, secoes=('_codigo', 'pasta_que_nao_existe', 'docs'))
    resposta = ferramentas.buscar_trechos(com, 'brisa da casa regula o vento', top_k=1)
    principais = {t['caminho'] for t in resposta['trechos']}
    outras = resposta['outras_pastas']
    assert set(outras) <= {'_codigo', 'docs'}
    assert '_codigo' in outras or '_codigo/game/house_breeze.gd.md' in principais
    for secao, trechos in outras.items():
        assert trechos and [t['posicao'] for t in trechos] == list(range(1, len(trechos) + 1))
        for trecho in trechos:
            assert trecho['caminho'].startswith(f'{secao}/')
            assert trecho['caminho'] not in principais
            assert len(trecho['trecho']) <= ferramentas.TRECHO_SECAO + 1
    if '_codigo' in outras:
        assert outras['_codigo'][0]['trecho'].endswith('…')
    [evento] = registro.ler(ctx.registro)
    assert evento['outras_pastas'] == {s: [t['caminho'] for t in ts] for s, ts in outras.items()}


def test_outras_pastas_ficam_de_fora_com_pasta_ou_sem_raiz(ctx: ferramentas.Contexto) -> None:
    com = replace(ctx, secoes=('docs',))
    assert 'outras_pastas' not in ferramentas.buscar_trechos(com, 'vento', pasta='specs')
    sem_raiz = replace(com, raiz=None)
    assert 'outras_pastas' not in ferramentas.buscar_trechos(sem_raiz, 'vento')


def test_buscar_trechos_sem_embedder_usa_lexical_e_recusa_consulta_vazia(ctx: ferramentas.Contexto) -> None:
    lexical = ferramentas.Contexto(settings=ctx.settings, registro=ctx.registro, raiz=ctx.raiz)
    assert lexical.raiz is not None
    resposta = ferramentas.buscar_trechos(lexical, 'esqueleto UAL', top_k=0)
    assert resposta['trechos'][0]['caminho'] == 'specs/087-gente/spec.md'
    assert len(resposta['trechos']) == 1
    with pytest.raises(ValueError, match='consulta vazia'):
        ferramentas.buscar_trechos(ctx, '   ')


def test_pasta_sem_raiz_usa_o_caminho_dado(ctx: ferramentas.Contexto) -> None:
    sem_raiz = ferramentas.Contexto(settings=ctx.settings, registro=ctx.registro, embedder=FakeEmbedder(),
                                    vector_store=ctx.vector_store)
    resposta = ferramentas.buscar_trechos(sem_raiz, 'vento', pasta=str(ctx.raiz / 'docs'))
    assert [Path(t['caminho']).name for t in resposta['trechos']] == ['vento.md']
    assert Path(resposta['trechos'][0]['caminho']).is_absolute()


def test_ler_nota_intervalo_truncamento_e_erro(ctx: ferramentas.Contexto, monkeypatch: pytest.MonkeyPatch) -> None:
    busca = ferramentas.buscar_trechos(ctx, 'vento brisa')
    note_id = busca['trechos'][0]['note_id']
    inteira = ferramentas.ler_nota(ctx, note_id, busca_id=busca['busca_id'])
    assert inteira['caminho'] == 'docs/vento.md'
    assert inteira['truncado'] is False
    assert inteira['char_end'] == inteira['tamanho']
    pedaco = ferramentas.ler_nota(ctx, note_id, char_start=-5, char_end=10)
    assert pedaco['char_start'] == 0
    assert pedaco['texto'] == inteira['texto'][:10]
    monkeypatch.setattr(ferramentas, 'MAX_LEITURA', 4)
    curto = ferramentas.ler_nota(ctx, note_id)
    assert curto['truncado'] is True
    assert len(curto['texto']) == 4
    with pytest.raises(ValueError, match='não existe'):
        ferramentas.ler_nota(ctx, 'nota-inventada')
    leituras = [e for e in registro.ler(ctx.registro) if e['tipo'] == 'leitura']
    assert leituras[0]['busca_id'] == busca['busca_id']


def test_avaliar_busca_valida_e_registra(ctx: ferramentas.Contexto) -> None:
    busca = ferramentas.buscar_trechos(ctx, 'gente de cilindro')
    with pytest.raises(ValueError, match='resultado deve ser'):
        ferramentas.avaliar_busca(ctx, busca['busca_id'], 'talvez')
    with pytest.raises(ValueError, match='não foi registrada'):
        ferramentas.avaliar_busca(ctx, 'inexistente', 'certo')
    assert ferramentas.avaliar_busca(ctx, busca['busca_id'], 'certo')['ok'] is True


def _evento(caminho: Path, **campos) -> None:
    registro.registrar(caminho, campos)


def test_dataset_e_resumo_a_partir_do_uso(tmp_path: Path) -> None:
    uso = tmp_path / 'mcp' / 'uso.jsonl'
    assert registro.ler(uso) == []
    _evento(uso, tipo='busca', busca_id='a', consulta='pontos da família', note_ids=['n85', 'n87'])
    _evento(uso, tipo='busca', busca_id='b', consulta='onde fica o vento', note_ids=['n87', 'n-vento'])
    _evento(uso, tipo='busca', busca_id='c', consulta='qual o cavalo do jogo', note_ids=['n87'])
    _evento(uso, tipo='busca', busca_id='d', consulta='algo vago', note_ids=['n85'])
    _evento(uso, tipo='busca', busca_id='e', consulta='sem resultado', note_ids=[])
    _evento(uso, tipo='leitura', busca_id='a', note_id='n85')
    _evento(uso, tipo='avaliacao', busca_id='a', resultado='errado')
    _evento(uso, tipo='avaliacao', busca_id='a', resultado='certo', trecho_certo='mais dois pontos')
    _evento(uso, tipo='avaliacao', busca_id='b', resultado='parcial', note_id_certo='n-vento')
    _evento(uso, tipo='avaliacao', busca_id='c', resultado='nao_existe')
    _evento(uso, tipo='avaliacao', busca_id='d', resultado='errado')
    _evento(uso, tipo='avaliacao', busca_id='e', resultado='certo')
    _evento(uso, tipo='avaliacao', busca_id='sumiu', resultado='certo')

    dataset = registro.exportar_dataset(uso, 'teste')
    por_id = {s.sample_id: s for s in dataset.samples}
    assert set(por_id) == {'mcp-a', 'mcp-b', 'mcp-c'}
    assert por_id['mcp-a'].expected_note_id == 'n85'
    assert por_id['mcp-a'].expected_terms == ['mais dois pontos']
    assert por_id['mcp-b'].expected_note_id == 'n-vento'
    assert por_id['mcp-b'].expected_terms == []
    assert por_id['mcp-c'].category == 'negativa'
    assert por_id['mcp-c'].expected_note_id is None

    numeros = registro.resumo(uso)
    assert numeros['buscas'] == 5
    assert numeros['leituras'] == 1
    assert numeros['avaliadas'] == 6
    assert numeros['por_resultado'] == {'certo': 3, 'parcial': 1, 'errado': 1, 'nao_existe': 1}
    assert numeros['taxa_certo'] == 0.6  # 3 certo de 5 com resposta (o nao_existe fica fora)
    assert numeros['com_gabarito'] == 2
    assert numeros['acerto_top1'] == 0.5
    assert numeros['acerto_devolvidos'] == 1.0
    vazio = registro.resumo(tmp_path / 'nada.jsonl')
    assert vazio['acerto_top1'] is None
    assert vazio['taxa_certo'] is None
    assert vazio['acerto_devolvidos'] is None


def test_servidor_expoe_as_ferramentas(ctx: ferramentas.Contexto, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('ESCOLIO_MCP_INSTRUCOES', 'O notes.md vence o spec.md.')
    mcp = servidor.criar_servidor(ctx)
    assert mcp.instructions.endswith('O notes.md vence o spec.md.')
    nomes = sorted(tool.name for tool in asyncio.run(mcp.list_tools()))
    assert nomes == ['achar_codigo', 'avaliar_busca', 'buscar_trechos', 'ja_existe', 'ler_nota']
    anotacoes = {tool.name: tool.annotations for tool in asyncio.run(mcp.list_tools())}
    for nome in ('buscar_trechos', 'ler_nota', 'achar_codigo', 'ja_existe'):
        assert anotacoes[nome].read_only_hint is True and anotacoes[nome].idempotent_hint is True
    assert anotacoes['avaliar_busca'].read_only_hint is False
    assert anotacoes['avaliar_busca'].destructive_hint is False

    async def fluxo() -> tuple[dict, dict, dict]:
        busca = await mcp.call_tool('buscar_trechos', {'consulta': 'vento brisa', 'top_k': 2})
        busca = _estruturado(busca)
        leitura = _estruturado(await mcp.call_tool('ler_nota', {'note_id': busca['trechos'][0]['note_id']}))
        nota = _estruturado(await mcp.call_tool('avaliar_busca', {'busca_id': busca['busca_id'], 'resultado': 'certo'}))
        return busca, leitura, nota

    busca, leitura, nota = asyncio.run(fluxo())
    assert busca['trechos'][0]['caminho'] == 'docs/vento.md'
    assert leitura['titulo'] == 'Vento'
    assert nota['resultado'] == 'certo'


def test_servidor_monta_o_contexto_so_na_primeira_chamada(ctx: ferramentas.Contexto) -> None:
    chamadas: list[int] = []

    def montar() -> ferramentas.Contexto:
        chamadas.append(1)
        return ctx

    mcp = servidor.criar_servidor(montar)
    assert chamadas == []
    assert len(asyncio.run(mcp.list_tools())) == 5
    assert chamadas == []

    async def duas_buscas() -> None:
        await mcp.call_tool('buscar_trechos', {'consulta': 'vento'})
        await mcp.call_tool('buscar_trechos', {'consulta': 'gente'})

    asyncio.run(duas_buscas())
    assert chamadas == [1]


def _estruturado(resultado) -> dict:
    return getattr(resultado, 'structured_content', None) or json.loads(resultado.content[0].text)


def test_contexto_padrao_le_as_variaveis(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(data_dir=tmp_path / 'data', vector_store_dir=tmp_path / 'vs', embedding_model='fake-hash')
    monkeypatch.setattr('escolio.providers.embed.get_embedder', lambda *_args, **_kwargs: FakeEmbedder())
    monkeypatch.delenv('ESCOLIO_MCP_RAIZ', raising=False)
    monkeypatch.delenv('ESCOLIO_MCP_REGISTRO', raising=False)
    padrao = servidor.contexto_padrao(settings)
    assert padrao.raiz is None and padrao.reavaliador is None
    assert padrao.registro == tmp_path / 'data' / 'mcp' / 'uso.jsonl'
    monkeypatch.setenv('ESCOLIO_MCP_RAIZ', str(tmp_path))
    monkeypatch.setenv('ESCOLIO_MCP_REGISTRO', str(tmp_path / 'u.jsonl'))
    com_env = servidor.contexto_padrao(settings)
    assert com_env.raiz == tmp_path.resolve()
    assert com_env.registro == tmp_path / 'u.jsonl'
    assert isinstance(com_env.embedder, FakeEmbedder)
    assert com_env.sinonimos == ()
    (tmp_path / 'sin.json').write_text('{"grupos": [["vento", "wind"]]}', encoding='utf-8')
    monkeypatch.setenv('ESCOLIO_MCP_SINONIMOS', 'sin.json')
    assert servidor.contexto_padrao(settings).sinonimos == (frozenset({'vento', 'wind'}),)
    monkeypatch.delenv('ESCOLIO_MCP_RAIZ')
    monkeypatch.setenv('ESCOLIO_MCP_SINONIMOS', str(tmp_path / 'sin.json'))
    assert servidor.contexto_padrao(settings).sinonimos == (frozenset({'vento', 'wind'}),)
    # ESCOLIO_MCP_REAVALIAR liga o cross-encoder do ja_existe sem mexer no reranker da busca
    modelos: list[str] = []
    monkeypatch.setattr('escolio.retrieval.rerank.reranker_from_settings', lambda s: modelos.append(s.rerank_model) or FakeReavaliador({}))
    monkeypatch.setenv('ESCOLIO_MCP_REAVALIAR', 'BAAI/fake')
    ligado = servidor.contexto_padrao(settings)
    assert isinstance(ligado.reavaliador, FakeReavaliador) and ligado.reranker is not None
    assert modelos == ['', 'BAAI/fake']


def test_cli_resumo_e_dataset(tmp_path: Path) -> None:
    uso = tmp_path / 'uso.jsonl'
    _evento(uso, tipo='busca', busca_id='a', consulta='pontos da família', note_ids=['n85'])
    _evento(uso, tipo='avaliacao', busca_id='a', resultado='certo')
    runner = CliRunner()
    resumo = runner.invoke(app, ['mcp', 'resumo', '--registro', str(uso)])
    assert resumo.exit_code == 0
    assert json.loads(resumo.output)['acerto_top1'] == 1.0
    saida = tmp_path / 'out' / 'dataset.json'
    exportado = runner.invoke(app, ['mcp', 'dataset', '--registro', str(uso), '--saida', str(saida)])
    assert exportado.exit_code == 0
    assert '1 perguntas' in exportado.output
    assert json.loads(saida.read_text(encoding='utf-8'))['samples'][0]['expected_note_id'] == 'n85'


def test_cli_usa_o_registro_padrao(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv('ESCOLIO_DATA_DIR', str(tmp_path))
    resumo = CliRunner().invoke(app, ['mcp', 'resumo'])
    assert resumo.exit_code == 0
    assert json.loads(resumo.output)['buscas'] == 0


def test_carregar_aceita_grupos_ou_lista_e_ignora_o_resto(tmp_path: Path) -> None:
    arquivo = tmp_path / 's.json'
    arquivo.write_text('{"_leia": "x", "grupos": [["Iluminação Global", "VoxelGI", "SDFGI"], ["só"], "solto", []]}',
                       encoding='utf-8')
    assert sinonimos.carregar(arquivo) == (frozenset({'iluminacao global', 'voxelgi', 'sdfgi'}),)
    arquivo.write_text('[["vento", "wind"]]', encoding='utf-8')
    assert sinonimos.carregar(arquivo) == (frozenset({'vento', 'wind'}),)
    arquivo.write_text('{"grupos": "não é lista"}', encoding='utf-8')
    assert sinonimos.carregar(arquivo) == ()
    arquivo.write_text('{quebrado', encoding='utf-8')
    assert sinonimos.carregar(arquivo) == ()
    assert sinonimos.carregar(tmp_path / 'nao_existe.json') == ()
    assert sinonimos.carregar(None) == ()


def test_expandir_por_palavra_ou_expressao_inteira() -> None:
    grupos = (frozenset({'iluminacao global', 'voxelgi'}), frozenset({'vento', 'wind', 'gust'}), frozenset({'cat', 'gato'}))
    assert sinonimos.expandir('a Iluminação Global pesa', grupos) == 'a Iluminação Global pesa voxelgi'
    assert sinonimos.expandir('vento e wind', grupos) == 'vento e wind gust'
    assert sinonimos.expandir('location e catálogo', grupos) == 'location e catálogo'
    assert sinonimos.expandir('vento', ()) == 'vento'


def test_buscar_trechos_usa_os_sinonimos_so_no_lexical(ctx: ferramentas.Contexto) -> None:
    lexical = ferramentas.Contexto(settings=ctx.settings, registro=ctx.registro, raiz=ctx.raiz)
    assert ferramentas.buscar_trechos(lexical, 'gust')['trechos'] == []
    com = replace(lexical, sinonimos=(frozenset({'vento', 'wind', 'gust'}),))
    assert [t['caminho'] for t in ferramentas.buscar_trechos(com, 'gust')['trechos']] == ['docs/vento.md']
    hibrida = replace(ctx, sinonimos=com.sinonimos)
    assert 'docs/vento.md' in [t['caminho'] for t in ferramentas.buscar_trechos(hibrida, 'gust')['trechos']]


def test_servidor_sobe_sem_os_imports_pesados() -> None:
    """A partida só carrega o SDK do MCP: chromadb, torch e a CLI ficam para a primeira busca."""
    codigo = (
        'import sys, escolio.mcp.__main__, escolio.mcp.servidor as s; s.criar_servidor(lambda: None); '
        "print(sorted(m for m in ('chromadb', 'torch', 'sentence_transformers', 'escolio.cli', "
        "'escolio.corpus.ask') if m in sys.modules))"
    )
    saida = subprocess.run([sys.executable, '-c', codigo], capture_output=True, text=True, check=True)
    assert saida.stdout.strip() == '[]'


def test_buscar_trechos_pula_trecho_de_nota_que_sumiu(ctx: ferramentas.Contexto, monkeypatch: pytest.MonkeyPatch) -> None:
    # Vetor antigo ou reindexação no meio: o trecho aponta para uma nota que não está mais no banco.
    original = ferramentas.get_notes_by_id

    def sem_vento(connection, ids):
        notas = original(connection, ids)
        return {k: v for k, v in notas.items() if not v.source_path.as_posix().endswith('vento.md')}

    monkeypatch.setattr(ferramentas, 'get_notes_by_id', sem_vento)
    resposta = ferramentas.buscar_trechos(ctx, 'vento', top_k=3)
    assert all(not t['caminho'].endswith('vento.md') for t in resposta['trechos'])
    assert [t['posicao'] for t in resposta['trechos']] == list(range(1, len(resposta['trechos']) + 1))


# --- frescor, cache, achar_codigo, ja_existe, feedback, relatório --------------------------------------------------

CODIGO = {
    '_codigo/game/audio/footstep_player.gd.md': catalogo.descrever(
        'game/audio/footstep_player.gd',
        'class_name FootstepPlayer\nextends Node3D\n\n## Toca o som de passo conforme o piso sob o jogador.\n'
        '## Segunda linha.\nsignal stepped\nfunc play_step(surface):\n\tpass\nfunc _private():\n\tpass\n',
    ),
    '_codigo/game/ui/wrist_clock.gd.md': catalogo.descrever(
        'game/ui/wrist_clock.gd', 'class_name WristClock\n\n' + '## ' + 'relógio de pulso do personagem ' * 8 + '\nfunc tick():\n\tpass\n'
    ),
    '_codigo/scripts/make_rug.py.md': catalogo.descrever_python(
        'scripts/make_rug.py', '"""Gera o modelo do tapete de lã da sala."""\n\ndef build_rug():\n    pass\n\nclass Rug:\n    pass\n'
    ),
}


@pytest.fixture
def ctx_codigo(ctx: ferramentas.Contexto) -> ferramentas.Contexto:
    for relativo, texto in CODIGO.items():
        _indexar_nota(ctx, relativo, texto)
    return ctx


def _marcar(arquivo: Path, idade_horas: float) -> None:
    alvo = time.time() - idade_horas * 3600
    os.utime(arquivo, (alvo, alvo))


def test_indice_frescor_com_aviso_e_sem_arquivo(ctx: ferramentas.Contexto) -> None:
    sem = ferramentas.indice(ctx)
    assert sem['indexado_em'] is None and sem['idade_horas'] is None and 'sem registro' in sem['aviso']
    arquivo = ctx.settings.data_dir / ferramentas.ARQUIVO_INDEXACAO
    arquivo.write_text('{}', encoding='utf-8')
    _marcar(arquivo, 0.2)
    novo = ferramentas.indice(ctx)
    assert novo['idade_horas'] == 0.2 and 'aviso' not in novo and novo['indexado_em'].endswith('+00:00')
    _marcar(arquivo, 5)
    velho = ferramentas.indice(ctx)
    assert velho['idade_horas'] == 5.0 and 'índice com 5.0 h' in velho['aviso']
    assert ferramentas.buscar_trechos(ctx, 'vento')['indice']['aviso'] == velho['aviso']
    _marcar(arquivo, -2)  # relógio adiantado: nunca idade negativa
    assert ferramentas.indice(ctx)['idade_horas'] == 0.0


def test_chunk_ids_em_cache_ate_o_banco_mudar(ctx: ferramentas.Contexto, monkeypatch: pytest.MonkeyPatch) -> None:
    ferramentas._CHUNKS.clear()
    chamadas: list[int] = []
    original = ferramentas.list_chunk_ids
    monkeypatch.setattr(ferramentas, 'list_chunk_ids', lambda c: chamadas.append(1) or original(c))
    ferramentas.buscar_trechos(ctx, 'vento')
    ferramentas.buscar_trechos(ctx, 'gente')
    assert chamadas == [1]
    _indexar_nota(ctx, 'docs/novo.md', '# Novo\n\nGuarda-chuva azul de quarto.')
    assert 'docs/novo.md' in [t['caminho'] for t in ferramentas.buscar_trechos(ctx, 'guarda-chuva azul')['trechos']]
    assert chamadas == [1, 1]
    # banco inexistente: sem cache, sem quebrar o stat
    sem_banco = replace(ctx, settings=ctx.settings.model_copy(update={'sqlite_path': ctx.settings.sqlite_path.parent / 'x' / 'y.db'}))
    (ctx.settings.sqlite_path.parent / 'x').mkdir()
    connection = init_sqlite(ctx.settings.sqlite_path)
    (ctx.settings.sqlite_path.parent / 'x' / 'y.db').unlink(missing_ok=True)
    assert ferramentas._chunk_ids(sem_banco, connection)
    connection.close()


def test_achar_codigo_devolve_ficha_curta(ctx_codigo: ferramentas.Contexto) -> None:
    resposta = ferramentas.achar_codigo(ctx_codigo, 'som de passo conforme o piso', limite=3)
    primeiro = resposta['codigo'][0]
    assert primeiro['caminho'] == 'game/audio/footstep_player.gd'
    assert primeiro['nome'] == 'FootstepPlayer' and primeiro['estende'] == 'Node3D'
    assert primeiro['funcoes'] == ['play_step'] and primeiro['sinais'] == ['stepped']
    assert primeiro['resumo'].startswith('Toca o som de passo')
    assert 'indice' in resposta and isinstance(primeiro['score'], float)
    assert all(not i['caminho'].startswith('_codigo') and not i['caminho'].endswith('.md') for i in resposta['codigo'])
    relogio = ferramentas.achar_codigo(ctx_codigo, 'relógio de pulso', tipo='gd')['codigo'][0]
    assert relogio['caminho'] == 'game/ui/wrist_clock.gd' and relogio['resumo'].endswith('…')
    assert 'estende' not in relogio
    [evento] = [e for e in registro.ler(ctx_codigo.registro) if e.get('ferramenta') == 'achar_codigo' and 'pulso' in e['consulta']]
    assert evento['caminhos'][0] == 'game/ui/wrist_clock.gd'


def test_achar_codigo_filtra_tipo_e_lista_python(ctx_codigo: ferramentas.Contexto) -> None:
    py = ferramentas.achar_codigo(ctx_codigo, 'tapete de lã modelo', tipo='py')['codigo']
    assert [i['caminho'] for i in py] == ['scripts/make_rug.py']
    assert py[0]['funcoes'] == ['build_rug'] and py[0]['classes'] == ['Rug']
    gd = ferramentas.achar_codigo(ctx_codigo, 'tapete de lã modelo', tipo='gd')['codigo']
    assert all(i['caminho'].endswith('.gd') for i in gd)


def test_achar_codigo_valida_entrada(ctx_codigo: ferramentas.Contexto) -> None:
    with pytest.raises(ValueError, match='consulta vazia'):
        ferramentas.achar_codigo(ctx_codigo, ' ')
    with pytest.raises(ValueError, match='tipo deve ser'):
        ferramentas.achar_codigo(ctx_codigo, 'passo', tipo='cs')
    with pytest.raises(ValueError, match='ESCOLIO_MCP_RAIZ'):
        ferramentas.achar_codigo(replace(ctx_codigo, raiz=None), 'passo')
    assert ferramentas.achar_codigo(ctx_codigo, 'passo', limite=0)['codigo']


def test_veredito_por_limiar() -> None:
    assert ferramentas._veredito(None, True) == 'nenhum'
    assert ferramentas._veredito(0.014, True) == 'nenhum'
    assert ferramentas._veredito(ferramentas.LIMIAR_TALVEZ, True) == 'talvez'
    assert ferramentas._veredito(ferramentas.LIMIAR_PROVAVEL, True) == 'provavel'
    assert ferramentas._veredito(0.3, False) == 'nenhum'
    assert ferramentas._veredito(2.0, False) == 'talvez'


def test_ja_existe_mistura_codigo_e_docs(ctx_codigo: ferramentas.Contexto) -> None:
    resposta = ferramentas.ja_existe(ctx_codigo, 'som de passo conforme o piso')
    candidatos = resposta['candidatos']
    assert 1 <= len(candidatos) <= ferramentas.CANDIDATOS_JA_EXISTE
    assert candidatos[0]['caminho'] == 'game/audio/footstep_player.gd' and candidatos[0]['origem'] == 'codigo'
    assert resposta['veredito'] in {'provavel', 'talvez'}
    scores = [c['score'] for c in candidatos]
    assert scores == sorted(scores, reverse=True)
    docs = ferramentas.ja_existe(ctx_codigo, 'vento brisa direção')['candidatos']
    assert any(c['origem'] == 'doc' and c['caminho'] == 'docs/vento.md' for c in docs)
    assert len({c['caminho'] for c in docs}) == len(docs)
    with pytest.raises(ValueError, match='descrição vazia'):
        ferramentas.ja_existe(ctx_codigo, '')


class FakeReavaliador:
    model_name = 'fake-rerank'

    def __init__(self, pontos: dict[str, float], falha: bool = False) -> None:
        self.pontos = pontos
        self.falha = falha
        self.chamadas: list[tuple[str, list[str]]] = []

    def score(self, query: str, passages: list[str]) -> list[float]:
        self.chamadas.append((query, passages))
        if self.falha:
            raise RuntimeError('modelo indisponível')
        return [next((v for k, v in self.pontos.items() if k in texto), 0.0) for texto in passages]


def test_veredito_por_relevancia() -> None:
    assert ferramentas._veredito_relevancia(None) == 'nenhum'
    assert ferramentas._veredito_relevancia(0.002) == 'nenhum'
    assert ferramentas._veredito_relevancia(ferramentas.LIMIAR_RELEVANCIA_TALVEZ) == 'talvez'
    assert ferramentas._veredito_relevancia(0.029) == 'talvez'
    assert ferramentas._veredito_relevancia(ferramentas.LIMIAR_RELEVANCIA_PROVAVEL) == 'provavel'


def test_ja_existe_reavaliador_reordena_e_da_o_veredito(ctx_codigo: ferramentas.Contexto) -> None:
    consulta = 'relógio de pulso do personagem e som de passo conforme o piso'
    sem = ferramentas.ja_existe(ctx_codigo, consulta)
    caminhos = [c['caminho'] for c in sem['candidatos']]
    assert len(caminhos) >= 2 and 'relevancia' not in sem['candidatos'][0]
    ultimo = sem['candidatos'][-1]['caminho']
    marca = {'game/audio/footstep_player.gd': 'FootstepPlayer', 'game/ui/wrist_clock.gd': 'WristClock'}.get(ultimo)
    # o reavaliador gosta só do último do RRF: ele sobe para o 1º lugar e dá o veredito
    pontos = {marca: 0.9} if marca else {ultimo.split('/')[-1].removesuffix('.md').title(): 0.9}
    reavaliador = FakeReavaliador(pontos)
    com = ferramentas.ja_existe(replace(ctx_codigo, reavaliador=reavaliador), consulta)
    enviada, textos = reavaliador.chamadas[0]
    assert enviada == consulta
    assert len(textos) <= ferramentas.POOL_JA_EXISTE and all(len(t) <= ferramentas.TEXTO_REAVALIACAO for t in textos)
    assert com['candidatos'][0]['caminho'] == ultimo and com['candidatos'][0]['relevancia'] == 0.9
    assert com['veredito'] == 'provavel'
    assert all('relevancia' in c for c in com['candidatos'])
    # nada parecido para o reavaliador: nenhum, mesmo com o RRF alto
    mudo = ferramentas.ja_existe(replace(ctx_codigo, reavaliador=FakeReavaliador({})), consulta)
    assert mudo['veredito'] == 'nenhum' and {c['relevancia'] for c in mudo['candidatos']} == {0.0}
    # reavaliador que falha: volta ao veredito pelo RRF, sem relevância
    quebrado = ferramentas.ja_existe(replace(ctx_codigo, reavaliador=FakeReavaliador({}, falha=True)), consulta)
    assert quebrado['veredito'] == sem['veredito'] and 'relevancia' not in quebrado['candidatos'][0]
    # sem candidatos: não chama o reavaliador
    vazio = FakeReavaliador({})
    lexical = ferramentas.Contexto(settings=ctx_codigo.settings, registro=ctx_codigo.registro, reavaliador=vazio)
    assert ferramentas.ja_existe(lexical, 'zzzxyz qqqwww')['veredito'] == 'nenhum' and vazio.chamadas == []


def test_ja_existe_sem_raiz_e_sem_resultado(ctx_codigo: ferramentas.Contexto) -> None:
    lexical = ferramentas.Contexto(settings=ctx_codigo.settings, registro=ctx_codigo.registro)
    nada = ferramentas.ja_existe(lexical, 'zzzxyz qqqwww')
    assert nada == {**nada, 'veredito': 'nenhum', 'candidatos': []}
    achou = ferramentas.ja_existe(lexical, 'esqueleto UAL')
    assert achou['veredito'] == 'talvez' and achou['candidatos'][0]['origem'] == 'doc'


def test_ja_existe_ignora_trecho_de_nota_que_sumiu(ctx_codigo: ferramentas.Contexto, monkeypatch: pytest.MonkeyPatch) -> None:
    original = ferramentas.get_notes_by_id
    monkeypatch.setattr(ferramentas, 'get_notes_by_id', lambda c, ids: {k: v for k, v in original(c, ids).items() if 'vento' not in k})
    assert all(c['caminho'] != 'docs/vento.md' for c in ferramentas.ja_existe(ctx_codigo, 'vento brisa')['candidatos'])


def test_feedback_da_busca_anterior_vira_evento(ctx_codigo: ferramentas.Contexto) -> None:
    primeira = ferramentas.buscar_trechos(ctx_codigo, 'vento')
    ferramentas.buscar_trechos(ctx_codigo, 'gente', busca_anterior_id=primeira['busca_id'], busca_anterior_util=True)
    ferramentas.achar_codigo(ctx_codigo, 'passo', busca_anterior_id=primeira['busca_id'], busca_anterior_util=False)
    ferramentas.ja_existe(ctx_codigo, 'passo', busca_anterior_id='inexistente', busca_anterior_util=True)
    ferramentas.ja_existe(ctx_codigo, 'passo', busca_anterior_id=primeira['busca_id'])  # sem util: nada
    ferramentas.ja_existe(ctx_codigo, 'passo', busca_anterior_util=True)  # sem id: nada
    feedbacks = [(e['busca_id'], e['util']) for e in registro.ler(ctx_codigo.registro) if e['tipo'] == 'feedback']
    assert feedbacks == [(primeira['busca_id'], True), (primeira['busca_id'], False)]


def test_ler_nota_com_busca_id_registra_implicito(ctx: ferramentas.Contexto) -> None:
    busca = ferramentas.buscar_trechos(ctx, 'vento brisa')
    note_id = busca['trechos'][0]['note_id']
    ferramentas.ler_nota(ctx, note_id)
    assert not [e for e in registro.ler(ctx.registro) if e['tipo'] == 'implicito']
    ferramentas.ler_nota(ctx, note_id, busca_id=busca['busca_id'])
    [implicito] = [e for e in registro.ler(ctx.registro) if e['tipo'] == 'implicito']
    assert implicito['busca_id'] == busca['busca_id'] and implicito['note_id'] == note_id


def test_relatorio_resume_acertos_e_consultas_sem_leitura(tmp_path: Path) -> None:
    uso = tmp_path / 'uso.jsonl'
    assert registro.relatorio(uso)['buscas'] == 0
    for busca_id, consulta, notas, extra in (
        ('a', 'Cavalo  do jogo', ['n1'], {}),
        ('b', 'cavalo do jogo', ['n1'], {'ferramenta': 'ja_existe'}),
        ('c', 'vento', ['n2'], {'ferramenta': 'achar_codigo'}),
        ('d', 'chuva', ['n3'], {}),
        ('e', 'sem nada', [], {}),
        ('f', 'luz', ['n4'], {}),
        ('g', 'som', ['n5'], {}),
        ('h', 'mesa', ['n6'], {}),
    ):
        _evento(uso, tipo='busca', busca_id=busca_id, consulta=consulta, note_ids=notas, **extra)
    _evento(uso, tipo='implicito', busca_id='c', note_id='n2')
    _evento(uso, tipo='leitura', busca_id='c', note_id='n2')
    _evento(uso, tipo='leitura', busca_id=None, note_id='n9')
    _evento(uso, tipo='avaliacao', busca_id='d', resultado='certo')
    _evento(uso, tipo='avaliacao', busca_id='e', resultado='errado')
    _evento(uso, tipo='feedback', busca_id='f', util=True)
    _evento(uso, tipo='feedback', busca_id='g', util=False)
    _evento(uso, tipo='implicito', busca_id='d', note_id='n3')
    r = registro.relatorio(uso)
    assert r['buscas'] == 8
    assert r['por_ferramenta'] == {'buscar_trechos': 6, 'ja_existe': 1, 'achar_codigo': 1}
    assert r['avaliacoes_explicitas'] == {'total': 2, 'acertos': 1, 'erros': 1}
    assert r['feedback_proxima_busca'] == {'util': 1, 'inutil': 1}
    assert r['acertos_implicitos'] == 1  # 'c' (o 'd' já foi avaliado)
    assert r['buscas_com_alguma_confirmacao'] == 3  # c, d, f
    assert r['consultas_sem_leitura'] == [
        {'consulta': 'cavalo do jogo', 'vezes': 2},
        {'consulta': 'mesa', 'vezes': 1},
        {'consulta': 'som', 'vezes': 1},
    ]


def test_cli_relatorio(tmp_path: Path) -> None:
    uso = tmp_path / 'uso.jsonl'
    _evento(uso, tipo='busca', busca_id='a', consulta='x', note_ids=['n'])
    saida = CliRunner().invoke(app, ['mcp', 'relatorio', '--registro', str(uso)])
    assert saida.exit_code == 0
    assert json.loads(saida.output)['consultas_sem_leitura'] == [{'consulta': 'x', 'vezes': 1}]


def test_servidor_chama_as_novas_ferramentas(ctx_codigo: ferramentas.Contexto) -> None:
    mcp = servidor.criar_servidor(ctx_codigo)
    descricoes = {t.name: t.description for t in asyncio.run(mcp.list_tools())}
    assert 'ANTES de criar' in descricoes['ja_existe']

    async def fluxo() -> tuple[dict, dict, dict]:
        codigo = _estruturado(await mcp.call_tool('achar_codigo', {'consulta': 'som de passo', 'tipo': 'gd'}))
        existe = _estruturado(
            await mcp.call_tool('ja_existe', {'descricao': 'som de passo', 'busca_anterior_id': codigo['busca_id'], 'busca_anterior_util': True})
        )
        busca = _estruturado(
            await mcp.call_tool('buscar_trechos', {'consulta': 'vento', 'busca_anterior_id': existe['busca_id'], 'busca_anterior_util': False})
        )
        return codigo, existe, busca

    codigo, existe, busca = asyncio.run(fluxo())
    assert codigo['codigo'][0]['caminho'] == 'game/audio/footstep_player.gd'
    assert existe['candidatos'] and busca['trechos']
    assert len([e for e in registro.ler(ctx_codigo.registro) if e['tipo'] == 'feedback']) == 2


def test_resumo_de_nota_sem_comentario() -> None:
    assert ferramentas._resumo_codigo('# A\n\nClasse GDScript em `a.gd`.\n\nFunções públicas: `f()`.\n') == ''
