# Dataset ja_existe_memory_apartment

Consultas reais que agentes mandaram para `ja_existe` (MCP `memory-apartment-docs`) em 12/12/2026, rotuladas
contra o repositório do jogo `ma-org-agentica` no commit `eaadea9753ce238134d71eeff734429ce708cf76` (o do índice
usado na medição). Serve para calibrar o `veredito` (`provavel`/`talvez`/`nenhum`) e medir o recall dos 3 candidatos.
Só traz as consultas e caminhos do repositório; nenhum conteúdo de arquivo.

## Esquema

`casos.json` segue o `BenchmarkDataset` (carrega com `load_benchmark_dataset`; os campos extras são ignorados):

| Campo | Conteúdo |
|---|---|
| `sample_id`, `question` | `ja-NNN` e a consulta exatamente como o agente mandou |
| `category` | `direta` (rótulo `existe`), `inferida` (`parcial`) ou `negativa` (`nao_existe`) |
| `expected_ref` | primeiro de `caminhos_esperados`; `null` em `nao_existe` |
| `rotulo` | `existe`: um arquivo/classe já faz o que a consulta descreve; `parcial`: há gerador ou arquivo a estender, mas o detalhe pedido não existe; `nao_existe`: nada relacionado ao assunto principal |
| `caminhos_esperados` | o que o agente deveria abrir (reaproveitar ou estender), relativo à raiz do jogo. Cada arquivo já existia antes da consulta (conferido pela data do primeiro commit) |
| `evidencia` | por que o rótulo (o que o grep achou, ou a ausência) |
| `consulta_em` | quando o agente consultou (UTC) |
| `observado` | o que o servidor devolveu na medição: `veredito`, `score` do 1º, `candidatos` e `scores` |

Os rótulos são de uma pessoa só (a leitura do código e do grep), sem segunda opinião: tratar `parcial` como a
categoria mais subjetiva. As consultas são descrições longas de tarefas (7 a 31 palavras, mediana 18), não perguntas
curtas.

## Como medir

Com as variáveis do servidor implantado no ambiente (`ESCOLIO_DATA_DIR`, `ESCOLIO_MCP_RAIZ` etc.):

```bash
ESCOLIO_MCP_REGISTRO=/tmp/ja-existe-uso.jsonl python data/datasets/ja_existe_memory_apartment/medir.py
```

Sobe um único servidor MCP por stdio e imprime a matriz veredito x rótulo, a precisão de `provavel`, o recall@1/3/5, a
latência por chamada, a distribuição do score por rótulo e, com `ESCOLIO_MCP_REAVALIAR` ligado, a tabela de limiares da
`relevancia` do 1º candidato. A comparação antes/depois da reavaliação está em `docs/mcp.md`. Teste: `pipeline/tests/test_ja_existe_dataset.py`.

## Resultado da primeira medição (índice de 12/12/2026 15:31 UTC)

| Rótulo | provavel | talvez | nenhum | Total |
|---|---|---|---|---|
| existe | 34 | 0 | 0 | 34 |
| parcial | 22 | 0 | 0 | 22 |
| nao_existe | 5 | 0 | 0 | 5 |

- Os 61 vereditos foram `provavel`: o score do 1º candidato ficou entre 0,0307 e 0,0410 (o teto é 0,041 = 2,5/61).
- Precisão de `provavel`: 34/61 (56%) para `existe`; 56/61 (92%) contando `parcial`.
- Recall@3 (existe ou parcial): 40/56 (71%); o 1º candidato é um esperado em 24/56 (43%).
- Score do 1º candidato: existe 0,0336 a 0,0410 (mediana 0,0405); parcial 0,0315 a 0,0410 (0,0395); nao_existe
  0,0346 a 0,0410 (0,0401). A AUC do score para separar `nao_existe` do resto é 0,50: nenhum limiar separa.
