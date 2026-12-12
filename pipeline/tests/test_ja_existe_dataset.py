import importlib.util
import sys
from pathlib import Path

from escolio.benchmark.datasets import load_benchmark_dataset

REPO_ROOT = Path(__file__).resolve().parents[2]
DATASET_DIR = REPO_ROOT / 'data' / 'datasets' / 'ja_existe_memory_apartment'
CASOS = DATASET_DIR / 'casos.json'

CATEGORIA = {'existe': 'direta', 'parcial': 'inferida', 'nao_existe': 'negativa'}


def _medir():
    spec = importlib.util.spec_from_file_location('medir_ja_existe', DATASET_DIR / 'medir.py')
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules['medir_ja_existe'] = module
    spec.loader.exec_module(module)
    return module


def _amostras() -> list[dict]:
    import json

    return json.loads(CASOS.read_text(encoding='utf-8'))['samples']


def test_dataset_carrega_como_benchmark_e_tem_ids_unicos() -> None:
    dataset = load_benchmark_dataset(CASOS)
    ids = [sample.sample_id for sample in dataset.samples]
    assert len(ids) == len(set(ids)) == 61
    assert all(sample.question.strip() for sample in dataset.samples)


def test_rotulos_coerentes_com_categoria_e_caminhos() -> None:
    for amostra in _amostras():
        rotulo = amostra['rotulo']
        assert rotulo in CATEGORIA, amostra['sample_id']
        assert amostra['category'] == CATEGORIA[rotulo], amostra['sample_id']
        assert amostra['evidencia'].strip(), amostra['sample_id']
        esperados = amostra['caminhos_esperados']
        if rotulo == 'nao_existe':
            assert esperados == [] and amostra['expected_ref'] is None, amostra['sample_id']
        else:
            assert esperados and amostra['expected_ref'] == esperados[0], amostra['sample_id']
            assert len(esperados) == len(set(esperados)), amostra['sample_id']
            assert all(not caminho.startswith('/') for caminho in esperados), amostra['sample_id']


def test_observado_tem_ate_tres_candidatos_com_score_e_veredito_valido() -> None:
    for amostra in _amostras():
        observado = amostra['observado']
        assert observado['veredito'] in {'provavel', 'talvez', 'nenhum'}
        assert 1 <= len(observado['candidatos']) <= 3
        assert len(observado['scores']) == len(observado['candidatos'])
        assert observado['score'] == observado['scores'][0]


def test_numeros_da_primeira_medicao_batem_com_o_dataset() -> None:
    medir = _medir()
    amostras = _amostras()
    vereditos = [a['observado']['veredito'] for a in amostras]
    candidatos = [a['observado']['candidatos'] for a in amostras]
    assert medir.matriz(amostras, vereditos) == {('existe', 'provavel'): 34, ('parcial', 'provavel'): 22, ('nao_existe', 'provavel'): 5}
    assert medir.recall_em_k(amostras, candidatos) == (40, 56)
    assert medir.precisao(amostras, vereditos) == (34, 56, 61)
    assert medir.precisao(amostras, vereditos, 'talvez') == (0, 0, 0)
    scores = medir.scores_por_rotulo(amostras, [a['observado']['score'] for a in amostras])
    assert set(scores) == {'existe', 'parcial', 'nao_existe'}
    assert scores['nao_existe'][0] == 0.0346 and scores['nao_existe'][2] == 0.041


def test_medidores_em_casos_pequenos() -> None:
    medir = _medir()
    amostras = [
        {'rotulo': 'existe', 'caminhos_esperados': ['a.gd']},
        {'rotulo': 'parcial', 'caminhos_esperados': ['b.gd']},
        {'rotulo': 'nao_existe', 'caminhos_esperados': []},
    ]
    assert medir.recall_em_k(amostras, [['x', 'a.gd'], ['x', 'y', 'z', 'b.gd'], ['q']], k=3) == (1, 2)
    assert medir.recall_em_k(amostras, [['x', 'a.gd'], ['b.gd'], ['q']], k=1) == (1, 2)
    assert medir.precisao(amostras, ['provavel', 'talvez', 'provavel']) == (1, 1, 2)


def test_latencia_e_tabela_de_limiar() -> None:
    medir = _medir()
    assert medir.resumo_latencia([1.0, 2.0, 6.0]) == (3.0, 2.0, 6.0)
    amostras = [
        {'rotulo': 'existe', 'caminhos_esperados': ['a.gd']},
        {'rotulo': 'parcial', 'caminhos_esperados': ['b.gd']},
        {'rotulo': 'nao_existe', 'caminhos_esperados': []},
        {'rotulo': 'nao_existe', 'caminhos_esperados': []},
    ]
    candidatos = [['a.gd'], ['x'], ['q'], []]
    linhas = medir.tabela_limiar(amostras, candidatos, [0.5, 0.2, 0.04, 0.0], [0.1, 0.3])
    assert linhas[0] == {'limiar': 0.1, 'acima': 2, 'primeiro_certo': 1, 'nao_existe_acima': 0, 'abaixo': 2, 'nao_existe_abaixo': 2}
    assert linhas[1]['acima'] == 1 and linhas[1]['abaixo'] == 3
