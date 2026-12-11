import json
from pathlib import Path

import typer

from escolio.app.config import get_settings
from escolio.mcp import catalogo, registro, selecao

app = typer.Typer(help='Servidor MCP do corpus e o registro do uso pelos agentes.', no_args_is_help=True)

REGISTRO_OPTION = typer.Option(None, '--registro', help='Arquivo JSONL do uso (padrão: <data_dir>/mcp/uso.jsonl).')


def _registro(caminho: Path | None) -> Path:
    return caminho or get_settings().data_dir / 'mcp' / 'uso.jsonl'


@app.command('serve')
def serve() -> None:  # pragma: no cover - processo stdio
    """Sobe o servidor MCP em stdio (precisa do extra `mcp`)."""
    from escolio.mcp.servidor import main

    main()


@app.command('resumo')
def resumo(caminho: Path | None = REGISTRO_OPTION) -> None:
    """Quanto a busca acertou no uso real dos agentes."""
    typer.echo(json.dumps(registro.resumo(_registro(caminho)), ensure_ascii=False, indent=2))


@app.command('relatorio')
def relatorio(caminho: Path | None = REGISTRO_OPTION) -> None:
    """Buscas por ferramenta, acertos explícitos e implícitos e as consultas que ninguém leu depois."""
    typer.echo(json.dumps(registro.relatorio(_registro(caminho)), ensure_ascii=False, indent=2))


@app.command('dataset')
def dataset(
    saida: Path = typer.Option(..., '--saida', '-o', help='Arquivo JSON do dataset (formato do benchmark).'),
    nome: str = typer.Option('uso_real_mcp', '--nome'),
    caminho: Path | None = REGISTRO_OPTION,
) -> None:
    """Exporta as buscas avaliadas como dataset do benchmark (perguntas reais com a nota certa)."""
    resultado = registro.exportar_dataset(_registro(caminho), nome)
    saida.parent.mkdir(parents=True, exist_ok=True)
    saida.write_text(json.dumps(resultado.model_dump(mode='json'), ensure_ascii=False, indent=2), encoding='utf-8')
    typer.echo(f'{len(resultado.samples)} perguntas em {saida}')


@app.command('selecionar')
def selecionar(
    repo: Path = typer.Argument(..., help='Checkout git do repositório.'),
    vista: Path = typer.Option(..., '--vista', help='Pasta que recebe só os arquivos escolhidos (é a que se indexa).'),
    sempre: list[str] = typer.Option([], '--sempre', help="Sempre entra (ex.: 'docs/**/*.md')."),
    unidade: list[str] = typer.Option([], '--unidade', help="Pastas julgadas uma a uma (ex.: 'specs/*')."),
    excluir: list[str] = typer.Option([], '--excluir', help="Nunca entra (ex.: '**/tasks.md', '**/evidence/**')."),
    dias: int = typer.Option(14, '--dias', help='Unidade com trabalho real nesse prazo entra.'),
    dias_abertas: int = typer.Option(30, '--dias-abertas', help='Prazo maior para unidade com tarefa aberta.'),
    massa: int = typer.Option(40, '--massa', help='Commit com mais arquivos que isso não conta como trabalho.'),
    manifesto: Path | None = typer.Option(None, '--manifesto', help='JSON com o que entrou, o que ficou fora e por quê.'),
    catalogo_gd: list[str] = typer.Option(
        [], '--catalogo-gd', help="Classes GDScript que viram nota em _codigo/ (ex.: 'game/**/*.gd')."
    ),
    catalogo_py: list[str] = typer.Option(
        [], '--catalogo-py', help="Módulos Python que viram nota em _codigo/ (ex.: 'scripts/**/*.py')."
    ),
    catalogo_excluir: list[str] = typer.Option([], '--catalogo-excluir', help="Fora do catálogo (ex.: 'game/review/**')."),
) -> None:
    """Monta a vista do repositório com os docs e só as specs vivas (recentes ou abertas)."""
    escolha = selecao.selecionar(
        repo, sempre=sempre, unidades=unidade, excluir=excluir, dias=dias, dias_abertas=dias_abertas, massa=massa
    )
    notas = catalogo.catalogar(repo, [*catalogo_gd, *catalogo_py], catalogo_excluir)
    contagem = {**selecao.montar_vista(repo, escolha, vista, notas), 'codigo': len(notas)}
    if manifesto is not None:
        manifesto.parent.mkdir(parents=True, exist_ok=True)
        manifesto.write_text(json.dumps(escolha.para_json(), ensure_ascii=False, indent=2), encoding='utf-8')
    resumo = escolha.resumo()
    typer.echo(json.dumps({**contagem, **{k: resumo[k] for k in ('unidades_dentro', 'unidades_fora')}}, ensure_ascii=False))
