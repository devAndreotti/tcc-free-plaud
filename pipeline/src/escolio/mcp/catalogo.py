"""Catálogo do código para o índice: uma nota por classe GDScript ou módulo Python, com o que ele diz que faz.

O agente pergunta "já existe algo que faz X?" com palavras, não com o nome da classe. O comentário `##` do topo de
cada `class_name` (no memory-apartment, 98% das 1.777 classes têm um) é a resposta, e vira uma nota em
`_codigo/<caminho do .gd>.md` dentro da vista: nome, arquivo, `extends`, o comentário, as funções públicas e os
sinais. Um módulo Python (no jogo, os 653 geradores de `scripts/`, 96% com docstring) vira a nota com a docstring e
as funções e classes públicas. O código em si não entra; quem quiser os detalhes abre o arquivo que a nota aponta.
"""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path

from escolio.mcp.selecao import _casa, padrao_para_regex

PREFIXO = '_codigo/'
CLASSE = re.compile(r'^class_name\s+(\w+)', re.MULTILINE)
EXTENDS = re.compile(r'^extends\s+(\S+)', re.MULTILINE)
FUNCAO = re.compile(r'^(?:static\s+)?func\s+([A-Za-z]\w*)\s*\(', re.MULTILINE)
SINAL = re.compile(r'^signal\s+(\w+)', re.MULTILINE)
CABECALHO = ('class_name', 'extends', '@', '#')


def _comentario_do_topo(texto: str) -> list[str]:
    """O primeiro bloco de `##` antes do corpo da classe (pula class_name, extends, anotações e linhas vazias)."""
    bloco: list[str] = []
    for linha in texto.split('\n'):
        limpa = linha.strip()
        if limpa.startswith('##'):
            bloco.append(limpa[2:].strip())
        elif bloco or (limpa and not limpa.startswith(CABECALHO)):
            break
    return bloco


def descrever(caminho: str, texto: str) -> str | None:
    """A nota de uma classe; `None` para script sem `class_name` (cena, autoload anônimo)."""
    classe = CLASSE.search(texto)
    if classe is None:
        return None
    base = EXTENDS.search(texto)
    linhas = [f'# {classe.group(1)}', '', f'Classe GDScript em `{caminho}`' + (f', estende `{base.group(1)}`.' if base else '.')]
    comentario = _comentario_do_topo(texto)
    if comentario:
        linhas += ['', '\n'.join(comentario).strip()]
    funcoes = sorted(set(FUNCAO.findall(texto)))
    if funcoes:
        linhas += ['', 'Funções públicas: ' + ', '.join(f'`{nome}()`' for nome in funcoes) + '.']
    sinais = sorted(set(SINAL.findall(texto)))
    if sinais:
        linhas += ['', 'Sinais: ' + ', '.join(f'`{nome}`' for nome in sinais) + '.']
    return '\n'.join(linhas) + '\n'


def descrever_python(caminho: str, texto: str) -> str | None:
    """A nota de um módulo Python; `None` se ele não diz nada (sem docstring e sem nada público) ou não compila."""
    try:
        modulo = ast.parse(texto)
    except SyntaxError:
        return None
    docstring = ast.get_docstring(modulo)
    publicos = [
        n for n in modulo.body if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef) and not n.name.startswith('_')
    ]
    if not docstring and not publicos:
        return None
    linhas = [f'# {Path(caminho).stem}', '', f'Módulo Python em `{caminho}`.']
    if docstring:
        linhas += ['', docstring.strip()]
    funcoes = [n.name for n in publicos if not isinstance(n, ast.ClassDef)]
    classes = [n.name for n in publicos if isinstance(n, ast.ClassDef)]
    if funcoes:
        linhas += ['', 'Funções públicas: ' + ', '.join(f'`{nome}()`' for nome in funcoes) + '.']
    if classes:
        linhas += ['', 'Classes: ' + ', '.join(f'`{nome}`' for nome in classes) + '.']
    return '\n'.join(linhas) + '\n'


DESCRITORES = {'.gd': descrever, '.py': descrever_python}


def catalogar(repo: Path, padroes: list[str], excluir: list[str] | None = None) -> dict[str, str]:
    """Notas dos `.gd` e `.py` versionados que casam com `padroes`: {caminho na vista: conteúdo}."""
    if not padroes:
        return {}
    dentro = [padrao_para_regex(p) for p in padroes]
    fora = [padrao_para_regex(p) for p in excluir or []]
    versionados = subprocess.run(['git', '-C', str(repo), 'ls-files', '-z'], capture_output=True, text=True, check=True).stdout
    notas: dict[str, str] = {}
    for caminho in sorted(filter(None, versionados.split('\0'))):
        descritor = DESCRITORES.get(Path(caminho).suffix)
        if descritor is None or not _casa(caminho, dentro) or _casa(caminho, fora):
            continue
        arquivo = repo / caminho
        if not arquivo.is_file():
            continue
        nota = descritor(caminho, arquivo.read_text(encoding='utf-8', errors='replace'))
        if nota is not None:
            notas[f'{PREFIXO}{caminho}.md'] = nota
    return notas
