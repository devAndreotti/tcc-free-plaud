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

# Termos: o catálogo descreve código em inglês com notas em português, e a pergunta vem em português ("tremer uma
# janela da interface"). A linha `Termos:` junta, sem modelo e sem rede, o que o código já diz: o tipo do `extends`,
# o caminho e os identificadores (classe e funções públicas) traduzidos por um glossário pequeno.
MAX_TERMOS = 16
BASES: tuple[tuple[re.Pattern[str], str], ...] = tuple(
    (re.compile(padrao), termos)
    for padrao, termos in (
        (r'^(VoxelGI|LightmapGI|WorldEnvironment|ReflectionProbe)$', 'iluminação global, GI'),
        (r'^(Light3D|OmniLight3D|SpotLight3D|DirectionalLight3D|Light2D|PointLight2D)$', 'luz, iluminação, light'),
        (r'^(Control|CanvasItem|CanvasLayer|\w*Container|Label|RichTextLabel|Button|\w*Button|Panel\w*|TextureRect|LineEdit)$',
         'interface, UI, tela, HUD'),
        (r'^AudioStreamPlayer\w*$', 'som, áudio, sound, audio'),
        (r'^(AnimationPlayer|AnimationTree|Tween)$', 'animação, animation'),
        (r'^(\w*Body3D|\w*Body2D|Area3D|Node3D|MeshInstance3D|Marker3D|StaticBody3D)$', 'objeto 3D, cena, 3D'),
        (r'^(Node2D|Sprite2D|AnimatedSprite2D)$', 'objeto 2D, 2D'),
        (r'^Node$', 'nó, cena'),
    )
)
USO = (
    (re.compile(r'\bcreate_tween\s*\(|\bTween\b|\bAnimationPlayer\b'), 'animação, animation'),
    (re.compile(r'\bAudioStreamPlayer'), 'som, áudio'),
    (re.compile(r'\b(VoxelGI|LightmapGI|SDFGI|sdfgi_enabled)\b'), 'iluminação global, GI'),
)
CAMINHOS: tuple[tuple[str, str], ...] = (
    ('game/ui/', 'interface, UI, tela'),
    ('game/props/window/', 'janela do apartamento (física)'),
    ('game/props/', 'objeto do apartamento'),
    ('game/audio/', 'som, áudio'),
    ('game/characters/', 'personagem'),
    ('game/lighting/', 'luz, iluminação'),
    ('scripts/models/', 'gerador de modelo 3D'),
    ('scripts/textures/', 'gerador de textura'),
    ('scripts/audio/', 'gerador de som'),
)
GLOSSARIO = {
    'idle': 'parado', 'shake': 'tremer', 'fade': 'esmaecer', 'flicker': 'piscar', 'window': 'janela', 'door': 'porta',
    'light': 'luz', 'sound': 'som', 'audio': 'áudio', 'open': 'abrir', 'close': 'fechar', 'walk': 'andar',
    'footstep': 'passos', 'rug': 'tapete', 'clock': 'relógio', 'lamp': 'lâmpada', 'camera': 'câmera', 'menu': 'menu',
    'button': 'botão', 'shape': 'forma', 'theme': 'tema', 'rain': 'chuva', 'music': 'música', 'sleep': 'dormir',
    'hover': 'foco', 'click': 'clique', 'scroll': 'rolar', 'nudge': 'sacudir', 'shadow': 'sombra', 'glow': 'brilho',
    'gi': 'iluminação global', 'voxel': 'iluminação global', 'bake': 'assar (bake)',
}
UI_JANELA = 'janela da interface'
_PALAVRAS = re.compile(r'[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+')


def _palavras(identificador: str) -> list[str]:
    """`WindowOpening` e `window_opening` viram ['window', 'opening']."""
    return [p.lower() for p in _PALAVRAS.findall(identificador)]


def termos(caminho: str, base: str | None, texto: str, identificadores: list[str]) -> str:
    """A linha `Termos:` da nota, em português e inglês, a partir do `extends`, do caminho e dos identificadores."""
    achados: list[str] = []
    if base:
        achados += [t for padrao, t in BASES if padrao.match(base)][:1]
    codigo = '\n'.join(linha for linha in texto.split('\n') if not linha.lstrip().startswith('#'))
    achados += [t for padrao, t in USO if padrao.search(codigo)]
    achados += [t for trecho, t in CAMINHOS if trecho in caminho]
    na_interface = 'game/ui/' in caminho
    for palavra in dict.fromkeys(p for i in identificadores for p in _palavras(i)):
        if palavra == 'window' and na_interface:
            achados.append(UI_JANELA)
        elif palavra in GLOSSARIO:
            achados.append(GLOSSARIO[palavra])
    unicos = dict.fromkeys(t.strip() for grupo in achados for t in grupo.split(', ') if t.strip())
    return 'Termos: ' + ', '.join(flexoes(t) for t in list(unicos)[:MAX_TERMOS]) + '.' if unicos else ''


FLEXAO = {'ar': ('ando', 'a'), 'er': ('endo', 'e'), 'ir': ('indo', 'e')}


def flexoes(termo: str) -> str:
    """Verbo do glossário ganha o gerúndio e a 3ª pessoa: `piscar/piscando/pisca`. A pergunta vem flexionada ("luz
    piscando como lâmpada com defeito") e o FTS só casa a palavra inteira; sem isso a classe certa ficava fora dos 5."""
    final = termo[-2:]
    if ' ' in termo or not termo.isalpha() or len(termo) < 5 or final not in FLEXAO:
        return termo
    gerundio, terceira = FLEXAO[final]
    return f'{termo}/{termo[:-2]}{gerundio}/{termo[:-2]}{terceira}'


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
    funcoes = sorted(set(FUNCAO.findall(texto)))
    linha_termos = termos(caminho, base.group(1) if base else None, texto, [classe.group(1), *funcoes])
    if linha_termos:
        linhas += ['', linha_termos]
    comentario = _comentario_do_topo(texto)
    if comentario:
        linhas += ['', '\n'.join(comentario).strip()]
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
    funcoes = [n.name for n in publicos if not isinstance(n, ast.ClassDef)]
    classes = [n.name for n in publicos if isinstance(n, ast.ClassDef)]
    linha_termos = termos(caminho, None, '', [Path(caminho).stem, *funcoes, *classes])
    if linha_termos:
        linhas += ['', linha_termos]
    if docstring:
        linhas += ['', docstring.strip()]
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
