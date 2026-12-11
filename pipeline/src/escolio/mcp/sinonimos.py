"""Sinônimos do repositório na busca lexical: "iluminação global" também procura "voxelgi", "sdfgi"...

O arquivo é o mesmo que o repositório já mantém para a busca dele (no memory-apartment,
`scripts/catalogo/sinonimos.json`): `{"grupos": [["palavra", "word", "NomeDeClasse"], ...]}` ou só a lista de grupos.
Só a parte lexical (BM25) recebe as palavras a mais; o vetor continua com a pergunta como veio, sem diluir o sentido.
"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path

Grupos = tuple[frozenset[str], ...]


def normalizar(texto: str) -> str:
    sem_acento = unicodedata.normalize('NFKD', texto).encode('ascii', 'ignore').decode('ascii')
    return ' '.join(re.findall(r'[0-9a-z]+', sem_acento.lower()))


def carregar(caminho: Path | None) -> Grupos:
    """Grupos normalizados; arquivo ausente ou ilegível vira nenhum grupo (a busca segue sem sinônimos)."""
    if caminho is None or not caminho.is_file():
        return ()
    try:
        dados = json.loads(caminho.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return ()
    lista = dados.get('grupos', []) if isinstance(dados, dict) else dados
    grupos = []
    for grupo in lista if isinstance(lista, list) else []:
        if not isinstance(grupo, list):
            continue
        palavras = frozenset(p for p in (normalizar(str(item)) for item in grupo) if p)
        if len(palavras) > 1:
            grupos.append(palavras)
    return tuple(grupos)


def expandir(consulta: str, grupos: Grupos) -> str:
    """A consulta mais as palavras dos grupos que ela cita (palavra inteira ou expressão inteira), sem repetir."""
    if not grupos:
        return consulta
    texto = f' {normalizar(consulta)} '
    extras: list[str] = []
    for grupo in grupos:
        if any(f' {palavra} ' in texto for palavra in grupo):
            for palavra in sorted(grupo):
                if f' {palavra} ' not in texto:
                    texto += f'{palavra} '
                    extras.append(palavra)
    return f'{consulta} {" ".join(extras)}' if extras else consulta
