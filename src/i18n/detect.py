"""Descobre em que idioma o cliente escreveu, sem chamar modelo nenhum.

Só dois idiomas, mensagens curtas e um custo assimétrico: trocar o idioma de quem não
pediu irrita mais do que manter o anterior por um turno. Por isso o detector se abstém
quando não há sinal claro ("ok", "10k", "CLT", "USD", "no"), e quem chama mantém o idioma
que a conversa já tinha.
"""

import re

from src.i18n.catalog import Locale
from src.utils.text_normalizer import normalize_text

# Só palavras que NÃO existem no outro idioma depois de tirar os acentos. Ficaram de fora
# de propósito: "no" (em + o), "a", "me", "do", "as", "for" (verbo ser/ir), "real", "total", "data", "use", "come" e as que os brasileiros usam no dia
# a dia: "ok", "bye", "hey", "yes", "top", "show", "score", "app", "home office".
_ENGLISH = frozenset(
    """
    the my your what whats what's is are was i im i'm id i'd ill i'll ive i've you we they it its it's
    want would like need could should can can't cant don't dont doesn't didn't how much many when where
    why who which this that these those and with from about have has had get give tell please
    thanks thank hello hi morning afternoon evening
    limit increase raise higher lower credit rate rates exchange dollar dollars pound pounds
    income earn earning salary make month monthly expenses spend spending rent kids kid children child
    dependents debt debts loan loans employed unemployed employee freelancer self-employed job work working
    account open create sign signup register birth birthday born name back stop never nothing none
    sure course right wrong correct english portuguese
    update profile interview improve check see know ask help today yesterday tomorrow not
    thousand hundred million twenty thirty forty fifty sixty seventy eighty ninety ten eleven twelve
    two three four five six seven eight nine
    january february march april may june july august september october november december
    """.split()
)

_PORTUGUESE = frozenset(
    """
    o os um uma uns umas meu minha meus minhas seu sua seus suas qual quais quanto quanta quantos quantas
    que eu voce vc voces ele ela nos isso isto esse essa este esta aquele
    quero queria preciso gostaria posso pode poderia consegue tenho tem ter sou estou esta sao ser
    nao sim obrigado obrigada valeu oi ola bom boa dia tarde noite tudo bem tchau
    limite aumentar aumento credito cotacao cambio dolar dolares libra libras moeda moedas
    renda ganho recebo salario gasto gastos despesa despesas aluguel filho filhos filha filhas
    dependente dependentes divida dividas devo emprestimo desempregado desempregada autonomo autonoma
    conta criar abrir cadastro cadastrar nome nascimento nasci voltar cancelar parar sair
    para pra pro por com sem de da das dos na nas ao aos em mais menos agora hoje ontem amanha
    mil milhao milhoes reais cem duzentos trezentos vinte trinta quarenta cinquenta dez
    dois duas tres quatro cinco sete oito nove
    janeiro fevereiro marco abril maio junho julho agosto setembro outubro novembro dezembro
    ingles portugues atualizar perfil entrevista melhorar ver saber ajuda ajudar falar fala
    """.split()
)

_ASK_ENGLISH = re.compile(
    r"^(in\s+)?english(\s+please)?$"
    r"|\b(speak|talk|answer|reply|respond|switch|change|continue|write)\b.*\benglish\b"
    r"|\bdo you (speak|understand) english\b"
    r"|\b(fala|fale|falar|falo|responde|responda|responder|muda|mude|mudar|troca|trocar|continuar)\b.*\bingles\b"
    r"|^(em\s+)?ingles(\s+por favor)?$"
)

_ASK_PORTUGUESE = re.compile(
    r"^(in\s+)?portuguese(\s+please)?$"
    r"|\b(speak|talk|answer|reply|respond|switch|change|continue|write)\b.*\bportuguese\b"
    r"|\bdo you (speak|understand) portuguese\b"
    r"|\b(fala|fale|falar|falo|responde|responda|responder|muda|mude|mudar|troca|trocar|continuar)\b.*\bportugues\b"
    r"|^(em\s+)?portugues(\s+por favor)?$"
)

_WORD = re.compile(r"[a-z]+(?:['\-][a-z]+)*")


def _words(text: str) -> list[str]:
    return _WORD.findall(normalize_text(text).replace("’", "'"))


def requested_language(text: str) -> Locale | None:
    """O cliente PEDIU um idioma ("pode falar em inglês?", "switch to portuguese")."""
    normalized = re.sub(r"[^\w\s']", " ", normalize_text(text)).strip()
    normalized = re.sub(r"\s+", " ", normalized)
    if _ASK_ENGLISH.search(normalized):
        return "en"
    if _ASK_PORTUGUESE.search(normalized):
        return "pt-BR"
    return None


def detect_language(text: str) -> Locale | None:
    """Idioma em que a mensagem foi escrita, ou `None` quando não há sinal claro."""
    words = _words(text)
    if not words:
        return None

    english = sum(1 for word in words if word in _ENGLISH)
    portuguese = sum(1 for word in words if word in _PORTUGUESE)

    if english > portuguese:
        return "en"
    if portuguese > english:
        return "pt-BR"
    return None
