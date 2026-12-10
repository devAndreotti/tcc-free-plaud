"""O reparo de OCR do normalizador não pode colar palavras de texto digitado em português."""

import re

import pytest

from escolio.notes.normalizer import normalize_text


@pytest.mark.parametrize(
    'texto',
    [
        'O tópico vai ter 12 partições e ela não há de mudar.',
        'Ele vai ser o líder e eu vou ir lá, mas só se já deu tempo.',
        'A gente só vai pra lá se o pé der, foi falta de aviso.',
        'A Ana concordou e o Bruno lembrou do prazo.',
        'A API antiga roda num CPU Intel com 16 GB RAM e o CSV está pronto.',
        'Conforme o Anexo II e o ANEXO I — ESPECIFICAÇÕES TÉCNICAS.',
        '    text = "".join(c for c in text if unicodedata.category(c) != "Mn")',
    ],
)
def test_regressao_texto_digitado_mantem_as_palavras(texto: str) -> None:
    palavras = re.compile(r'[A-Za-zÀ-ÿ]+')
    assert palavras.findall(normalize_text(texto)) == palavras.findall(texto)


@pytest.mark.parametrize(
    ('ocr', 'esperado'),
    [
        ('RELA TÓRIO DE AVALI AÇÃO', 'RELATÓRIO DE AVALIAÇÃO'),
        ('1. OBJ ETIVO', '1. OBJETIVO'),
    ],
)
def test_titulo_de_ocr_quebrado_continua_reparado(ocr: str, esperado: str) -> None:
    assert normalize_text(ocr) == esperado
