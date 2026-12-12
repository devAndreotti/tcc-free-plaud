"""Mede o `ja_existe` do servidor MCP contra os rótulos de `casos.json`.

Uso (com as variáveis ESCOLIO_* e ESCOLIO_MCP_* do servidor implantado no ambiente; escreve o uso num registro à
parte para não sujar o de produção):

    ESCOLIO_MCP_REGISTRO=/tmp/ja-existe-uso.jsonl python data/datasets/ja_existe_memory_apartment/medir.py

Sobe UM processo `python -m escolio.mcp` por stdio e reaproveita para todas as consultas. Imprime a matriz
veredito x rótulo, a precisão de "provavel", o recall@1/3/5 (algum `caminhos_esperados` entre os k primeiros candidatos), a latência por chamada e a
distribuição do score por rótulo. Os rótulos valem para o repositório do jogo no commit indicado no README.
"""

from __future__ import annotations

import json
import statistics
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

CASOS = Path(__file__).with_name('casos.json')
ROTULOS = ('existe', 'parcial', 'nao_existe')
VEREDITOS = ('provavel', 'talvez', 'nenhum')


def matriz(amostras: list[dict], vereditos: list[str]) -> dict[tuple[str, str], int]:
    return dict(Counter((a['rotulo'], v) for a, v in zip(amostras, vereditos, strict=True)))


def recall_em_k(amostras: list[dict], candidatos: list[list[str]], k: int = 3) -> tuple[int, int]:
    """(acertos, total) entre as amostras que têm algo a reaproveitar (existe ou parcial)."""
    com_resposta = [(a, c) for a, c in zip(amostras, candidatos, strict=True) if a['rotulo'] != 'nao_existe']
    acertos = sum(1 for a, c in com_resposta if set(a['caminhos_esperados']) & set(c[:k]))
    return acertos, len(com_resposta)


def precisao(amostras: list[dict], vereditos: list[str], veredito: str = 'provavel') -> tuple[int, int, int]:
    """(existe, existe ou parcial, total) entre as amostras que receberam `veredito`."""
    dados = [a['rotulo'] for a, v in zip(amostras, vereditos, strict=True) if v == veredito]
    return dados.count('existe'), sum(1 for r in dados if r != 'nao_existe'), len(dados)


def scores_por_rotulo(amostras: list[dict], scores: list[float]) -> dict[str, tuple[float, float, float]]:
    saida = {}
    for rotulo in ROTULOS:
        valores = sorted(s for a, s in zip(amostras, scores, strict=True) if a['rotulo'] == rotulo)
        if valores:
            saida[rotulo] = (valores[0], statistics.median(valores), valores[-1])
    return saida


def resumo_latencia(segundos: list[float]) -> tuple[float, float, float]:
    """(média, mediana, máximo) em segundos."""
    return statistics.fmean(segundos), statistics.median(segundos), max(segundos)


def tabela_limiar(amostras: list[dict], candidatos: list[list[str]], valores: list[float], limiares: list[float]) -> list[dict]:
    """Por limiar sobre `valores` (relevância do 1º candidato): quantos ficam acima, quantos têm o 1º certo e quantos `nao_existe`."""
    linhas = []
    for limiar in limiares:
        acima = [i for i, v in enumerate(valores) if v >= limiar]
        linhas.append(
            {
                'limiar': limiar,
                'acima': len(acima),
                'primeiro_certo': sum(1 for i in acima if candidatos[i][:1] and candidatos[i][0] in amostras[i]['caminhos_esperados']),
                'nao_existe_acima': sum(1 for i in acima if amostras[i]['rotulo'] == 'nao_existe'),
                'abaixo': len(valores) - len(acima),
                'nao_existe_abaixo': sum(1 for i, v in enumerate(valores) if v < limiar and amostras[i]['rotulo'] == 'nao_existe'),
            }
        )
    return linhas


class Servidor:
    def __init__(self) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, '-m', 'escolio.mcp'],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
        self.proximo = 0
        self.chamar('initialize', {'protocolVersion': '2024-11-05', 'capabilities': {}, 'clientInfo': {'name': 'medir', 'version': '0'}})
        self._enviar({'jsonrpc': '2.0', 'method': 'notifications/initialized'})

    def _enviar(self, mensagem: dict) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(mensagem) + '\n')
        self.proc.stdin.flush()

    def chamar(self, metodo: str, params: dict) -> dict:
        assert self.proc.stdout is not None
        self.proximo += 1
        self._enviar({'jsonrpc': '2.0', 'id': self.proximo, 'method': metodo, 'params': params})
        while True:
            linha = self.proc.stdout.readline()
            if not linha:
                raise SystemExit('servidor MCP encerrou')
            resposta = json.loads(linha)
            if resposta.get('id') == self.proximo:
                return resposta['result']

    def ja_existe(self, descricao: str) -> dict:
        resultado = self.chamar('tools/call', {'name': 'ja_existe', 'arguments': {'descricao': descricao}})
        return resultado.get('structuredContent') or json.loads(resultado['content'][0]['text'])

    def fechar(self) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.close()
        self.proc.wait(timeout=20)


def main() -> None:
    amostras = json.loads(CASOS.read_text(encoding='utf-8'))['samples']
    servidor = Servidor()
    respostas, tempos = [], []
    try:
        for a in amostras:
            inicio = time.perf_counter()
            respostas.append(servidor.ja_existe(a['question']))
            tempos.append(time.perf_counter() - inicio)
    finally:
        servidor.fechar()
    vereditos = [r['veredito'] for r in respostas]
    candidatos = [[c['caminho'] for c in r['candidatos']] for r in respostas]
    scores = [r['candidatos'][0]['score'] if r['candidatos'] else 0.0 for r in respostas]
    tabela = matriz(amostras, vereditos)
    print('rotulo        ' + ''.join(f'{v:>10}' for v in VEREDITOS))
    for rotulo in ROTULOS:
        print(f'{rotulo:<14}' + ''.join(f'{tabela.get((rotulo, v), 0):>10}' for v in VEREDITOS))
    exatos, uteis, total = precisao(amostras, vereditos)
    print(f'precisao de provavel: existe {exatos}/{total}; existe ou parcial {uteis}/{total}')
    for k in (1, 3, 5):
        acertos, com_resposta = recall_em_k(amostras, candidatos, k)
        print(f'recall@{k}: {acertos}/{com_resposta}')
    media, mediana, maximo = resumo_latencia(tempos)
    print(f'latencia por chamada: media {media:.2f} s, mediana {mediana:.2f} s, max {maximo:.2f} s (1a chamada carrega os modelos)')
    for rotulo, (menor, mediana, maior) in scores_por_rotulo(amostras, scores).items():
        print(f'score do 1o candidato, {rotulo}: min {menor:.4f} mediana {mediana:.4f} max {maior:.4f}')
    if all('relevancia' in r['candidatos'][0] for r in respostas if r['candidatos']):
        relevancias = [r['candidatos'][0]['relevancia'] for r in respostas]
        print('relevancia do 1o candidato (limiar: acima / 1o certo / nao_existe acima | abaixo / nao_existe abaixo)')
        for linha in tabela_limiar(amostras, candidatos, relevancias, [0.001, 0.003, 0.01, 0.03, 0.1, 0.2]):
            print(f"  >= {linha['limiar']:<6} {linha['acima']:>3} / {linha['primeiro_certo']:>3} / {linha['nao_existe_acima']} | {linha['abaixo']:>3} / {linha['nao_existe_abaixo']}")


if __name__ == '__main__':
    main()
