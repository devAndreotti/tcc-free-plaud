"""Escolhe o que de um repositório vale indexar para o MCP: os docs e só as specs vivas.

Spec velha no índice é pior que spec nenhuma: o agente acha, confia e age sobre algo que mudou. Uma pasta-unidade
(ex.: cada `specs/<nome>`) entra se teve trabalho real nos últimos `dias`, ou se tem tarefa aberta e trabalho real nos
últimos `dias_abertas`. "Trabalho real" ignora commits em massa (mais de `massa` arquivos: mudança de pasta,
arquivamento de evidência), que fariam tudo parecer recente. Uma spec que se declara encerrada ou substituída sai.

O resultado é uma vista: uma pasta com cópias dos arquivos escolhidos, nos mesmos caminhos relativos. Indexar a vista
(em vez do repositório) faz o que saiu da seleção sair também do índice.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

ENCERRADA = re.compile(
    r'(?im)^[\s>*_-]*(?:status|estado)[\s*_]*:[\s*_`]*(?:encerrad|obsolet|substitu|cancelad|abandonad|arquivad|superseded|deprecated)'
)
TAREFA_ABERTA = re.compile(r'^\s*- \[ \]', re.MULTILINE)


def padrao_para_regex(padrao: str) -> re.Pattern[str]:
    """Glob com `**` (qualquer profundidade) e `*` (dentro de uma pasta)."""
    partes = re.split(r'(\*\*/|\*\*|\*|\?)', padrao)
    traduzido = {'**/': '(?:.*/)?', '**': '.*', '*': '[^/]*', '?': '[^/]'}
    return re.compile(''.join(traduzido.get(p, re.escape(p)) for p in partes) + r'\Z')


def _casa(caminho: str, padroes: list[re.Pattern[str]]) -> bool:
    return any(p.match(caminho) for p in padroes)


@dataclass
class Unidade:
    pasta: str
    ultimo_trabalho: str | None
    tarefas_abertas: int
    encerrada: bool
    entra: bool
    motivo: str
    arquivos: list[str] = field(default_factory=list)


@dataclass
class Selecao:
    hoje: str
    arquivos: list[str]
    unidades: list[Unidade]

    def resumo(self) -> dict:
        dentro = [u for u in self.unidades if u.entra]
        return {
            'hoje': self.hoje,
            'arquivos': len(self.arquivos),
            'unidades_dentro': len(dentro),
            'unidades_fora': len(self.unidades) - len(dentro),
            'dentro': [f'{u.pasta} ({u.motivo})' for u in dentro],
        }

    def para_json(self) -> dict:
        return {'resumo': self.resumo(), 'arquivos': self.arquivos, 'unidades': [asdict(u) for u in self.unidades]}


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(['git', '-C', str(repo), *args], capture_output=True, text=True, check=True).stdout


def ultimo_trabalho_por_unidade(repo: Path, unidades: list[str], massa: int) -> dict[str, str]:
    """Data do commit mais novo que mexeu na unidade sem ser commit em massa."""
    saida = _git(repo, 'log', '--no-renames', '--format=%x00%cs', '--name-only', 'HEAD')
    datas: dict[str, str] = {}
    for bloco in saida.split('\x00')[1:]:
        linhas = [linha for linha in bloco.splitlines() if linha.strip()]
        quando, arquivos = linhas[0], linhas[1:]
        if len(arquivos) > massa:
            continue
        for unidade in unidades:
            if unidade not in datas and any(a.startswith(unidade + '/') for a in arquivos):
                datas[unidade] = quando
    return datas


def selecionar(
    repo: Path,
    *,
    sempre: list[str],
    unidades: list[str],
    excluir: list[str],
    dias: int = 14,
    dias_abertas: int = 30,
    massa: int = 40,
    hoje: date | None = None,
) -> Selecao:
    hoje = hoje or datetime.now(UTC).date()
    rastreados = [a for a in _git(repo, 'ls-files').splitlines() if a.endswith('.md')]
    fora = [padrao_para_regex(p) for p in excluir]
    candidatos = [a for a in rastreados if not _casa(a, fora)]
    pastas: set[str] = set()
    for padrao in unidades:
        regex, niveis = padrao_para_regex(padrao), padrao.count('/') + 1
        pastas.update(
            pasta for a in rastreados if a.count('/') >= niveis and regex.match(pasta := '/'.join(a.split('/')[:niveis]))
        )
    pastas = sorted(pastas)
    datas = ultimo_trabalho_por_unidade(repo, pastas, massa)
    limite, limite_aberta = (hoje - timedelta(days=dias)).isoformat(), (hoje - timedelta(days=dias_abertas)).isoformat()

    escolhidos = {a for a in candidatos if _casa(a, [padrao_para_regex(p) for p in sempre])}
    resultado: list[Unidade] = []
    for pasta in pastas:
        todos = [a for a in rastreados if a.startswith(pasta + '/')]
        texto = '\n'.join((repo / a).read_text(encoding='utf-8', errors='ignore') for a in todos)
        abertas = len(TAREFA_ABERTA.findall(texto))
        encerrada = bool(ENCERRADA.search(texto))
        quando = datas.get(pasta)
        if encerrada:
            entra, motivo = False, 'declara-se encerrada'
        elif quando and quando >= limite:
            entra, motivo = True, f'trabalho em {quando}'
        elif quando and abertas and quando >= limite_aberta:
            entra, motivo = True, f'{abertas} tarefas abertas, trabalho em {quando}'
        else:
            entra, motivo = False, f'parada desde {quando}' if quando else 'sem trabalho fora de commits em massa'
        arquivos = [a for a in candidatos if a.startswith(pasta + '/')]
        escolhidos.difference_update(arquivos)  # quem decide é a unidade, não o padrão "sempre"
        if entra:
            escolhidos.update(arquivos)
        resultado.append(Unidade(pasta, quando, abertas, encerrada, entra, motivo, arquivos if entra else []))
    return Selecao(hoje=hoje.isoformat(), arquivos=sorted(escolhidos), unidades=resultado)


def montar_vista(repo: Path, selecao: Selecao, vista: Path, gerados: dict[str, str] | None = None) -> dict[str, int]:
    """Espelha os arquivos escolhidos em `vista`; o que saiu da seleção é apagado da vista.

    `gerados` são notas montadas na hora (ex.: o catálogo de classes), {caminho na vista: conteúdo}: gravadas só se
    mudaram, para a reindexação incremental não refazer o que não mudou.
    """
    gerados = gerados or {}
    vista.mkdir(parents=True, exist_ok=True)
    desejados = set(selecao.arquivos) | set(gerados)
    removidos = 0
    for existente in sorted(vista.rglob('*'), reverse=True):
        relativo = existente.relative_to(vista).as_posix()
        if existente.is_file() and relativo not in desejados:
            existente.unlink()
            removidos += 1
        elif existente.is_dir() and not any(existente.iterdir()):
            existente.rmdir()
    copiados = 0
    for relativo in desejados:
        destino = vista / relativo
        conteudo = gerados[relativo].encode('utf-8') if relativo in gerados else (repo / relativo).read_bytes()
        if destino.exists() and destino.read_bytes() == conteudo:
            continue
        destino.parent.mkdir(parents=True, exist_ok=True)
        if relativo in gerados:
            destino.write_bytes(conteudo)
        else:
            shutil.copy2(repo / relativo, destino)
        copiados += 1
    return {'copiados': copiados, 'removidos': removidos, 'total': len(desejados)}
