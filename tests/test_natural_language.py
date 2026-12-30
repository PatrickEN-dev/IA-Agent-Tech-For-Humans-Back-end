"""
Testes para as funcionalidades de processamento de linguagem natural.

Testa a extração de valores, normalização de texto e parsing
de respostas em linguagem natural.
"""

import pytest

from src.conversation.flows.interview_texts import explain_question
from src.nlu.profile import read_answer
from src.utils.text_normalizer import (
    extract_cpf_from_text,
    normalize_text,
    parse_boolean_response,
    parse_date_from_text,
    remove_accents,
)
from src.utils.value_extractor import (
    extract_currency_code,
    extract_employment_type,
    extract_integer,
    extract_monetary_value,
)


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
        assert extract_cpf_from_text("12345678909") == "12345678909"

        assert extract_cpf_from_text("123.456.789-09") == "12345678909"

        assert extract_cpf_from_text("123 456 789 09") == "12345678909"

        assert extract_cpf_from_text("meu cpf é 123.456.789-09") == "12345678909"
        assert extract_cpf_from_text("o cpf 12345678909 aqui") == "12345678909"

        assert extract_cpf_from_text("não sei meu cpf") is None
        assert extract_cpf_from_text("12345") is None

    def test_parse_boolean_response_affirmative(self):
        assert parse_boolean_response("sim") is True
        assert parse_boolean_response("Sim") is True
        assert parse_boolean_response("SIM") is True
        assert parse_boolean_response("s") is True
        assert parse_boolean_response("yes") is True
        assert parse_boolean_response("verdade") is True
        assert parse_boolean_response("com certeza") is True
        assert parse_boolean_response("claro") is True
        assert parse_boolean_response("tenho sim") is True
        assert parse_boolean_response("infelizmente sim") is True

    def test_parse_boolean_response_negative(self):
        assert parse_boolean_response("não") is False
        assert parse_boolean_response("nao") is False
        assert parse_boolean_response("Não") is False
        assert parse_boolean_response("NAO") is False
        # "n" e "no" sozinhos são muito ambíguos em português, retornam None
        assert parse_boolean_response("nunca") is False
        assert parse_boolean_response("nenhum") is False
        assert parse_boolean_response("zero") is False
        assert parse_boolean_response("sem dividas") is False
        assert parse_boolean_response("estou limpo") is False

    def test_parse_boolean_response_ambiguous(self):
        assert parse_boolean_response("talvez amanhã") is None
        assert parse_boolean_response("não sei") is None
        assert parse_boolean_response("não lembro") is None
        assert parse_boolean_response("olá") is None

    def test_parse_date_from_text_standard_format(self):
        assert parse_date_from_text("15/05/1990") == (15, 5, 1990)
        assert parse_date_from_text("01/12/1985") == (1, 12, 1985)
        assert parse_date_from_text("31/01/2000") == (31, 1, 2000)

    def test_parse_date_from_text_alternative_separators(self):
        assert parse_date_from_text("15-05-1990") == (15, 5, 1990)
        assert parse_date_from_text("15.05.1990") == (15, 5, 1990)

    def test_parse_date_from_text_short_year(self):
        assert parse_date_from_text("15/05/90") == (15, 5, 1990)
        assert parse_date_from_text("15/05/20") == (15, 5, 2020)

    def test_parse_date_from_text_written_month(self):
        assert parse_date_from_text("15 de maio de 1990") == (15, 5, 1990)
        assert parse_date_from_text("1 de janeiro de 2000") == (1, 1, 2000)
        assert parse_date_from_text("31 dezembro 1985") == (31, 12, 1985)

    def test_parse_date_from_text_in_sentence(self):
        assert parse_date_from_text("nasci em 15/05/1990") == (15, 5, 1990)
        assert parse_date_from_text("minha data é 01/01/1980") == (1, 1, 1980)

    def test_parse_date_from_text_invalid(self):
        assert parse_date_from_text("não sei") is None
        assert parse_date_from_text("ontem") is None


class TestValueExtractor:
    """Testes para funções de extração de valores."""

    def test_extract_monetary_value_simple(self):
        assert extract_monetary_value("5000") == 5000.0
        assert extract_monetary_value("10000") == 10000.0
        assert extract_monetary_value("500") == 500.0

    def test_extract_monetary_value_with_k(self):
        assert extract_monetary_value("6k") == 6000.0
        assert extract_monetary_value("6K") == 6000.0
        assert extract_monetary_value("6 k") == 6000.0
        assert extract_monetary_value("10k") == 10000.0
        assert extract_monetary_value("2.5k") == 2500.0

    def test_extract_monetary_value_with_mil(self):
        assert extract_monetary_value("6 mil") == 6000.0
        assert extract_monetary_value("6mil") == 6000.0
        assert extract_monetary_value("dez mil") == 10000.0
        assert extract_monetary_value("cinco mil") == 5000.0

    def test_extract_monetary_value_with_half(self):
        assert extract_monetary_value("5k e meio") == 5500.0
        assert extract_monetary_value("5 mil e meio") == 5500.0

    def test_extract_monetary_value_brazilian_format(self):
        assert extract_monetary_value("5.500,00") == 5500.0
        assert extract_monetary_value("R$ 5.500,00") == 5500.0
        assert extract_monetary_value("10.000,00") == 10000.0

    def test_extract_monetary_value_in_sentence(self):
        assert extract_monetary_value("minha renda é 6k") == 6000.0
        assert extract_monetary_value("ganho perto de 6k") == 6000.0
        assert extract_monetary_value("minha renda chega perto dos 6k") == 6000.0
        assert extract_monetary_value("recebo aproximadamente 8000") == 8000.0
        assert extract_monetary_value("cerca de 5 mil reais") == 5000.0

    def test_extract_monetary_value_invalid(self):
        assert extract_monetary_value("não sei") is None
        assert extract_monetary_value("muita coisa") is None

    def test_extract_integer_simple(self):
        assert extract_integer("2") == 2
        assert extract_integer("0") == 0
        assert extract_integer("10") == 10

    def test_extract_integer_written(self):
        assert extract_integer("dois") == 2
        assert extract_integer("três") == 3
        assert extract_integer("zero") == 0
        assert extract_integer("cinco") == 5

    def test_extract_integer_in_sentence(self):
        assert extract_integer("tenho 3 filhos") == 3
        assert extract_integer("são dois dependentes") == 2

    def test_extract_integer_zero_patterns(self):
        assert extract_integer("nenhum") == 0
        assert extract_integer("não tenho") == 0
        assert extract_integer("sem dependentes") == 0
        assert extract_integer("zero") == 0

    def test_extract_integer_invalid(self):
        assert extract_integer("não sei") is None
        assert extract_integer("vários") is None

    def test_extract_employment_type_clt(self):
        assert extract_employment_type("CLT") == "CLT"
        assert extract_employment_type("clt") == "CLT"
        assert extract_employment_type("carteira assinada") == "CLT"
        assert extract_employment_type("trabalho registrado") == "CLT"
        assert extract_employment_type("sou funcionário") == "CLT"

    def test_extract_employment_type_publico(self):
        assert extract_employment_type("servidor público") == "PUBLICO"
        assert extract_employment_type("funcionário público") == "PUBLICO"
        assert extract_employment_type("concursado") == "PUBLICO"
        assert extract_employment_type("trabalho no governo") == "PUBLICO"

    def test_extract_employment_type_autonomo(self):
        assert extract_employment_type("autônomo") == "AUTONOMO"
        assert extract_employment_type("trabalho por conta própria") == "AUTONOMO"
        assert extract_employment_type("sou freelancer") == "AUTONOMO"
        assert extract_employment_type("profissional liberal") == "AUTONOMO"
        assert extract_employment_type("trabalho como PJ") == "AUTONOMO"

    def test_extract_employment_type_mei(self):
        assert extract_employment_type("MEI") == "MEI"
        assert extract_employment_type("microempreendedor") == "MEI"
        assert extract_employment_type("sou mei") == "MEI"

    def test_extract_employment_type_desempregado(self):
        assert extract_employment_type("desempregado") == "DESEMPREGADO"
        assert extract_employment_type("sem emprego") == "DESEMPREGADO"
        assert extract_employment_type("estou desempregado") == "DESEMPREGADO"
        assert extract_employment_type("não trabalho") == "DESEMPREGADO"

    def test_extract_employment_type_invalid(self):
        assert extract_employment_type("não sei") is None
        assert extract_employment_type("trabalhando") is None

    def test_extract_currency_code_direct(self):
        assert extract_currency_code("USD") == "USD"
        assert extract_currency_code("EUR") == "EUR"
        assert extract_currency_code("GBP") == "GBP"
        assert extract_currency_code("JPY") == "JPY"

    def test_extract_currency_code_by_name(self):
        assert extract_currency_code("dólar") == "USD"
        assert extract_currency_code("dolar") == "USD"
        assert extract_currency_code("euro") == "EUR"
        assert extract_currency_code("libra") == "GBP"
        assert extract_currency_code("iene") == "JPY"

    def test_extract_currency_code_in_sentence(self):
        assert extract_currency_code("quero ver o dólar") == "USD"
        assert extract_currency_code("cotação do euro") == "EUR"
        assert extract_currency_code("quanto está a libra") == "GBP"

    def test_extract_currency_code_invalid(self):
        assert extract_currency_code("não sei") is None
        assert extract_currency_code("moeda") is None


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
