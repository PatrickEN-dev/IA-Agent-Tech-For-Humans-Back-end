"""
Testes para as funcionalidades de processamento de linguagem natural.

Testa a extração de valores, normalização de texto e parsing
de respostas em linguagem natural.
"""

import pytest

from src.conversation.flows.interview_texts import explain_question
from src.nlu.fields import extract_dependents, extract_employment
from src.nlu.profile import read_answer
from src.nlu.text import normalize_text, remove_accents
from tests.nlu_helpers import cpf_in, currencies_in, date_in, money_in, yes_or_no


class TestTextNormalizer:
    """Testes para funções de normalização de texto."""

    def test_remove_accents(self):
        assert remove_accents("ação") == "acao"
        assert remove_accents("café") == "cafe"
        assert remove_accents("não") == "nao"
        assert remove_accents("Olá mundo!") == "Ola mundo!"

    def test_normalize_text(self):
        assert normalize_text("  Olá   Mundo  ") == "ola mundo"
        assert normalize_text("TESTE") == "teste"
        assert normalize_text("Açúcar") == "acucar"

    def test_extract_cpf_from_text(self):
        assert cpf_in("12345678909") == "12345678909"

        assert cpf_in("123.456.789-09") == "12345678909"

        assert cpf_in("123 456 789 09") == "12345678909"

        assert cpf_in("meu cpf é 123.456.789-09") == "12345678909"
        assert cpf_in("o cpf 12345678909 aqui") == "12345678909"

        assert cpf_in("não sei meu cpf") is None
        assert cpf_in("12345") is None

    def test_parse_boolean_response_affirmative(self):
        assert yes_or_no("sim") is True
        assert yes_or_no("Sim") is True
        assert yes_or_no("SIM") is True
        assert yes_or_no("s") is True
        assert yes_or_no("yes") is True
        assert yes_or_no("verdade") is True
        assert yes_or_no("com certeza") is True
        assert yes_or_no("claro") is True
        assert yes_or_no("tenho sim") is True
        assert yes_or_no("infelizmente sim") is True

    def test_parse_boolean_response_negative(self):
        assert yes_or_no("não") is False
        assert yes_or_no("nao") is False
        assert yes_or_no("Não") is False
        assert yes_or_no("NAO") is False
        # "n" e "no" sozinhos são muito ambíguos em português, retornam None
        assert yes_or_no("nunca") is False
        assert yes_or_no("nenhum") is False
        assert yes_or_no("zero") is False
        assert yes_or_no("sem dividas") is False
        assert yes_or_no("estou limpo") is False

    def test_parse_boolean_response_ambiguous(self):
        assert yes_or_no("talvez amanhã") is None
        assert yes_or_no("não sei") is None
        assert yes_or_no("não lembro") is None
        assert yes_or_no("olá") is None

    def test_parse_date_from_text_standard_format(self):
        assert date_in("15/05/1990") == (15, 5, 1990)
        assert date_in("01/12/1985") == (1, 12, 1985)
        assert date_in("31/01/2000") == (31, 1, 2000)

    def test_parse_date_from_text_alternative_separators(self):
        assert date_in("15-05-1990") == (15, 5, 1990)
        assert date_in("15.05.1990") == (15, 5, 1990)

    def test_parse_date_from_text_short_year(self):
        assert date_in("15/05/90") == (15, 5, 1990)
        assert date_in("15/05/20") == (15, 5, 2020)

    def test_parse_date_from_text_written_month(self):
        assert date_in("15 de maio de 1990") == (15, 5, 1990)
        assert date_in("1 de janeiro de 2000") == (1, 1, 2000)
        assert date_in("31 dezembro 1985") == (31, 12, 1985)

    def test_parse_date_from_text_in_sentence(self):
        assert date_in("nasci em 15/05/1990") == (15, 5, 1990)
        assert date_in("minha data é 01/01/1980") == (1, 1, 1980)

    def test_parse_date_from_text_invalid(self):
        assert date_in("não sei") is None
        assert date_in("ontem") is None


class TestValueExtractor:
    """Testes para funções de extração de valores."""

    def test_extract_monetary_value_simple(self):
        assert money_in("5000") == 5000.0
        assert money_in("10000") == 10000.0
        assert money_in("500") == 500.0

    def test_extract_monetary_value_with_k(self):
        assert money_in("6k") == 6000.0
        assert money_in("6K") == 6000.0
        assert money_in("6 k") == 6000.0
        assert money_in("10k") == 10000.0
        assert money_in("2.5k") == 2500.0

    def test_extract_monetary_value_with_mil(self):
        assert money_in("6 mil") == 6000.0
        assert money_in("6mil") == 6000.0
        assert money_in("dez mil") == 10000.0
        assert money_in("cinco mil") == 5000.0

    def test_extract_monetary_value_with_half(self):
        assert money_in("5k e meio") == 5500.0
        assert money_in("5 mil e meio") == 5500.0

    def test_extract_monetary_value_brazilian_format(self):
        assert money_in("5.500,00") == 5500.0
        assert money_in("R$ 5.500,00") == 5500.0
        assert money_in("10.000,00") == 10000.0

    def test_extract_monetary_value_in_sentence(self):
        assert money_in("minha renda é 6k") == 6000.0
        assert money_in("ganho perto de 6k") == 6000.0
        assert money_in("minha renda chega perto dos 6k") == 6000.0
        assert money_in("recebo aproximadamente 8000") == 8000.0
        assert money_in("cerca de 5 mil reais") == 5000.0

    def test_extract_monetary_value_invalid(self):
        assert money_in("não sei") is None
        assert money_in("muita coisa") is None

    def test_extract_integer_simple(self):
        assert extract_dependents("2") == 2
        assert extract_dependents("0") == 0
        assert extract_dependents("10") == 10

    def test_extract_integer_written(self):
        assert extract_dependents("dois") == 2
        assert extract_dependents("três") == 3
        assert extract_dependents("zero") == 0
        assert extract_dependents("cinco") == 5

    def test_extract_integer_in_sentence(self):
        assert extract_dependents("tenho 3 filhos") == 3
        assert extract_dependents("são dois dependentes") == 2

    def test_extract_integer_zero_patterns(self):
        assert extract_dependents("nenhum") == 0
        assert extract_dependents("não tenho") == 0
        assert extract_dependents("sem dependentes") == 0
        assert extract_dependents("zero") == 0

    def test_extract_integer_invalid(self):
        assert extract_dependents("não sei") is None
        assert extract_dependents("vários") is None

    def test_extract_employment_type_clt(self):
        assert extract_employment("CLT") == "CLT"
        assert extract_employment("clt") == "CLT"
        assert extract_employment("carteira assinada") == "CLT"
        assert extract_employment("trabalho registrado") == "CLT"
        assert extract_employment("sou funcionário") == "CLT"

    def test_extract_employment_type_publico(self):
        assert extract_employment("servidor público") == "PUBLICO"
        assert extract_employment("funcionário público") == "PUBLICO"
        assert extract_employment("concursado") == "PUBLICO"
        assert extract_employment("trabalho no governo") == "PUBLICO"

    def test_extract_employment_type_autonomo(self):
        assert extract_employment("autônomo") == "AUTONOMO"
        assert extract_employment("trabalho por conta própria") == "AUTONOMO"
        assert extract_employment("sou freelancer") == "AUTONOMO"
        assert extract_employment("profissional liberal") == "AUTONOMO"
        assert extract_employment("trabalho como PJ") == "AUTONOMO"

    def test_extract_employment_type_mei(self):
        assert extract_employment("MEI") == "MEI"
        assert extract_employment("microempreendedor") == "MEI"
        assert extract_employment("sou mei") == "MEI"

    def test_extract_employment_type_desempregado(self):
        assert extract_employment("desempregado") == "DESEMPREGADO"
        assert extract_employment("sem emprego") == "DESEMPREGADO"
        assert extract_employment("estou desempregado") == "DESEMPREGADO"
        assert extract_employment("não trabalho") == "DESEMPREGADO"

    def test_extract_employment_type_invalid(self):
        assert extract_employment("não sei") is None
        assert extract_employment("trabalhando") is None

    def test_extract_currency_code_direct(self):
        assert currencies_in("USD")[0] == "USD"
        assert currencies_in("EUR")[0] == "EUR"
        assert currencies_in("GBP")[0] == "GBP"
        assert currencies_in("JPY")[0] == "JPY"

    def test_extract_currency_code_by_name(self):
        assert currencies_in("dólar")[0] == "USD"
        assert currencies_in("dolar")[0] == "USD"
        assert currencies_in("euro")[0] == "EUR"
        assert currencies_in("libra")[0] == "GBP"
        assert currencies_in("iene")[0] == "JPY"

    def test_extract_currency_code_in_sentence(self):
        assert currencies_in("quero ver o dólar")[0] == "USD"
        assert currencies_in("cotação do euro")[0] == "EUR"
        assert currencies_in("quanto está a libra")[0] == "GBP"

    def test_extract_currency_code_invalid(self):
        assert currencies_in("não sei") == []
        assert currencies_in("moeda") == []


# ------------------------------------------------------------------ respostas da entrevista


@pytest.mark.parametrize(
    ("asked", "text", "expected"),
    [
        ("renda_mensal", "6000", 6000),
        ("renda_mensal", "6k", 6000),
        ("renda_mensal", "minha renda é perto de 6k", 6000),
        ("renda_mensal", "minha renda chega perto dos 6k", 6000),
        ("renda_mensal", "ganho uns 8 mil por mês", 8000),
        ("renda_mensal", "mais ou menos 5000", 5000),
        ("renda_mensal", "cerca de R$ 10.000,00", 10000),
        ("renda_mensal", "aproximadamente 7k", 7000),
        ("renda_mensal", "muita coisa", None),
        ("renda_mensal", "não sei", None),
        ("despesas", "3000", 3000),
        ("despesas", "2k", 2000),
        ("tipo_emprego", "carteira assinada", "CLT"),
        ("tipo_emprego", "trabalho de carteira assinada", "CLT"),
        ("tipo_emprego", "sou funcionario", "CLT"),
        ("tipo_emprego", "sou servidor publico federal", "PUBLICO"),
        ("tipo_emprego", "sou autônomo", "AUTONOMO"),
        ("tipo_emprego", "trabalho como freelancer", "AUTONOMO"),
        ("tipo_emprego", "tenho um MEI", "MEI"),
        ("tipo_emprego", "estou desempregado no momento", "DESEMPREGADO"),
        ("tipo_emprego", "trabalho em empresa privada", "FORMAL"),
        ("tipo_emprego", "não sei", None),
        ("num_dependentes", "2", 2),
        ("num_dependentes", "zero", 0),
        ("num_dependentes", "nenhum", 0),
        ("num_dependentes", "não tenho dependentes", 0),
        ("num_dependentes", "tenho dois filhos", 2),
        ("num_dependentes", "tenho 2 filhos", 2),
        ("num_dependentes", "são três pessoas", 3),
        # A resposta inteira é a lista de pessoas.
        ("num_dependentes", "minha esposa e dois filhos", 3),
        ("tem_dividas", "sim", True),
        ("tem_dividas", "sim, tenho algumas", True),
        ("tem_dividas", "infelizmente sim", True),
        ("tem_dividas", "tenho cartao atrasado", True),
        ("tem_dividas", "não", False),
        ("tem_dividas", "nao tenho", False),
        ("tem_dividas", "estou limpo", False),
        ("tem_dividas", "tudo pago", False),
        ("tem_dividas", "nao sei", None),
    ],
)
def test_an_answer_goes_to_the_field_that_was_asked(asked, text, expected) -> None:
    assert getattr(read_answer(asked, text), asked) == expected


@pytest.mark.parametrize(
    ("asked", "text", "says"),
    [
        ("renda_mensal", "nao sei exatamente", "aproximado"),
        ("tipo_emprego", "como assim?", "CLT"),
        ("num_dependentes", "nao sei", "financeiramente"),
        ("tem_dividas", "nao lembro", "cartão"),
    ],
)
def test_who_does_not_know_the_answer_gets_help_and_not_the_question_again(asked, text, says) -> None:
    assert says in explain_question(asked, text)
