# Servidor MCP: o corpus como ferramenta de busca para agentes

`escolio mcp serve` expõe o corpus para agentes (Claude Code, Codex e outros clientes MCP) em stdio. Ele só recupera: quem lê os trechos, responde e se abstém é o agente que chamou. Não há LLM próprio nem resposta gerada. O `ask` extrativo se abstém mal nas perguntas "quase certas": nas 30 negativas do multi-trecho, respondeu 14. Um agente que lê os trechos percebe que o fato pedido não está lá.

## Ferramentas

| Ferramenta | Para quê |
|---|---|
| `buscar_trechos(consulta, top_k=6, pasta=None)` | Busca híbrida (BM25 + vetor, RRF; reranker se `ESCOLIO_RERANK_MODEL` estiver definido). Devolve `busca_id` e os trechos, **um por nota**, com caminho relativo ao repositório, offsets e score. `pasta` restringe a uma subpasta. Sem `pasta`, pode vir `outras_pastas` (ver "Pastas à parte"). |
| `ler_nota(note_id, char_start=0, char_end=None, busca_id=None)` | Texto da nota, inteiro ou de um intervalo (até 20 mil caracteres por chamada), para ampliar o contexto de um trecho. |
| `achar_codigo(consulta, tipo=None, limite=5)` | Só o catálogo `_codigo/`: classes GDScript e módulos Python pelo que fazem. `tipo` = `gd` ou `py`. Por item: `caminho` (relativo ao repositório, pronto para abrir), `nome`, `estende`, `funcoes`, `sinais` ou `classes`, `resumo` (até 120 caracteres) e `score`. Sem texto longo. |
| `ja_existe(descricao)` | Chamar **antes de criar** script, asset, animação ou classe. Junta `achar_codigo` e a busca geral e devolve até 5 `candidatos` (`origem` = `codigo` ou `doc`; com a reavaliação ligada, também `relevancia` de 0 a 1) e um `veredito`: `provavel`, `talvez` ou `nenhum`. |
| `avaliar_busca(busca_id, resultado, note_id_certo=None, trecho_certo=None, comentario=None)` | O agente diz se a busca serviu: `certo`, `parcial`, `errado` ou `nao_existe`. |

Toda resposta de busca traz `indice`: `indexado_em` (data do `data/ultima-indexacao.json`, que o script de sincronização grava), `idade_horas` e, se passar de 1 h, `aviso` (o timer roda a cada 30 min, então mais que isso é sincronização parada). Sem o arquivo, os campos vêm nulos e o aviso diz que o frescor é desconhecido.

`buscar_trechos`, `achar_codigo` e `ja_existe` aceitam `busca_anterior_util` (bool) e `busca_anterior_id`: a utilidade da busca anterior, dita junto da próxima, sem chamada extra. `ler_nota` com `busca_id` conta como voto implícito de que a busca serviu. Os dois ficam no registro (`feedback` e `implicito`), separados de `avaliar_busca`, e não entram no dataset exportado.

`veredito` é **heurístico** e tem duas escalas, conforme a reavaliação esteja ligada ou não.

- **Sem reavaliação (padrão)**, na escala do RRF (peso 1,5/(60+posição) no lexical e 1,0/(60+posição) no vetor): `provavel` com score >= 0,030 (o candidato está nas duas listas, com uma delas bem posicionada), `talvez` entre 0,015 e 0,030 (numa lista só, no topo), `nenhum` abaixo. Esse veredito **não discrimina**: nas 61 consultas reais de agentes rotuladas em `data/datasets/ja_existe_memory_apartment` (12/12/2026), os 61 vereditos foram `provavel`, também os 5 casos em que o jogo não tinha nada (roda-gigante, roda d'água, elevador externo). O score do 1º candidato não separa as classes (AUC 0,50) porque consultas longas (mediana de 18 palavras) saturam o RRF perto do teto de 0,041. Sem embedder (só lexical) a escala é outra e o veredito só distingue `talvez` de `nenhum`.
- **Com reavaliação** (`ESCOLIO_MCP_REAVALIAR=BAAI/bge-reranker-v2-m3`, desligada por padrão: carrega um cross-encoder de ~2 GB e custa cerca de 4 s por chamada em CPU de 4 núcleos): o cross-encoder pontua (consulta, nota) nos 6 melhores candidatos, cada um ganha `relevancia` (probabilidade de 0 a 1), a ordem passa a ser `score*60 + 2*relevancia` e o veredito vem da relevância do 1º: `provavel` >= 0,03, `talvez` >= 0,003, `nenhum` abaixo. Se o modelo falhar, a chamada volta ao veredito por RRF.

O que se mediu (as 61 consultas, índice de 12/12/2026, `medir.py` por stdio; 56 têm algo a reaproveitar):

| | antes (3 candidatos, RRF) | 5 candidatos, RRF | 5 candidatos + reavaliação |
|---|---|---|---|
| 1º candidato certo | 24/56 (43%) | 24/56 (43%) | 30/56 (54%) |
| recall@3 | 40/56 (71%) | 40/56 (71%) | 40/56 (71%) |
| recall@5 | 40/56 (só havia 3) | 42/56 (75%) | 42/56 (75%) |
| `provavel` / `talvez` / `nenhum` | 61 / 0 / 0 | 61 / 0 / 0 | 32 / 16 / 13 |
| `nao_existe` (5) como `provavel` / `talvez` / `nenhum` | 5 / 0 / 0 | 5 / 0 / 0 | 1 / 2 / 2 |
| `existe` (34) como `provavel` / `talvez` / `nenhum` | 34 / 0 / 0 | 34 / 0 / 0 | 24 / 6 / 4 |
| `parcial` (22) como `provavel` / `talvez` / `nenhum` | 22 / 0 / 0 | 22 / 0 / 0 | 7 / 8 / 7 |
| latência por chamada (média; mediana) | 0,5 s; 0,35 s | 0,6 s; 0,35 s | 4,4 s; 4,0 s |

`nenhum` agora existe, mas **não prova que nada existe**: dos 13 `nenhum`, 11 eram consultas com algo a reaproveitar (4 `existe` e 7 `parcial`; só 2 eram `nao_existe`), embora em 4 deles o 1º candidato estivesse certo. Com 5 casos `nao_existe` e limiares escolhidos na mesma amostra, os números são indicativos, não uma garantia: o agente deve tratar `nenhum` como "não achei com confiança" e reformular a busca (`achar_codigo`, outras palavras, inglês) antes de criar, e abrir o candidato antes de reaproveitar mesmo em `provavel` (o 1º é o certo em cerca de metade dos casos). O que ficou fora por não melhorar: a **similaridade de cosseno** entre a consulta e a nota (AUC 0,53 para `nao_existe`, 0,66 para o 1º estar certo; os limiares deixam passar a mesma fração de `nao_existe` que de `existe`) e o **foco da consulta** (tirar stopwords e verbos de pedido e buscar de novo, fundindo as duas listas: o recall@3 caiu de 39 para 37/56 e o top1 de 19 para 16, porque os termos soltos trazem os mesmos documentos genéricos). Os 5 candidatos ganharam 2 vagas no recall@5; a busca continua fatiando 9 trechos antes de ficar com um por nota, porque com mais trechos o RRF mudava e o top1 caía de 24 para 20.

`buscar_trechos`, `ler_nota`, `achar_codigo` e `ja_existe` são anunciadas como somente leitura e idempotentes (`readOnlyHint`, `idempotentHint`), e `avaliar_busca` como escrita não destrutiva. Sem isso, clientes com política de aprovação "nunca" (o Codex, no primeiro uso real de 11/12/2026) recusavam as duas primeiras chamadas.

## Uma nota por trecho e pastas à parte

Duas mudanças da busca, medidas em 19 perguntas reais sobre o memory-apartment (10 de specs/docs, 3 em português cuja resposta é uma skill em inglês, 6 sobre código). A tabela dá `top1/top5/MRR` do que o agente recebe; em `entre-idiomas` e `codigo` o certo conta se vier em `trechos` ou em `outras_pastas`.

- **Uma nota por trecho.** A busca traz 3 vezes mais trechos que o pedido e fica com o melhor de cada nota. Antes, a mesma nota ocupava várias vagas (numa consulta real do Codex, com `top_k` pequeno, `renovacao.md` veio 3 vezes em 6). Efeito colateral bom: o pool de candidatos deixou de depender do `top_k` e a fusão RRF passou a ver mais candidatos, então `top_k=6` ficou tão bom quanto `top_k=10`.
- **Pastas à parte** (`ESCOLIO_MCP_SECOES=_codigo,.claude/skills`, subpastas da raiz separadas por vírgula; vazio por padrão). Sem `pasta`, a busca roda também dentro de cada uma e devolve as 5 melhores notas (trecho cortado em 400 caracteres, sem repetir as que já estão em `trechos`) em `outras_pastas`. Vale para o que as specs soterram: as notas do catálogo de classes (curtas) e as skills (em inglês, longas). Não mexe na ordem de `trechos`, então não pode piorar o que já funcionava; o custo é uma busca a mais por pasta (poucos ms depois do modelo carregado). Funciona porque o agente nem sempre passa `pasta`, e a mistura fixa de notas de código dentro da lista principal piorou as perguntas de spec.

| top_k | grupo | antes | depois |
|---|---|---|---|
| 6 | specs-docs | 4 / 6 / 0,47 | 6 / 7 / 0,62 |
| 6 | entre-idiomas | 0 / 2 / 0,18 | 0 / 3 / 0,32 |
| 6 | codigo | 3 / 3 / 0,53 | 4 / 5 / 0,71 |
| 6 | total (19) | 7 / 11 / 0,44 | 10 / 15 / 0,60 |
| 10 | specs-docs | 6 / 6 / 0,62 | 6 / 7 / 0,62 |
| 10 | entre-idiomas | 0 / 1 / 0,13 | 0 / 1 / 0,26 |
| 10 | codigo | 3 / 4 / 0,60 | 4 / 5 / 0,71 |
| 10 | total (19) | 9 / 11 / 0,54 | 10 / 13 / 0,59 |

Com 19 perguntas, uma pergunta a mais ou a menos mexe 5 pontos; os números mostram direção, não precisão. As perguntas de specs que continuam fora (vocabulário: "iluminação global" ↔ VoxelGI, "parado" ↔ idle) não mudaram.

Testado e descartado (não ajudou ou piorou algum grupo): fusão por nota em vez de por trecho e somar os trechos da nota (código caiu de 4 para 0-1 acerto em 1º); lista extra por palavras do título/caminho na fusão; embutir a consulta com sinônimos também no vetor (specs 6 → 4 em 1º); pesos do RRF (1 a 3) e constante k (10 a 60): variação menor que o ruído; reservar 1 a 3 posições fixas da lista principal para notas de código: derrubou specs no top5 (7 → 6); pool maior que 3x (5x e 8x): sem ganho consistente.

## Medir com o uso real

Cada busca, leitura e avaliação vira uma linha em `<data_dir>/mcp/uso.jsonl` (ou em `ESCOLIO_MCP_REGISTRO`).

- `escolio mcp resumo` mostra quantas buscas houve e quantas foram avaliadas, e a `taxa_certo`: as `certo` entre as buscas que tinham resposta. Nas avaliações que dizem a nota certa, mostra também se ela veio em 1º lugar (`acerto_top1`) ou entre as devolvidas (`acerto_devolvidos`).
- `escolio mcp dataset -o data/datasets/uso_real/perguntas.json` exporta as buscas avaliadas no formato do benchmark. Saem perguntas reais com a nota certa e as negativas (`nao_existe`). Esse arquivo entra no `escolio benchmark compare` como qualquer outro dataset: perguntas de quem usa, não sintéticas.

- `escolio mcp relatorio` resume o registro: buscas por ferramenta, acertos explícitos (`avaliar_busca`), feedback da busca seguinte, acertos implícitos (`ler_nota` com `busca_id`) e as consultas mais repetidas que ninguém leu nem confirmou depois, que são as candidatas a melhorar (sinônimo, nota faltando no índice).

Uma avaliação `errado` sem `note_id_certo` não vira gabarito, porque não diz qual era a certa. A última avaliação de uma busca é a que vale.

## Indexar só o que está vivo

Indexar um repositório inteiro põe spec velha no índice. Isso é pior que não ter a spec: o agente acha o texto, confia nele e age sobre algo que já mudou. `escolio mcp selecionar` monta uma **vista** do repositório com o que vale ler e grava em `selecao.json` o que entrou, o que ficou fora e por quê.

- `--sempre 'docs/**/*.md'` sempre entra.
- `--unidade 'specs/*'`: cada pasta é julgada sozinha. Entra se teve **trabalho real** nos últimos `--dias` (14), ou nos últimos `--dias-abertas` (30) se ainda tem tarefa `- [ ]` aberta.
- **Trabalho real** ignora commits com mais de `--massa` (40) arquivos, como mudança de pasta ou arquivamento de evidência. Sem isso, uma reorganização faria tudo parecer recente.
- Uma pasta cujo texto declara `Status: encerrada | obsoleta | substituída | cancelada | arquivada` sai.
- `--excluir` nunca entra (padrão do script: `tasks.md`, `evidence/`, `pr_body.md`, `prompt_for_ai.md`, `checklists/`). São listas de tarefas e registros de execução: geram muitos acertos e pouca resposta.

A vista mantém os caminhos relativos (`specs/091-…/spec.md`). Uma pasta que sai da seleção sai também do índice na próxima rodada.

`scripts/mcp-sincronizar-repo.sh <url> <pasta-base>` faz tudo em sequência:
1. Mantém um clone parcial com histórico, de onde vem a data do trabalho real, sem baixar o conteúdo do resto.
2. Monta a vista.
3. Reindexa de forma incremental.

```bash
scripts/mcp-sincronizar-repo.sh https://github.com/devAndreotti/memory-apartment.git ~/.local/share/escolio/memory-apartment
```

A seleção muda por variáveis `ESCOLIO_SEL_*` (ver o cabeçalho do script). Exemplo de timer systemd do usuário, a cada 30 min: `scripts/systemd/escolio-mcp-sync@.service` e `.timer`.

## Catálogo das classes (GDScript)

"Já existe algo que faz X?" se pergunta com palavras, não com o nome da classe. `--catalogo-gd 'game/**/*.gd'` (no script, `ESCOLIO_SEL_CATALOGO_GD`) cria na vista uma nota por `class_name`, em `_codigo/<caminho do .gd>.md`, com o nome, o arquivo, o `extends`, o comentário `##` do topo, as funções públicas e os sinais. O código não entra: a nota diz qual `.gd` abrir. As notas só são regravadas quando mudam, então a reindexação incremental refaz apenas as classes alteradas.

No memory-apartment (11/12/2026) são 1.777 classes (1,1 MB), e 98% delas têm o comentário. Das classes criadas nas duas semanas anteriores, 479 não apareciam em nenhuma skill do jogo. Sem o catálogo, a única forma de o agente achá-las era pelo nome. Nas perguntas de teste, restringir a busca com `pasta="_codigo"` levou a classe certa do 7º para o 1º lugar (piso e som do passo) e do 6º para o 3º (relógio de pulso). Sem a restrição, as specs que tratam do mesmo assunto ocupam o topo. Por isso as instruções do servidor no jogo mandam buscar código com `pasta="_codigo"`.

`--catalogo-py 'scripts/**/*.py'` (`ESCOLIO_SEL_CATALOGO_PY`) faz o mesmo com módulos Python. A nota leva a docstring do módulo e as funções e classes públicas. No jogo são os geradores (modelos, texturas, áudio): 638 notas, 96% com docstring.

Cada nota leva uma linha `Termos:` em português e inglês, derivada do código sem modelo nem rede (`catalogo.termos`): o tipo do `extends` (`Control`/`*Container`/`Label`/`Button` → interface, UI, tela, HUD; `Node3D`/`*Body3D` → objeto 3D, cena; `*Light3D` → luz, iluminação; `VoxelGI`/`LightmapGI`/`WorldEnvironment` → iluminação global, GI; `AudioStreamPlayer*` → som, áudio), o uso no código fora de comentários (`Tween`/`AnimationPlayer` → animação; `VoxelGI` → iluminação global), o caminho (`game/ui/` → interface; `game/props/window/` → janela do apartamento (física)) e os identificadores da classe e das funções públicas, separados em snake_case/CamelCase e traduzidos por um glossário pequeno (idle → parado, shake → tremer, fade → esmaecer, flicker → piscar, window → janela, door → porta...). Em `game/ui/`, `window` vira "janela da interface", para a janela física do apartamento não responder a uma pergunta sobre UI. A linha tem no máximo 16 termos; o glossário e as tabelas estão no topo de `pipeline/src/escolio/mcp/catalogo.py`.

## Corpus em dois idiomas

O modelo multilíngue não aproxima bem uma pergunta em português de um trecho técnico em inglês, cheio de nomes de arquivo. No memory-apartment (11/12/2026), "como colocar lençol cobrindo um móvel" não trouxe `cloth-covers.md` nem entre os 20 primeiros; "sheet covering furniture" o trouxe em 1º. Com os sinônimos, ele sobe só para o 7º. O que resolve, de graça, é dizer ao agente em `ESCOLIO_MCP_INSTRUCOES` quais partes do corpus estão em inglês e pedir que repita a busca em inglês quando a primeira não servir: o agente traduz melhor que qualquer lista de sinônimos. Com isso, duas das três perguntas de teste entre idiomas passaram a vir em 1º lugar. Trocar de modelo por um melhor entre idiomas (bge-m3, 568 M parâmetros) não cabe em CPU: em 1h30 ele indexou 57 notas. O mpnet indexa o corpus inteiro (2.033 notas) em minutos. Só vale com GPU, e a GTX 1060 (sm_61) não roda com o torch cu130; precisaria de um build cu126.

## Registrar no Claude Code

```bash
D=~/.local/share/escolio/memory-apartment
claude mcp add --scope user ma-docs \
  -e ESCOLIO_DATA_DIR=$D/data -e ESCOLIO_NOTES_DIR=$D/data/notes -e ESCOLIO_RESULTS_DIR=$D/data/results \
  -e ESCOLIO_SQLITE_PATH=$D/data/escolio.sqlite3 -e ESCOLIO_VECTOR_STORE_DIR=$D/data/vector_store \
  -e ESCOLIO_EMBEDDING_MODEL=sentence-transformer:sentence-transformers/paraphrase-multilingual-mpnet-base-v2 \
  -e ESCOLIO_MCP_RAIZ=$D/vista \
  -e ESCOLIO_MCP_INSTRUCOES='Se a pasta da spec tem notes.md, as "Respostas do dono" nele vencem o spec.md.' \
  -e ESCOLIO_MCP_SINONIMOS=$D/repo/scripts/catalogo/sinonimos.json \
  -- <repo>/pipeline/.venv/bin/python -m escolio.mcp
```

- **Modelo de embedding:** use o mesmo da indexação. O servidor responde à conexão na hora e só carrega o modelo na primeira busca (uns 20 s em CPU com a máquina ocupada); as seguintes levam de 0,2 a 0,6 s.
- **Cache do banco:** os ids dos trechos válidos são lidos uma vez e relidos só quando o arquivo SQLite muda (data de modificação ou tamanho), em vez de a cada busca.
- **Chame o executável do venv, não `uv run`.** O `uv run` espera a trava do uv, e o timer de sincronização segura essa trava enquanto reindexa. Uma sessão aberta nessa hora passava dos 30 s que o Claude Code espera e ficava sem o MCP (11/12/2026). Pelo venv, o servidor responde ao `initialize` em uns 3 s.
- **Use `python -m escolio.mcp`, não `escolio mcp serve`.** A CLI importa o Escólio inteiro (chromadb e os outros comandos) antes de responder. Com a máquina a carga 12 em 4 núcleos (Godot e Blender rodando), isso passou dos 30 s de novo (11/12/2026). A entrada `-m` carrega só o SDK do MCP; o resto espera a primeira busca, e um teste garante que continue assim.

## Sinônimos do repositório

`ESCOLIO_MCP_SINONIMOS` aponta para um JSON de grupos de palavras que querem dizer a mesma coisa: `{"grupos": [["vento", "wind", "gust"], ...]}`, ou só a lista. Um caminho relativo vale a partir da raiz. Quando a consulta cita uma palavra ou expressão inteira de um grupo, a busca lexical (BM25) procura também as outras palavras do grupo. O vetor continua com a pergunta como veio, para o sentido não se diluir.

No memory-apartment, o arquivo é o mesmo da busca por nome do jogo (`scripts/catalogo/sinonimos.json`). Para ele chegar ao clone parcial, `ESCOLIO_SYNC_EXTRAS='scripts/catalogo/sinonimos.json'` no ambiente do timer: o arquivo é baixado, mas não entra no índice. Assim existe um só lugar para ensinar vocabulário às duas buscas. Com os 51 grupos de 11/12, as 10 perguntas do teste deram o mesmo resultado (5/10 em 1º lugar). Os grupos cobrem nomes de asset, e os erros são de vocabulário das specs ("iluminação global" ↔ VoxelGI, "parado" ↔ idle). Palavra que faltar entra no grupo quando aparecer no uso real; não foi ajustada contra essas 10 perguntas.

## Primeiro teste com os documentos do memory-apartment (10/12/2026)

- **Corpus:** a vista tem 231 arquivos (os `docs/` e 72 das 180 pastas de `specs/`). A indexação inicial levou 411 s em CPU; a GTX 1060 não serve, porque o torch cu130 não tem kernel para sm_61.
- **Pelo protocolo MCP:** 10 perguntas reais, escritas com outras palavras, cada uma com o conjunto de arquivos que a responde. O certo veio em 1º em 5 e entre os 5 primeiros em 6. A busca leva uns 100 ms depois que o modelo carrega.
- **Os erros são de vocabulário:** "iluminação global" não acha "VoxelGI", e as duas pastas 090 se confundem.
- **Estratégias:** híbrida 5/10 em 1º, lexical 6/10, vetorial 4/10. Com 10 perguntas, é empate.
- **Perguntas sem resposta no corpus** devolvem trechos com score igual ao das certas. Por isso a abstenção fica com o agente.

O ajuste (modelo de embedding, reranker, pesos do RRF) espera o dataset do uso real.

## Próximos passos (fora deste PR)

- Outros formatos (DOCX, XLSX, PPTX, HTML) por um conversor para Markdown antes da ingestão, como o MarkItDown, guardando o arquivo original como fonte.
- Código-fonte em trechos por função ou classe, se fizer falta.
