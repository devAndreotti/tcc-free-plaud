import json
import os
import subprocess
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner

from escolio.cli import app
from escolio.mcp import catalogo, selecao
from escolio.mcp.catalogo import UI_JANELA

HOJE = datetime.now(UTC).date()


def _commit(repo: Path, quando: date, arquivos: dict[str, str]) -> None:
    for relativo, texto in arquivos.items():
        caminho = repo / relativo
        caminho.parent.mkdir(parents=True, exist_ok=True)
        caminho.write_text(texto, encoding='utf-8')
    env = {**os.environ, 'GIT_AUTHOR_DATE': f'{quando}T12:00:00', 'GIT_COMMITTER_DATE': f'{quando}T12:00:00'}
    subprocess.run(['git', '-C', str(repo), 'add', '-A'], check=True)
    subprocess.run(['git', '-C', str(repo), 'commit', '-qm', 'c'], check=True, env=env)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    raiz = tmp_path / 'jogo'
    raiz.mkdir()
    subprocess.run(['git', '-C', str(raiz), 'init', '-q'], check=True)
    subprocess.run(['git', '-C', str(raiz), 'config', 'user.email', 't@t'], check=True)
    subprocess.run(['git', '-C', str(raiz), 'config', 'user.name', 't'], check=True)
    antigo = HOJE - timedelta(days=90)
    _commit(raiz, antigo, {'specs/001-velha/spec.md': '# Velha', 'specs/002-aberta/spec.md': '# Aberta',
                           'specs/003-massa/spec.md': '# Massa', 'specs/README.md': '# Índice'})
    _commit(raiz, HOJE - timedelta(days=20), {'specs/002-aberta/tasks.md': '- [x] feito\n- [ ] falta'})
    _commit(raiz, HOJE - timedelta(days=3), {'specs/004-nova/spec.md': '# Nova', 'specs/004-nova/evidence/log.md': 'x'})
    _commit(raiz, HOJE - timedelta(days=2), {'specs/005-encerrada/spec.md': '# Fim\n\n**Status:** encerrada, virou a 004'})
    _commit(raiz, HOJE - timedelta(days=1), {'docs/vento.md': '# Vento', 'docs/plano/tasks.md': '- [ ] x',
                                            'specs/003-massa/spec.md': '# Massa movida', 'game/a.txt': '1', 'game/b.txt': '2',
                                            'game/c.txt': '3', 'notas.txt': 'fora'})
    return raiz


def _escolher(repo: Path, **extra):
    return selecao.selecionar(repo, sempre=['docs/**/*.md'], unidades=['specs/*'],
                              excluir=['**/tasks.md', '**/evidence/**'], massa=5, hoje=HOJE, **extra)


def test_padrao_glob() -> None:
    assert selecao.padrao_para_regex('docs/**/*.md').match('docs/a.md')
    assert selecao.padrao_para_regex('docs/**/*.md').match('docs/x/y/a.md')
    assert not selecao.padrao_para_regex('specs/*').match('specs/a/b')
    assert selecao.padrao_para_regex('f?.md').match('f1.md')


def test_selecao_por_trabalho_real(repo: Path) -> None:
    escolha = _escolher(repo)
    motivos = {u.pasta: u for u in escolha.unidades}
    assert motivos['specs/004-nova'].entra and motivos['specs/004-nova'].motivo.startswith('trabalho em')
    assert motivos['specs/002-aberta'].entra and motivos['specs/002-aberta'].motivo.startswith('1 tarefas abertas')
    assert not motivos['specs/001-velha'].entra and motivos['specs/001-velha'].motivo.startswith('parada desde')
    assert motivos['specs/003-massa'].motivo.startswith('parada desde')  # o commit em massa não conta
    assert motivos['specs/005-encerrada'].encerrada and not motivos['specs/005-encerrada'].entra
    assert escolha.arquivos == ['docs/vento.md', 'specs/002-aberta/spec.md', 'specs/004-nova/spec.md']
    resumo = escolha.resumo()
    assert resumo['unidades_dentro'] == 2
    assert resumo['unidades_fora'] == 3
    assert json.dumps(escolha.para_json())


def test_prazo_curto_tira_a_aberta_e_unidade_so_em_massa(repo: Path) -> None:
    escolha = _escolher(repo, dias=1, dias_abertas=10)
    assert [u.pasta for u in escolha.unidades if u.entra] == []
    so_massa = selecao.selecionar(repo, sempre=[], unidades=['specs/*'], excluir=[], massa=0, hoje=HOJE)
    assert {u.motivo for u in so_massa.unidades} == {'sem trabalho fora de commits em massa', 'declara-se encerrada'}


def test_vista_espelha_e_remove(repo: Path, tmp_path: Path) -> None:
    vista = tmp_path / 'vista'
    assert selecao.montar_vista(repo, _escolher(repo), vista) == {'copiados': 3, 'removidos': 0, 'total': 3}
    assert (vista / 'specs/004-nova/spec.md').read_text(encoding='utf-8') == '# Nova'
    assert selecao.montar_vista(repo, _escolher(repo), vista)['copiados'] == 0
    (repo / 'docs/vento.md').write_text('# Vento novo', encoding='utf-8')
    curta = _escolher(repo, dias=1, dias_abertas=1)
    assert selecao.montar_vista(repo, curta, vista) == {'copiados': 1, 'removidos': 2, 'total': 1}
    assert not (vista / 'specs').exists()
    assert (vista / 'docs/vento.md').read_text(encoding='utf-8') == '# Vento novo'


def test_cli_selecionar(repo: Path, tmp_path: Path) -> None:
    manifesto = tmp_path / 'm' / 'selecao.json'
    base = ['mcp', 'selecionar', str(repo), '--sempre', 'docs/**/*.md', '--unidade', 'specs/*',
            '--excluir', '**/tasks.md', '--excluir', '**/evidence/**', '--massa', '5']
    saida = CliRunner().invoke(app, [*base, '--vista', str(tmp_path / 'v'), '--manifesto', str(manifesto)])
    assert saida.exit_code == 0, saida.output
    assert json.loads(saida.output)['unidades_dentro'] == 2
    assert json.loads(manifesto.read_text(encoding='utf-8'))['resumo']['arquivos'] == 3
    sem_manifesto = CliRunner().invoke(app, [*base, '--vista', str(tmp_path / 'v2')])
    assert sem_manifesto.exit_code == 0


GD_IDLE = """class_name IdleTake
extends RefCounted
## Como um gesto sai desta vez:
## a mão, a versão e o ritmo.

signal ended
const X := 1
func roll() -> void:
\tpass
static func of(a) -> int:
\treturn a
func _privada() -> void:
\tpass
"""


def test_descrever_classe_gdscript() -> None:
    nota = catalogo.descrever('game/idle_take.gd', GD_IDLE)
    assert nota is not None
    assert nota.startswith('# IdleTake\n\nClasse GDScript em `game/idle_take.gd`, estende `RefCounted`.')
    assert 'Como um gesto sai desta vez:\na mão, a versão e o ritmo.' in nota
    assert 'Funções públicas: `of()`, `roll()`.' in nota and '_privada' not in nota
    assert nota.endswith('Sinais: `ended`.\n')
    assert catalogo.descrever('game/cena.gd', 'extends Node\n## Sem nome de classe.\n') is None
    simples = catalogo.descrever('game/s.gd', '@tool\nclass_name Simples\n\nvar x := 1\n## doc solto mais abaixo\n')
    assert simples == '# Simples\n\nClasse GDScript em `game/s.gd`.\n'


def test_catalogo_entra_na_vista_e_so_regrava_o_que_mudou(repo: Path, tmp_path: Path) -> None:
    _commit(repo, HOJE, {'game/player/idle_take.gd': GD_IDLE, 'game/review/teste.gd': 'class_name Teste\n',
                         'game/cena.gd': 'extends Node\n', 'game/z.txt': 'class_name Nao\n'})
    (repo / 'game/fora_do_git.gd').write_text('class_name Solto\n', encoding='utf-8')
    notas = catalogo.catalogar(repo, ['game/**/*.gd'], ['game/review/**'])
    assert list(notas) == ['_codigo/game/player/idle_take.gd.md']
    assert catalogo.catalogar(repo, []) == {}
    vista = tmp_path / 'vista'
    escolha = _escolher(repo)
    assert selecao.montar_vista(repo, escolha, vista, notas) == {'copiados': 4, 'removidos': 0, 'total': 4}
    assert (vista / '_codigo/game/player/idle_take.gd.md').read_text(encoding='utf-8').startswith('# IdleTake')
    assert selecao.montar_vista(repo, escolha, vista, notas)['copiados'] == 0
    mudou = {k: v + 'mais\n' for k, v in notas.items()}
    assert selecao.montar_vista(repo, escolha, vista, mudou)['copiados'] == 1
    assert selecao.montar_vista(repo, escolha, vista)['removidos'] == 1
    assert not (vista / '_codigo').exists()
    (repo / 'game/player/idle_take.gd').unlink()
    assert catalogo.catalogar(repo, ['game/**/*.gd'], ['game/review/**']) == {}


def test_cli_selecionar_com_catalogo(repo: Path, tmp_path: Path) -> None:
    _commit(repo, HOJE, {'game/idle_take.gd': GD_IDLE})
    saida = CliRunner().invoke(app, ['mcp', 'selecionar', str(repo), '--vista', str(tmp_path / 'v'), '--sempre', 'docs/**/*.md',
                                     '--catalogo-gd', 'game/**/*.gd', '--catalogo-excluir', 'game/review/**'])
    assert saida.exit_code == 0, saida.output
    assert json.loads(saida.output)['codigo'] == 1
    assert (tmp_path / 'v/_codigo/game/idle_take.gd.md').is_file()


PY_GERADOR = '''"""Gera a mala do sótão no Blender."""
import bpy


def main():
    pass


async def depois():
    pass


class Kit:
    pass


def _ajudante():
    pass
'''


def test_descrever_modulo_python() -> None:
    nota = catalogo.descrever_python('scripts/models/build_mala.py', PY_GERADOR)
    assert nota == ('# build_mala\n\nMódulo Python em `scripts/models/build_mala.py`.\n\nTermos: gerador de modelo 3D.\n\nGera a mala do sótão no Blender.\n\n'
                    'Funções públicas: `main()`, `depois()`.\n\nClasses: `Kit`.\n')
    assert catalogo.descrever_python('a.py', 'def _so_privado():\n    pass\n') is None
    assert catalogo.descrever_python('a.py', 'def quebrado(:\n') is None
    assert catalogo.descrever_python('a.py', '"""Só a docstring."""\n').endswith('Só a docstring.\n')


def test_cli_catalogo_python(repo: Path, tmp_path: Path) -> None:
    _commit(repo, HOJE, {'scripts/models/build_mala.py': PY_GERADOR, 'scripts/models/test_mala.py': '"""Teste."""\n',
                         'scripts/notas.md': '# não é código'})
    saida = CliRunner().invoke(app, ['mcp', 'selecionar', str(repo), '--vista', str(tmp_path / 'v'),
                                     '--catalogo-py', 'scripts/**/*.py', '--catalogo-excluir', '**/test_*.py'])
    assert saida.exit_code == 0, saida.output
    assert json.loads(saida.output)['codigo'] == 1
    assert (tmp_path / 'v/_codigo/scripts/models/build_mala.py.md').read_text(encoding='utf-8').startswith('# build_mala')


def test_termos_da_base_do_extends() -> None:
    assert catalogo.termos('a.gd', 'VoxelGI', '', []) == 'Termos: iluminação global, GI.'
    assert catalogo.termos('a.gd', 'OmniLight3D', '', []).startswith('Termos: luz, iluminação')
    assert catalogo.termos('a.gd', 'VBoxContainer', '', []) == 'Termos: interface, UI, tela, HUD.'
    assert catalogo.termos('a.gd', 'MeshInstance3D', '', []).startswith('Termos: objeto 3D, cena')
    assert catalogo.termos('a.gd', 'AudioStreamPlayer3D', '', []).startswith('Termos: som, áudio')
    assert catalogo.termos('a.gd', 'Foo', '', []) == ''
    assert catalogo.termos('a.gd', None, '', []) == ''
    assert catalogo.termos('a.gd', 'Node', '', []) == 'Termos: nó, cena.'
    assert catalogo.termos('a.gd', 'Sprite2D', '', []) == 'Termos: objeto 2D, 2D.'
    assert catalogo.termos('a.gd', 'Resource', '', []) == ''
    assert catalogo.termos('a.gd', 'Tween', '', []) == 'Termos: animação, animation.'


def test_termos_do_uso_do_caminho_e_dos_identificadores() -> None:
    assert catalogo.termos('a.gd', 'Node', 'var t := create_tween()', []) == 'Termos: nó, cena, animação, animation.'
    assert catalogo.termos('game/ui/x.gd', None, 'AudioStreamPlayer.new()', []) == 'Termos: som, áudio, interface, UI, tela.'
    fisica = catalogo.termos('game/props/window/window_opening.gd', 'Node3D', '', ['WindowOpening', 'open_shutter'])
    assert 'janela do apartamento (física)' in fisica and 'janela' in fisica and 'abrir' in fisica
    assert UI_JANELA not in fisica
    ui = catalogo.termos('game/ui/theme/ui_shape.gd', 'Control', '', ['UiShape', 'shake_window', 'idle_fade'])
    assert 'tremer' in ui and 'parado' in ui and 'esmaecer' in ui and UI_JANELA in ui and 'janela,' not in ui
    assert 'janela do apartamento' not in ui


def test_termos_limita_e_nao_repete() -> None:
    nomes = ['idle', 'shake', 'fade', 'flicker', 'door', 'light', 'sound', 'open', 'close', 'walk', 'rug', 'clock', 'lamp', 'camera']
    linha = catalogo.termos('a.gd', 'Control', '', nomes + nomes)
    termos_ = linha.removeprefix('Termos: ').removesuffix('.').split(', ')
    assert len(termos_) == catalogo.MAX_TERMOS and len(set(termos_)) == len(termos_)


def test_nota_leva_a_linha_de_termos() -> None:
    gd = catalogo.descrever('game/ui/shake_panel.gd', 'class_name ShakePanel\nextends Control\n## Treme.\nfunc shake() -> void:\n\tpass\n')
    assert gd is not None and '\n\nTermos: interface, UI, tela, HUD, tremer/tremendo/treme.\n\nTreme.' in gd
    py = catalogo.descrever_python('scripts/audio/make_rain.py', '"""Chuva."""\n')
    assert py is not None and 'Termos: gerador de som, chuva.' in py


def test_termos_de_iluminacao_global_pelo_uso_e_pelo_nome() -> None:
    assert catalogo.termos('a.gd', 'Node3D', 'var g := VoxelGI.new()', []) == 'Termos: objeto 3D, cena, 3D, iluminação global, GI.'
    assert catalogo.termos('a.gd', None, '', ['bake_voxel_gi']) == 'Termos: assar (bake), iluminação global.'
    assert catalogo.termos('a.gd', None, '## Ignora VoxelGI.\n# tween\nvar x := 1', []) == ''


def test_termos_flexiona_os_verbos() -> None:
    assert catalogo.flexoes('piscar') == 'piscar/piscando/pisca'
    assert catalogo.flexoes('tremer') == 'tremer/tremendo/treme'
    assert catalogo.flexoes('abrir') == 'abrir/abrindo/abre'
    for igual in ('luz', 'assar (bake)', 'lâmpada', 'objeto 3D', 'GI', 'mar', 'janela'):
        assert catalogo.flexoes(igual) == igual
    linha = catalogo.termos('game/props/light_flicker/light_flicker.gd', 'Node', '', ['LightFlicker'])
    assert 'piscar/piscando/pisca' in linha and 'luz,' in linha
