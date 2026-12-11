"""Registro de uso do servidor MCP: cada busca, leitura e avaliação vira uma linha JSON.

As avaliações que os agentes fazem (`avaliar_busca`) viram um dataset no formato do benchmark
(`BenchmarkDataset`): perguntas reais, com a nota certa marcada por quem usou.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from escolio.benchmark.datasets import BenchmarkDataset, BenchmarkSample

RESULTADOS = ('certo', 'parcial', 'errado', 'nao_existe')


def registrar(caminho: Path, evento: dict) -> None:
    caminho.parent.mkdir(parents=True, exist_ok=True)
    linha = {'ts': datetime.now(UTC).isoformat(timespec='seconds'), **evento}
    with caminho.open('a', encoding='utf-8') as arquivo:
        arquivo.write(json.dumps(linha, ensure_ascii=False) + '\n')


def ler(caminho: Path) -> list[dict]:
    if not caminho.exists():
        return []
    return [json.loads(linha) for linha in caminho.read_text(encoding='utf-8').splitlines() if linha.strip()]


def buscas_por_id(eventos: list[dict]) -> dict[str, dict]:
    return {e['busca_id']: e for e in eventos if e.get('tipo') == 'busca'}


def avaliacoes_finais(eventos: list[dict]) -> dict[str, dict]:
    """A última avaliação de cada busca vale (o agente pode corrigir a primeira)."""
    return {e['busca_id']: e for e in eventos if e.get('tipo') == 'avaliacao'}


def _nota_esperada(busca: dict, avaliacao: dict) -> str | None:
    if avaliacao['resultado'] == 'nao_existe':
        return None
    if avaliacao.get('note_id_certo'):
        return avaliacao['note_id_certo']
    # "certo" sem nota informada: a primeira da lista era a certa.
    notas = busca.get('note_ids') or [None]
    return notas[0] if avaliacao['resultado'] == 'certo' else None


def exportar_dataset(caminho: Path, nome: str = 'uso_real_mcp') -> BenchmarkDataset:
    eventos = ler(caminho)
    buscas = buscas_por_id(eventos)
    amostras: list[BenchmarkSample] = []
    for busca_id, avaliacao in avaliacoes_finais(eventos).items():
        busca = buscas.get(busca_id)
        esperado = _nota_esperada(busca, avaliacao) if busca else None
        negativa = avaliacao['resultado'] == 'nao_existe'
        if busca is None or (esperado is None and not negativa):
            continue  # "errado" sem dizer qual era a certa não serve de gabarito
        amostras.append(
            BenchmarkSample(
                sample_id=f'mcp-{busca_id}',
                question=busca['consulta'],
                expected_note_id=esperado,
                expected_terms=[avaliacao['trecho_certo']] if avaliacao.get('trecho_certo') else [],
                category='negativa' if negativa else 'direta',
            )
        )
    return BenchmarkDataset(dataset_name=nome, samples=amostras)


def resumo(caminho: Path) -> dict:
    """Quanto a busca acertou no uso real: a nota certa veio em 1º? entre os devolvidos?"""
    eventos = ler(caminho)
    buscas = buscas_por_id(eventos)
    avaliacoes = avaliacoes_finais(eventos)
    contagem = {resultado: 0 for resultado in RESULTADOS}
    com_gabarito = acerto_1 = acerto_n = 0
    for busca_id, avaliacao in avaliacoes.items():
        contagem[avaliacao['resultado']] += 1
        busca = buscas.get(busca_id)
        esperado = _nota_esperada(busca, avaliacao) if busca else None
        if esperado is None:
            continue
        notas = busca['note_ids']
        com_gabarito += 1
        acerto_1 += notas[:1] == [esperado]
        acerto_n += esperado in notas
    return {
        'buscas': len(buscas),
        'leituras': sum(1 for e in eventos if e.get('tipo') == 'leitura'),
        'avaliadas': len(avaliacoes),
        'por_resultado': contagem,
        # Taxa honesta: toda busca que existia resposta conta, inclusive "errado" sem dizer qual era a certa.
        'taxa_certo': round(contagem['certo'] / respondiveis, 3) if (respondiveis := len(avaliacoes) - contagem['nao_existe']) else None,
        'com_gabarito': com_gabarito,
        'acerto_top1': round(acerto_1 / com_gabarito, 3) if com_gabarito else None,
        'acerto_devolvidos': round(acerto_n / com_gabarito, 3) if com_gabarito else None,
    }


TOP_SEM_LEITURA = 10


def relatorio(caminho: Path) -> dict:
    """O que o uso diz sobre a busca: acertos explícitos e implícitos e as consultas que ninguém leu depois."""
    eventos = ler(caminho)
    buscas = buscas_por_id(eventos)
    por_ferramenta: dict[str, int] = {}
    for busca in buscas.values():
        nome = busca.get('ferramenta', 'buscar_trechos')
        por_ferramenta[nome] = por_ferramenta.get(nome, 0) + 1
    explicitas = avaliacoes_finais(eventos)
    # O último feedback de cada busca vale, como nas avaliações.
    feedback = {e['busca_id']: e['util'] for e in eventos if e.get('tipo') == 'feedback'}
    implicitas = {e['busca_id'] for e in eventos if e.get('tipo') == 'implicito'}
    lidas = {e['busca_id'] for e in eventos if e.get('tipo') == 'leitura' and e.get('busca_id')}
    acerto_explicito = {b for b, a in explicitas.items() if a['resultado'] in ('certo', 'parcial')}
    util = {b for b, ok in feedback.items() if ok}
    sem_leitura: dict[str, int] = {}
    for busca_id, busca in buscas.items():
        if busca_id in lidas | implicitas | acerto_explicito | util or not busca.get('note_ids'):
            continue
        consulta = ' '.join(busca['consulta'].lower().split())
        sem_leitura[consulta] = sem_leitura.get(consulta, 0) + 1
    ordenadas = sorted(sem_leitura.items(), key=lambda par: (-par[1], par[0]))[:TOP_SEM_LEITURA]
    return {
        'buscas': len(buscas),
        'por_ferramenta': por_ferramenta,
        'avaliacoes_explicitas': {
            'total': len(explicitas),
            'acertos': len(acerto_explicito),
            'erros': sum(1 for a in explicitas.values() if a['resultado'] == 'errado'),
        },
        'feedback_proxima_busca': {'util': len(util), 'inutil': len(feedback) - len(util)},
        'acertos_implicitos': len(implicitas - set(explicitas)),
        'buscas_com_alguma_confirmacao': len(set(buscas) & (lidas | implicitas | acerto_explicito | util)),
        'consultas_sem_leitura': [{'consulta': c, 'vezes': n} for c, n in ordenadas],
    }
