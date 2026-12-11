"""`python -m escolio.mcp`: sobe só o servidor MCP, sem carregar a CLI inteira do Escólio (chromadb e o resto).

É a entrada a registrar no agente: a CLI (`escolio mcp serve`) importa tudo antes de responder e, com a máquina
ocupada, passava dos 30 s que o Claude Code espera pela conexão.
"""

if __name__ == '__main__':  # pragma: no cover - sobe o processo stdio
    from escolio.mcp.servidor import main

    main()
