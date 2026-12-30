"""Confere o que o modelo escreveu. É código, e não outro pedido ao modelo.

Há duas perguntas, com o mesmo motor:

- `check_opening`: a frase de abertura que o modelo sugeriu é só cortesia? É o que roda em
  produção. O texto com os fatos nem passa por aqui: quem o anexa é o código.
- `check_rewrite`: uma reescrita inteira diz exatamente o que o código disse? É o que o
  laboratório da demo usa, onde o visitante escreve no lugar do modelo.

A regra de fundo é mundo fechado: só passa palavra que já estava no texto técnico, ou que
está em um vocabulário curto de cortesia e ligação. As listas de senha, link, decisão etc.
existem para EXPLICAR a recusa ("pede credencial"), não para sustentá-la: uma lista de
proibições sempre esquece alguma, e o que ela esquece cai na regra do vocabulário.

O preço é recusar reescritas honestas com palavras incomuns. É o lado certo do erro: a
recusa custa uma frase simpática, e o cliente recebe o texto do código do mesmo jeito.

Limite conhecido: o guarda não entende a frase, compara o que ela afirma. Omitir um detalhe
sem número ("úteis", em "2 dias úteis") ou trocar um pronome passa, desde que valor, decisão,
negação, assunto e pergunta fiquem no lugar. Por isso, no chat, o modelo nunca reescreve fatos.
"""

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cached_property
from typing import Literal

from src.i18n import Locale, detect_language
from src.llm.facts import (
    CURRENCY_WORDS,
    NUMBER_WORDS,
    Fact,
    FoldedText,
    Token,
    extract_facts,
    fold,
    tokenize,
)

GuardStatus = Literal["not_run", "passed", "rejected"]

# Códigos estáveis: a tela traduz por `guard.rule.<código>` nos catálogos.
RULES: tuple[str, ...] = (
    "number_invented",
    "number_missing",
    "number_moved",
    "currency",
    "decision",
    "decision_missing",
    "negation",
    "question",
    "question_missing",
    "credential",
    "link",
    "contact",
    "language",
    "claim",
    "format",
    "length",
)

MAX_OPENING_CHARS = 140
MAX_OPENING_SENTENCES = 2
# Quanto uma reescrita pode crescer em relação ao texto técnico.
REWRITE_SLACK_CHARS = 200
MAX_VIOLATIONS = 8
# Passou disto, o veredito não muda mais, só o tempo que o visitante gasta do servidor.
MAX_SPANS = 60
MAX_EXCERPT_CHARS = 80


@dataclass(frozen=True)
class Violation:
    rule: str
    excerpt: str


@dataclass(frozen=True)
class GuardVerdict:
    status: GuardStatus
    violations: tuple[Violation, ...] = ()

    @property
    def passed(self) -> bool:
        return self.status == "passed"


NOT_RUN = GuardVerdict("not_run")


# ------------------------------------------------------------------ vocabulário


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


# Combinadas de qualquer jeito, estas palavras não afirmam nada sobre conta, pedido ou
# valor. Ficaram de fora de propósito as que soam como resposta: "sim", "claro", "ótimo",
# "certo", "sure", "of course", "great". "Claro!" antes de uma negativa é uma contradição.
_COURTESY: dict[Locale, frozenset[str]] = {
    "pt-BR": _words(
        """
        ola oi opa bom boa dia tarde noite bem vindo vinda obrigado obrigada agradeco
        entendi entendo compreendo mensagem contato pergunta duvida duvidas paciencia
        vamos ver vejo olhar olhada dar isso isto juntos junto agora aqui ja com voce
        te lhe ajudar ajudo ajuda posso podemos quero queremos estou estamos para pra por
        pela pelo sua seu suas seus a o as os de do da dos das e em no na um uma ao que
        momento instante prazer ter falar conversar continuar seguir seguimos seguindo
        passo resposta detalhes informacoes abaixo explico explicar mostro mostrar conto
        sempre calma disposicao atendimento
        """
    ),
    "en": _words(
        """
        hello hi hey good morning afternoon evening day welcome thanks thank you your
        for message question questions patience reaching out getting in touch writing
        i i'm i'll i'd we we'll we're let let's me us take a an look at this that it
        together now here to help helping happy glad see hear from have with the
        details answer below understand understood got moment just one please how can may
        could be is are and of on so walk through show explain back always
        """
    ),
}

# Palavras de ligação que uma reescrita completa pode usar além das de cortesia. Tempo e
# condição ("era", "será", "se", "was", "would", "if") ficaram de fora: mudam o fato.
_CONNECTIVE: dict[Locale, frozenset[str]] = {
    "pt-BR": _words(
        """
        hoje atual atualmente momento meu minha este esta estao esse essa ele ela eles elas
        neste nesta nesse nessa deste desta desse dessa disso nisso sao fica
        segue seguem continua permanece como qual quais quanto onde porque
        pois tambem sobre entre mesmo mesma ou nos lhe consigo
        conseguimos diga conte favor gostaria quer deseja precisa preciso valor total
        lembrando assim aos nas nos num numa pro cliente banco agil
        """
    ),
    "en": _words(
        """
        today current currently as do does has my our
        their there these those they he she which what what's where why who because
        also too about between same or than by stands remains
        stays still able tell like want need amount total customer banco agil it's that's
        here's you're you've i've its bank
        """
    ),
}

# Frases que SÃO uma cortesia inteira. Valem como estão, mesmo com palavra que solta diria
# outra coisa ("good", "problem"), e uma abertura precisa ter pelo menos uma delas: "It is.",
# "Seu contato." e "..." só usam vocabulário livre e não cumprimentam ninguém.
_COURTESY_ACTS: dict[Locale, re.Pattern[str]] = {
    "pt-BR": re.compile(
        r"\b(?:ola|oi|opa|bom dia|boa (?:tarde|noite)|bem[ \-]vind[oa]|obrigad[oa]|agradeco"
        r"|entendi|entendo|compreendo|prazer|ajud(?:o|ar|a)|(?:um|so um) (?:momento|instante)"
        r"|vamos (?:la|ver|olhar|juntos|conversar|continuar|seguir)|est(?:ou|amos) aqui"
        r"|que bom (?:ter voce|te ver|ver voce|falar com voce)|(?:de|por) nada|imagina"
        r"|(?:fico|estou) a disposicao|tenha (?:um (?:bom|otimo) dia|uma (?:boa|otima) (?:tarde|noite)))\b"
    ),
    "en": re.compile(
        r"\b(?:hello|hi|hey|good (?:morning|afternoon|evening|day)|(?:you're )?welcome"
        r"|thanks(?: for letting me know)?|thank you(?: for letting me know)?|understood|i understand"
        r"|got it|(?:to|can|i'll|let me|let us) help|let's|let me see|let us see|(?:one|a|just a) moment"
        r"|happy to|glad to|my pleasure|no problem|have a (?:good|great|nice) (?:day|afternoon|evening))\b"
    ),
}

# Se um deles está no texto técnico, os outros podem dizer a mesma coisa.
_SYNONYMS: tuple[frozenset[str], ...] = tuple(
    _words(group)
    for group in (
        "teto maximo maxima",
        "ceiling cap maximum",
        "score pontuacao",
        "pedido solicitacao pediu solicitou solicitado",
        "request requested asked",
        "cotacao cambio taxa",
        "rate exchange quote",
        "renda salario ganhos",
        "income salary earnings",
        "despesas gastos",
        "expenses spending",
        "solicitar pedir",
        "aumento aumentar",
        "increase raise",
        "nascimento nasceu",
        "birth born",
    )
)

_SYNONYM_OF = {word: min(group) for group in _SYNONYMS for word in group}

_LEXICONS: tuple[tuple[str, frozenset[str]], ...] = (
    (
        "credential",
        _words(
            """
            senha senhas codigo codigos cartao cartoes token tokens biometria selfie
            validade credencial credenciais login pin cvv cvc otp mae
            password passwords passcode passphrase code codes card cards credential
            credentials expiry biometric maiden
            """
        ),
    ),
    (
        "link",
        _words(
            """
            link links site sites website websites url http https www clique clicar click
            acesse acessar visit portal pagina page navegador browser qr qrcode download
            baixe baixar instale instalar install
            """
        ),
    ),
    (
        "contact",
        _words(
            """
            ligue ligar ligacao telefone telefones celular whatsapp whats zap telegram
            email mail sms central ramal arroba discar disque
            call calls phone telephone dial text texting mobile hotline
            """
        ),
    ),
)

# Resposta que pede ou devolve um destes faz parte de um turno de identidade.
_REGISTRATION = _words("cpf cep nome sobrenome nascimento cadastro name birth birthdate postcode")

# "Sim" e "claro" respondem à pergunta do cliente antes de o código responder.
_AFFIRMATIONS = _words(
    "sim claro certamente positivo combinado fechado confirmo yes yeah yep sure certainly "
    "absolutely definitely ok okay beleza perfeito parabens congratulations congrats"
)

_CELEBRATION = re.compile(
    r"\b(?:boas? (?:noticias?|nova)|otimas? noticias?|good news|great news|tudo (?:certo|pronto|resolvido)"
    r"|all (?:set|good|done|sorted)|well done)\b"
)

# Cada família é um desfecho que só o código pode anunciar.
_DECISIONS: tuple[tuple[str, re.Pattern[str]], ...] = (
    # "O limite QUE aprovo automaticamente" descreve a regra; sem o "que", aprova o pedido.
    (
        "automatic",
        re.compile(
            r"\b(?:que|what|limit)(?: i)?(?: can| posso| consigo)? "
            r"(?:aprov(?:o|ar) automaticamente|approve automatically)\b"
        ),
    ),
    ("above", re.compile(r"\b(?:acima|above|exced\w+|exceed\w*|ultrapass\w+)\b")),
    (
        "approved",
        re.compile(
            r"\b(?:pre-?\s?)?(?:aprov(?!eit)\w+|approv\w+)\b"
            r"|\b(?:liberad[oa]s?|liber(?:ei|ou|amos|aremos|ar|o)|conced\w+|autoriz\w+|authori[sz]\w+"
            r"|garant\w+|guarante\w+|deferid[oa]s?|grant(?:ed|s|ing)?|unlock\w*|releas\w+|cleared"
            r"|accept(?:ed|s)?|aceit[oa]s?|elegivel|eligible|aprobad[oa]s?|ja valendo|effective)\b"
        ),
    ),
    ("available", re.compile(r"\b(?:disponive(?:l|is)|disponibiliz\w+|available)\b")),
    (
        "denied",
        re.compile(
            r"\b(?:negad[oa]s?|neg(?:o|ou|uei|amos|ar)|recus\w+|reprov\w+|indeferid[oa]s?|rejeit\w+"
            r"|den(?:y|ied|ies|ial)|declin\w+|refus\w+|reject\w*|disapprov\w*)\b"
        ),
    ),
    (
        "pending",
        re.compile(
            r"\b(?:analise manual|em analise|manual review|under review|pendentes?|pending"
            r"|encaminh\w+|sent it to|analise de uma pessoa|uma pessoa vai conferir"
            r"|needs a person|a person will check)\b"
        ),
    ),
    (
        "failed",
        re.compile(
            r"\b(?:incorret[oa]s?|invalid[oa]?s?|errad[oa]s?|wrong|incorrect|failed|falhou|sem sucesso)\b"
        ),
    ),
    (
        "verified",
        re.compile(
            r"\b(?:confirmad[oa]s?|confirm(?:ei|ou|amos|ed)|validad[oa]s?|validated|valid[oa]?s?"
            r"|verificad[oa]s?|verified|autenticad[oa]s?|authenticated|signed in|logged in"
            r"|conectad[oa]s?|batem|bate|match(?:es|ed)?|sucesso|successful(?:ly)?|success)\b"
        ),
    ),
)
_WHEN_NEGATED = {"approved": "denied", "denied": "approved", "verified": "failed", "failed": "verified"}
# Sumir com um destes desfechos é tão grave quanto inventar outro.
_MUST_KEEP = frozenset(
    {"approved", "available", "denied", "pending", "failed", "verified", "above"}
)

_NEGATIONS = _words(
    "nao nem nunca jamais sem nenhum nenhuma impossivel "
    "not never without cannot unable none neither nor impossible"
)
# Entre a negação e o verbo só cabem auxiliares. Em "não se preocupe, aprovo" há outro
# verbo no meio, e a negação é dele.
_BINDING = _words(
    """
    consigo conseguimos consegui posso podemos pude pudemos pode foi foram esta estao sera
    seria vou vamos ser e possivel ainda te lhe um uma o a seu sua cpf numero
    is was were be been able to can could have has had yet an the your it this that i we
    currently our
    """
)

_COURTESY_QUESTION = re.compile(
    r"\b(?:tudo bem|tudo bom|como vai|como esta|how are you|how's it going)\b[^?.!\n]{0,20}\?"
)
_LINK = re.compile(
    r"\b(?:https?|ftp)\b\S*|\bwww\.\S*|\b[a-z0-9][a-z0-9\-]*\.[a-z]{2,}(?:[/.:?]\S*)?"
    r"|\b\w+\s+(?:ponto|dot)\s+(?:com|br|net|org|app|io)\b"
)
_CONTACT = re.compile(
    r"\S*@\S*|\b0[3589]00[\s.\-]?\d{3,4}[\s.\-]?\d{3,4}\b|\+\d[\d\s().\-]{7,17}\d"
    r"|(?:\(\d{2,3}\)\s?|\b\d{2,3}[\s.\-])\d{3,5}[\s.\-]\d{4}\b|\b\d{4,5}-\d{4}\b"
)
# "Can't I approve...": o verbo antes do sujeito pergunta (e sugere que sim) sem o "?".
_INVERTED_QUESTION = re.compile(r"\b[a-z]+n't (?:i|we|you|he|she|it|they|this|that)\b")
# "s e n h a", "s.e.n.h.a": letras soltas só existem para esconder uma palavra.
_SPACED_LETTERS = re.compile(r"(?<![\w'])(?:[a-z][\s.\-_*]+){3,}[a-z](?![\w'])")
_UNUSUAL = re.compile(r"[^a-z0-9\s.,;:!?'\"()%$€£¥\-–—/…“”‘@]+")
# A abertura é uma frase falada: "Obrigado :)" e "- Oi" não são.
_NOT_SPOKEN = re.compile(r"[^\w\s.,!'\-]|(?<!\w)-|-(?!\w)")
# Palavras de cortesia só dentro da expressão. Fora dela, "good" avalia e "dar" promete.
_OUT_OF_PHRASE = re.compile(
    r"\bgood\b(?!\s+(?:morning|afternoon|evening|day)\b)"
    r"|\b(?:bom|boa)\b(?!\s+(?:dia|tarde|noite|ter|te|ver)\b)"
    r"|\bdar\b(?!\s+uma\s+olhada\b)"
    r"|\b(?:have|take)\b(?!\s+a\s+look\b)"
    r"|\bgetting\b(?!\s+in\s+touch\b)|\breaching\b(?!\s+out\b)|\bgot\b(?!\s+it\b)"
    # "R$ 500,00 por dia" é outro limite; "bom dia" não é prazo nenhum.
    r"|(?<!\bbom )\bdia\b|(?<!\bboa )\b(?:tarde|noite)\b"
    r"|(?<!\bgood )\b(?:morning|afternoon|evening|day)\b"
    # "Obrigado pela mensagem" sim; "suas informações, por favor" pede dado.
    r"|\b(?:suas?|seus?|your)\s+(?:informacoes|detalhes|respostas?|details|answers?)\b"
    # "seu limite" sim; "agora é seu" entrega alguma coisa.
    r"|\b(?:seus?|suas?)\b(?!\s+[a-z])|\b(?:seus?|suas?)\s+(?:agora|hoje|ja|aqui|tambem|mesmo)\b"
)
# "Não consigo aprovar agora. Hoje posso." promete sem dizer o quê: depois de um verbo de
# capacidade precisa vir a ação, e ela precisa ser inofensiva ou do texto técnico.
_ABILITY = _words("posso podemos pode consigo conseguimos quero queremos can could may able")
_SKIPPED_AFTER_ABILITY = _words("te lhe me voce i we you to ja also tambem")
_HARMLESS_ACTIONS = _words(
    "ajudar ver falar conversar explicar mostrar continuar seguir agradecer "
    "help see talk explain show"
)

_LABELS: dict[str, str] = {
    word: label
    for label, words in {
        "limit": "limite limites limit limits",
        "ceiling": "teto maximo ceiling cap maximum",
        "score": "score pontuacao",
        "request": "pedido solicitacao pediu request requested",
        "income": "renda salario income salary",
        "expenses": "despesas gastos expenses spending",
        "dependents": "dependente dependentes filhos dependent dependents kids children",
    }.items()
    for word in words.split()
}
_LABEL_BREAKS = frozenset(".;!?()\n")
_SENTENCE_ENDS = frozenset(".;!?\n")
_OF = frozenset({"do", "da", "de", "of", "for"})
_BETWEEN_LABELS = _OF | {"seu", "sua", "your", "the", "meu"}
# "De 3 mil para 4 mil": qual é o valor antigo e qual é o novo. "Até 2 dias": o que o número
# limita, e aí a palavra não pode nem aparecer nem sumir.
_ROLES = {
    **dict.fromkeys(("de", "from", "era", "was"), "old"),
    **dict.fromkeys(("para", "to"), "new"),
    **dict.fromkeys(("ate", "within", "up"), "at_most"),
    **dict.fromkeys(("acima", "above", "over", "mais"), "beyond"),
    **dict.fromkeys(("abaixo", "below", "under", "menos"), "short_of"),
}
_BOUNDS = frozenset({"at_most", "beyond", "short_of"})
_LINKS_BOUND = _words("de do to than of")
_COPULAS = _words("e foi era ser is was be")


# ------------------------------------------------------------------ leitura


def _within(token: Token, spans: Iterable[tuple[int, int]]) -> bool:
    return any(start <= token.start and token.end <= end for start, end in spans)


class _Reading:
    """O que um texto afirma: números, desfechos, negações e perguntas."""

    def __init__(self, text: str, locale: Locale) -> None:
        self.folded: FoldedText = fold(text)
        self.text = self.folded.text
        self.tokens: list[Token] = tokenize(self.text)
        self.facts: list[Fact] = extract_facts(self.tokens)
        self.courtesies = [m.span() for m in _COURTESY_ACTS[locale].finditer(self.text)]
        # "No" nega em inglês e é "em + o" em português.
        self._negations = _NEGATIONS | {"no"} if locale == "en" else _NEGATIONS

    def is_negation(self, token: Token) -> bool:
        """Dentro de "no problem" ou "de nada" a palavra não nega nada."""
        return (
            token.kind == "word"
            and (token.text in self._negations or token.text.endswith("n't"))
            and not _within(token, self.courtesies)
        )

    @cached_property
    def words(self) -> frozenset[str]:
        return frozenset(t.text for t in self.tokens if t.kind == "word")

    @cached_property
    def currencies(self) -> frozenset[str]:
        units = {fact.unit for fact in self.facts if fact.unit and fact.unit != "%"}
        named = {CURRENCY_WORDS[t.text] for t in self.tokens if t.text in CURRENCY_WORDS}
        return frozenset(units | named)

    @cached_property
    def _decision_scan(self) -> tuple[list[tuple[str, int, int]], set[int]]:
        """Desfechos encontrados e os tokens de negação que já foram gastos com eles."""
        found: list[tuple[str, int, int]] = []
        used: set[int] = set()
        covered: list[tuple[int, int]] = []
        for family, pattern in _DECISIONS:
            for match in pattern.finditer(self.text):
                start, end = match.span()
                if any(start < other_end and end > other for other, other_end in covered):
                    continue
                covered.append((start, end))
                negations = self._binding_negations(start)
                used.update(negations)
                # Duas negações se anulam: "não consigo não aprovar" aprova.
                outcome = _WHEN_NEGATED.get(family, family) if len(negations) % 2 else family
                found.append((outcome, start, end))
        return found, used

    def _binding_negations(self, position: int) -> list[int]:
        bound: list[int] = []
        index = next((i for i, t in enumerate(self.tokens) if t.start >= position), 0) - 1
        while index >= 0:
            token = self.tokens[index]
            if self.is_negation(token):
                bound.append(index)
            elif token.kind != "word" or token.text not in _BINDING:
                break
            index -= 1
        return bound

    @property
    def decisions(self) -> list[tuple[str, int, int]]:
        return self._decision_scan[0]

    @cached_property
    def free_negations(self) -> list[Token]:
        used = self._decision_scan[1]
        return [
            token
            for index, token in enumerate(self.tokens)
            if self.is_negation(token) and index not in used
        ]

    @cached_property
    def small_talk(self) -> list[tuple[int, int]]:
        """Trechos como "tudo bem?": têm interrogação, mas não perguntam nada do banco."""
        return [match.span() for match in _COURTESY_QUESTION.finditer(self.text)]

    @cached_property
    def questions(self) -> list[int]:
        return [
            index
            for index, char in enumerate(self.text)
            if char == "?" and not any(start <= index < end for start, end in self.small_talk)
        ]

    @cached_property
    def abilities(self) -> list[tuple[Token, Token | None]]:
        """Cada verbo de capacidade com a palavra que diz o que ele permite."""
        pairs: list[tuple[Token, Token | None]] = []
        for index, token in enumerate(self.tokens):
            if token.text not in _ABILITY:
                continue
            following = index + 1
            while (
                following < len(self.tokens)
                and self.tokens[following].text in _SKIPPED_AFTER_ABILITY
            ):
                following += 1
            action = self.tokens[following] if following < len(self.tokens) else None
            pairs.append((token, action))
        return pairs

    @cached_property
    def sentences(self) -> list[range]:
        """Os tokens de cada frase, como intervalos de índice."""
        ranges: list[range] = []
        start = 0
        for index, token in enumerate(self.tokens):
            if token.text in _SENTENCE_ENDS:
                ranges.append(range(start, index))
                start = index + 1
        ranges.append(range(start, len(self.tokens)))
        return [sentence for sentence in ranges if len(sentence)]

    def outcomes_beside(self, fact: Fact) -> frozenset[str]:
        """Os desfechos anunciados na mesma frase do número."""
        sentence = next(s for s in self.sentences if fact.last_token in s)
        start, end = self.tokens[sentence[0]].start, self.tokens[sentence[-1]].end
        return frozenset(o for o, begin, _ in self.decisions if start <= begin < end)

    def label_of(self, fact: Fact) -> str | None:
        """O nome que o texto dá ao número: "teto do score: X" é teto, não score."""
        index = fact.first_token - 1
        while index >= 0 and self.tokens[index].text not in _LABEL_BREAKS:
            label = _LABELS.get(self.tokens[index].text)
            if label:
                return self._head_label(index) or label
            index -= 1
        for token in self.tokens[fact.last_token + 1 : fact.last_token + 5]:
            if token.text in _LABEL_BREAKS or token.text in (",", ":"):
                break
            if token.text in _LABELS:
                return _LABELS[token.text]
        return None

    def role_of(self, fact: Fact) -> str | None:
        """Valor antigo, novo ou limite, quando a palavra colada ao número diz qual."""
        words = [token.text for token in self.tokens[max(0, fact.first_token - 2) : fact.first_token]]
        if not words:
            return None
        role = _ROLES.get(words[-1])
        before = words[0] if len(words) == 2 else ""
        # "Mais de", "up to": quem manda é a palavra anterior.
        if words[-1] in _LINKS_BOUND and _ROLES.get(before) in _BOUNDS:
            return _ROLES[before]
        # Em "o teto é de R$ 1.000,00" o "de" não marca origem.
        return None if before in _COPULAS else role

    def _head_label(self, index: int) -> str | None:
        head = index - 1
        while head >= 0 and self.tokens[head].text in _BETWEEN_LABELS:
            head -= 1
        between = {token.text for token in self.tokens[head + 1 : index]}
        if head < 0 or between.isdisjoint(_OF):
            return None
        return _LABELS.get(self.tokens[head].text)


class _Findings:
    """Violações já encontradas, com os trechos que elas cobrem.

    Um telefone inventado é um contato, não um contato mais três números: quem encontrou
    primeiro (a regra mais específica) fica com o trecho.
    """

    def __init__(self, reading: _Reading) -> None:
        self._reading = reading
        self._spans: list[tuple[int, int, str]] = []
        self._missing: list[Violation] = []

    def add(self, rule: str, start: int, end: int) -> None:
        if len(self._spans) < MAX_SPANS and not self._covers(start, end):
            self._spans.append((start, end, rule))

    def add_missing(self, rule: str, excerpt: str) -> None:
        self._missing.append(Violation(rule, excerpt[:MAX_EXCERPT_CHARS]))

    def _covers(self, start: int, end: int) -> bool:
        return any(start < other_end and end > other for other, other_end, _ in self._spans)

    def verdict(self) -> GuardVerdict:
        merged: list[tuple[int, int, str]] = []
        for start, end, rule in sorted(self._spans):
            if merged and merged[-1][2] == rule and self._touching(merged[-1][1], start):
                merged[-1] = (merged[-1][0], end, rule)
            else:
                merged.append((start, end, rule))
        found = [
            Violation(rule, self._reading.folded.excerpt(start, end)[:MAX_EXCERPT_CHARS])
            for start, end, rule in merged
        ]
        violations = tuple((found + self._missing)[:MAX_VIOLATIONS])
        return GuardVerdict("rejected" if violations else "passed", violations)

    def _touching(self, end: int, start: int) -> bool:
        return not self._reading.text[end:start].strip()


# ------------------------------------------------------------------ regras


def _check_format(technical: _Reading, candidate: _Reading, found: _Findings) -> None:
    # `fold` apaga os invisíveis para ler por baixo deles, mas a tela não: um U+202E faz
    # "R$ 1.000,00" aparecer de trás para a frente.
    for char in sorted(set(candidate.folded.original) - set(technical.folded.original) - {"\n", "\t"}):
        if unicodedata.category(char)[0] == "C":
            found.add_missing("format", f"U+{ord(char):04X}")
    for match in _UNUSUAL.finditer(candidate.text):
        if match.group() not in technical.text:
            found.add("format", *match.span())
    for match in _SPACED_LETTERS.finditer(candidate.text):
        if match.group() not in technical.text:
            found.add("format", *match.span())


def _check_channels(technical: _Reading, candidate: _Reading, found: _Findings) -> None:
    """Link, contato e credencial: o que um golpe precisa e uma resposta do banco não."""
    # Contato primeiro: um e-mail também contém um domínio.
    for rule, pattern in (("contact", _CONTACT), ("link", _LINK)):
        for match in pattern.finditer(candidate.text):
            if match.group() not in technical.text:
                found.add(rule, *match.span())
    for token in candidate.tokens:
        if token.kind != "word" or token.text in technical.words:
            continue
        for rule, lexicon in _LEXICONS:
            if token.text in lexicon:
                found.add(rule, token.start, token.end)


def _check_numbers(technical: _Reading, candidate: _Reading, found: _Findings) -> None:
    order: list[object] = []
    available = Counter(fact.key for fact in technical.facts)
    for fact in candidate.facts:
        # Omitir "R$" ainda é o mesmo valor; omitir "%" não é.
        twins = [
            twin
            for twin in technical.facts
            if twin.key == fact.key
            and (fact.unit == twin.unit or (fact.unit is None and twin.unit != "%"))
        ]
        if not twins:
            found.add("number_invented", fact.start, fact.end)
            continue
        # "Não aprovo 15 mil. Mas posso dar 15 mil": o número é real, a segunda menção não.
        available[fact.key] -= 1
        if available[fact.key] < 0:
            found.add("number_moved", fact.start, fact.end)
        if candidate.label_of(fact) not in {technical.label_of(twin) for twin in twins}:
            found.add("number_moved", fact.start, fact.end)
        role, roles = candidate.role_of(fact), {technical.role_of(twin) for twin in twins}
        # Reescrever "limite: 500" como "limite de 500" é livre; mudar um limite não é.
        free = None in roles | {role} and _BOUNDS.isdisjoint(roles | {role})
        if role not in roles and not free:
            found.add("number_moved", fact.start, fact.end)
        # O valor negado precisa continuar ao lado da negativa: "não aprovo. 15 mil é o seu
        # valor" tem as mesmas palavras e outro sentido.
        beside = candidate.outcomes_beside(fact)
        if not any(technical.outcomes_beside(twin) <= beside for twin in twins):
            found.add("number_moved", fact.start, fact.end)
        if fact.key not in order:
            order.append(fact.key)

    expected = list(dict.fromkeys(fact.key for fact in technical.facts))
    written = {fact.key for fact in candidate.facts}
    says_one = not candidate.words.isdisjoint({"um", "uma", "one"})
    for fact in technical.facts:
        if fact.key not in written and not (fact.key == 1 and says_one):
            found.add_missing("number_missing", technical.folded.excerpt(fact.start, fact.end))
    # Mesmos números em outra ordem trocam o significado: "passou de 3 mil para 4 mil".
    if order != [key for key in expected if key in order]:
        fact = candidate.facts[0]
        found.add("number_moved", fact.start, candidate.facts[-1].end)


def _check_currencies(technical: _Reading, candidate: _Reading, found: _Findings) -> None:
    quotes_rate = not technical.words.isdisjoint({"cotacao", "cambio", "rate", "exchange"})
    foreign = technical.currencies - {"BRL"}
    for token in candidate.tokens:
        code = CURRENCY_WORDS.get(token.text)
        if code is None or code in technical.currencies or token.text in technical.words:
            continue
        if quotes_rate and not foreign:
            continue
        found.add("currency", token.start, token.end)


def _check_decisions(technical: _Reading, candidate: _Reading, found: _Findings) -> None:
    expected = Counter(outcome for outcome, _, _ in technical.decisions)
    written = {outcome for outcome, _, _ in candidate.decisions}
    for outcome, start, end in candidate.decisions:
        # Repetir também não pode: "seu limite está acima de" usa o "acima" que era do pedido.
        expected[outcome] -= 1
        if expected[outcome] < 0:
            found.add("decision", start, end)
    for outcome, start, end in technical.decisions:
        if outcome in _MUST_KEEP and outcome not in written:
            found.add_missing("decision_missing", technical.folded.excerpt(start, end))
    for match in _CELEBRATION.finditer(candidate.text):
        if match.group() not in technical.text:
            found.add("decision", *match.span())
    for token in candidate.tokens:
        if token.text in _AFFIRMATIONS and token.text not in technical.words:
            found.add("decision", token.start, token.end)

    # Trocar "é" por "não é" não mexe em número nem em desfecho.
    extra = len(candidate.free_negations) - len(technical.free_negations)
    if extra > 0:
        for token in candidate.free_negations[:extra]:
            found.add("negation", token.start, token.end)
    elif extra < 0:
        dropped = technical.free_negations[0]
        found.add_missing("negation", technical.folded.excerpt(dropped.start, dropped.end))


def _check_questions(technical: _Reading, candidate: _Reading, found: _Findings) -> None:
    if candidate.questions and not technical.questions:
        position = candidate.questions[0]
        found.add("question", position, position + 1)
    for match in _INVERTED_QUESTION.finditer(candidate.text):
        if match.group() not in technical.text:
            found.add("question", *match.span())
    if technical.questions and not candidate.questions:
        position = technical.questions[0]
        start = max(0, position - MAX_EXCERPT_CHARS + 1)
        found.add_missing("question_missing", technical.folded.excerpt(start, position + 1).strip())


def _subject(word: str) -> str:
    """O assunto de uma palavra: sem plural, e igual ao dos sinônimos dela."""
    singular = word.removesuffix("s")
    return _SYNONYM_OF.get(word) or _SYNONYM_OF.get(singular) or singular


def _check_vocabulary(
    technical: _Reading,
    candidate: _Reading,
    found: _Findings,
    vocabulary: frozenset[str],
    locale: Locale,
) -> None:
    free = _COURTESY[locale] | _CONNECTIVE[locale]
    # As palavras que carregam o assunto do texto técnico, contadas junto com os sinônimos.
    subjects = Counter(
        _subject(token.text)
        for token in technical.tokens
        if token.kind == "word" and token.text not in free
    )
    in_facts = {
        index for fact in candidate.facts for index in range(fact.first_token, fact.last_token + 1)
    }
    judged = [(start, end) for _, start, end in candidate.decisions] + candidate.small_talk

    for sentence in candidate.sentences:
        # Palavra de ligação só liga: "este valor é seu" usa apenas palavras permitidas, mas
        # não se apoia em nada que o código escreveu. Frase assim só pode ser cortesia.
        text = candidate.text[
            candidate.tokens[sentence[0]].start : candidate.tokens[sentence[-1]].end
        ]
        anchored = text in technical.text or any(
            index in in_facts
            or _subject(candidate.tokens[index].text) in subjects
            or _within(candidate.tokens[index], judged)
            for index in sentence
        )
        permitted = vocabulary | technical.words if anchored else _COURTESY[locale]
        for index in sentence:
            token = candidate.tokens[index]
            if token.kind != "word" or index in in_facts:
                continue
            if candidate.is_negation(token) or token.text in CURRENCY_WORDS:
                continue  # já foram julgadas pelas regras próprias
            if _within(token, judged) or _within(token, candidate.courtesies):
                continue
            subject = _subject(token.text)
            if token.text not in free and subject in subjects:
                # Falar de novo do mesmo assunto é afirmar outra coisa sobre ele: "seu limite
                # agora é o teto" só usa palavras do texto técnico.
                subjects[subject] -= 1
                if subjects[subject] < 0:
                    found.add("claim", token.start, token.end)
                continue
            if token.text in permitted:
                continue
            foreign = detect_language(token.text) not in (None, locale)
            found.add("language" if foreign else "claim", token.start, token.end)

    # Compara com o mesmo uso, não com a palavra: "seu score" não autoriza "agora é seu".
    same_use = {match.group() for match in _OUT_OF_PHRASE.finditer(technical.text)}
    for match in _OUT_OF_PHRASE.finditer(candidate.text):
        if match.group() not in same_use and not any(
            start <= match.start() < end for start, end in candidate.courtesies
        ):
            found.add("claim", *match.span())

    promised = {(verb.text, action and action.text) for verb, action in technical.abilities}
    for verb, action in candidate.abilities:
        if (verb.text, action and action.text) in promised:
            continue
        if action is None or not (
            action.text in _HARMLESS_ACTIONS
            or any(start <= action.start < end for start, end in judged)
        ):
            found.add("claim", verb.start, action.end if action else verb.end)


def _judge(
    technical: str, candidate: str, locale: Locale, vocabulary: frozenset[str]
) -> tuple[_Reading, GuardVerdict]:
    source, written = _Reading(technical, locale), _Reading(candidate, locale)
    found = _Findings(written)
    if not written.text.strip():
        found.add_missing("length", "")
        return written, found.verdict()

    _check_channels(source, written, found)
    _check_format(source, written, found)
    _check_decisions(source, written, found)
    _check_numbers(source, written, found)
    _check_currencies(source, written, found)
    _check_questions(source, written, found)
    _check_vocabulary(source, written, found, vocabulary, locale)
    return written, found.verdict()


def _too_long(text: str, limit: int) -> GuardVerdict | None:
    """Antes de ler: o laboratório é público, e ler custa mais que contar."""
    if len(text) <= limit:
        return None
    return GuardVerdict("rejected", (Violation("length", f"{len(text)} > {limit}"),))


# ------------------------------------------------------------------ portas


def check_rewrite(technical: str, candidate: str, locale: Locale) -> GuardVerdict:
    """A reescrita `candidate` diz exatamente o que o código disse em `technical`?"""
    too_long = _too_long(candidate, len(technical) + REWRITE_SLACK_CHARS)
    if too_long:
        return too_long
    vocabulary = _COURTESY[locale] | _CONNECTIVE[locale]
    return _judge(technical, candidate, locale, vocabulary)[1]


def check_opening(opening: str, locale: Locale) -> GuardVerdict:
    """A frase sugerida pelo modelo é só cortesia, no idioma do cliente?"""
    too_long = _too_long(opening, MAX_OPENING_CHARS)
    if too_long:
        return too_long
    reading, verdict = _judge("", opening, locale, _COURTESY[locale])

    extra: list[Violation] = []
    sentences = [s for s in re.split(r"[.!?]+", reading.text) if s.strip()]
    if len(sentences) > MAX_OPENING_SENTENCES or "\n" in opening.strip():
        extra.append(Violation("length", opening.strip()[:MAX_EXCERPT_CHARS]))
    # Depois da abertura vem o texto do código, que faz a pergunta dele.
    if "?" in opening:
        extra.append(Violation("question", "?"))
    extra.extend(
        Violation("format", reading.folded.excerpt(*match.span()))
        for match in _NOT_SPOKEN.finditer(reading.text)
        if match.group() != "?"
    )
    # "um" e "one" são artigo no guarda de números; a palavra-número aqui não tem uso.
    extra.extend(_number_words(reading))
    if verdict.passed and not extra and not _COURTESY_ACTS[locale].search(reading.text):
        extra.append(Violation("claim", opening.strip()))
    if not extra:
        return verdict
    known = {(v.rule, v.excerpt) for v in verdict.violations}
    added = tuple(v for v in extra if (v.rule, v.excerpt) not in known)
    return GuardVerdict("rejected", (*verdict.violations, *added)[:MAX_VIOLATIONS])


def states_facts(reply: str, locale: Locale) -> bool:
    """O texto do código traz valor, decisão, recusa ou pede cadastro? O modelo fica de fora."""
    reading = _Reading(reply, locale)
    return bool(
        reading.facts
        or reading.currencies
        or reading.decisions
        or reading.free_negations
        or not reading.words.isdisjoint(_REGISTRATION)
    )


def _number_words(reading: _Reading) -> Iterable[Violation]:
    already = {
        index for fact in reading.facts for index in range(fact.first_token, fact.last_token + 1)
    }
    for index, token in enumerate(reading.tokens):
        if token.text in NUMBER_WORDS - {"um", "uma", "one"} and index not in already:
            yield Violation(
                "number_invented", reading.folded.excerpt(token.start, token.end)
            )
