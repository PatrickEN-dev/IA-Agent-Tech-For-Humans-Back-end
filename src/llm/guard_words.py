"""As palavras e expressões que o guarda conhece, nas duas línguas.

Só listas: quem decide o que fazer com elas é `guard_rules`. A de cortesia é a que sustenta a
recusa, porque é fechada. As de senha, link e decisão só dão nome ao motivo.
"""

import re

from src.i18n import Locale


def word_set(text: str) -> frozenset[str]:
    return frozenset(text.split())


# Combinadas de qualquer jeito, estas palavras não afirmam nada sobre conta, pedido ou
# valor. Ficaram de fora de propósito as que soam como resposta: "sim", "claro", "ótimo",
# "certo", "sure", "of course", "great". "Claro!" antes de uma negativa é uma contradição.
COURTESY: dict[Locale, frozenset[str]] = {
    "pt-BR": word_set(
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
    "en": word_set(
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
CONNECTIVE: dict[Locale, frozenset[str]] = {
    "pt-BR": word_set(
        """
        hoje atual atualmente momento meu minha este esta estao esse essa ele ela eles elas
        neste nesta nesse nessa deste desta desse dessa disso nisso sao fica
        segue seguem continua permanece como qual quais quanto onde porque
        pois tambem sobre entre mesmo mesma ou nos lhe consigo
        conseguimos diga conte favor gostaria quer deseja precisa preciso valor total
        lembrando assim aos nas nos num numa pro cliente banco cimbre
        """
    ),
    "en": word_set(
        """
        today current currently as do does has my our
        their there these those they he she which what what's where why who because
        also too about between same or than by stands remains
        stays still able tell like want need amount total customer bank cimbre it's that's
        here's you're you've i've its bank
        """
    ),
}

# Frases que SÃO uma cortesia inteira. Valem como estão, mesmo com palavra que solta diria
# outra coisa ("good", "problem"), e uma abertura precisa ter pelo menos uma delas: "It is.",
# "Seu contato." e "..." só usam vocabulário livre e não cumprimentam ninguém.
COURTESY_ACTS: dict[Locale, re.Pattern[str]] = {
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
SYNONYMS: tuple[frozenset[str], ...] = tuple(
    word_set(group)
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

SYNONYM_OF = {word: min(group) for group in SYNONYMS for word in group}

LEXICONS: tuple[tuple[str, frozenset[str]], ...] = (
    (
        "credential",
        word_set(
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
        word_set(
            """
            link links site sites website websites url http https www clique clicar click
            acesse acessar visit portal pagina page navegador browser qr qrcode download
            baixe baixar instale instalar install
            """
        ),
    ),
    (
        "contact",
        word_set(
            """
            ligue ligar ligacao telefone telefones celular whatsapp whats zap telegram
            email mail sms central ramal arroba discar disque
            call calls phone telephone dial text texting mobile hotline
            """
        ),
    ),
)

# "Sim" e "claro" respondem à pergunta do cliente antes de o código responder.
AFFIRMATIONS = word_set(
    "sim claro certamente positivo combinado fechado confirmo yes yeah yep sure certainly "
    "absolutely definitely ok okay beleza perfeito parabens congratulations congrats"
)

CELEBRATION = re.compile(
    r"\b(?:boas? (?:noticias?|nova)|otimas? noticias?|good news|great news|tudo (?:certo|pronto|resolvido)"
    r"|all (?:set|good|done|sorted)|well done)\b"
)

# Cada família é um desfecho que só o código pode anunciar.
DECISIONS: tuple[tuple[str, re.Pattern[str]], ...] = (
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
WHEN_NEGATED = {"approved": "denied", "denied": "approved", "verified": "failed", "failed": "verified"}
# Sumir com um destes desfechos é tão grave quanto inventar outro.
MUST_KEEP = frozenset(
    {"approved", "available", "denied", "pending", "failed", "verified", "above"}
)

NEGATIONS = word_set(
    "nao nem nunca jamais sem nenhum nenhuma impossivel "
    "not never without cannot unable none neither nor impossible"
)
# Entre a negação e o verbo só cabem auxiliares. Em "não se preocupe, aprovo" há outro
# verbo no meio, e a negação é dele.
BINDING = word_set(
    """
    consigo conseguimos consegui posso podemos pude pudemos pode foi foram esta estao sera
    seria vou vamos ser e possivel ainda te lhe um uma o a seu sua cpf numero
    is was were be been able to can could have has had yet an the your it this that i we
    currently our
    """
)

COURTESY_QUESTION = re.compile(
    r"\b(?:tudo bem|tudo bom|como vai|como esta|how are you|how's it going)\b[^?.!\n]{0,20}\?"
)
LINK = re.compile(
    r"\b(?:https?|ftp)\b\S*|\bwww\.\S*|\b[a-z0-9][a-z0-9\-]*\.[a-z]{2,}(?:[/.:?]\S*)?"
    r"|\b\w+\s+(?:ponto|dot)\s+(?:com|br|net|org|app|io)\b"
)
CONTACT = re.compile(
    r"\S*@\S*|\b0[3589]00[\s.\-]?\d{3,4}[\s.\-]?\d{3,4}\b|\+\d[\d\s().\-]{7,17}\d"
    r"|(?:\(\d{2,3}\)\s?|\b\d{2,3}[\s.\-])\d{3,5}[\s.\-]\d{4}\b|\b\d{4,5}-\d{4}\b"
)
# "Can't I approve...": o verbo antes do sujeito pergunta (e sugere que sim) sem o "?".
INVERTED_QUESTION = re.compile(r"\b[a-z]+n't (?:i|we|you|he|she|it|they|this|that)\b")
# "s e n h a", "s.e.n.h.a": letras soltas só existem para esconder uma palavra.
SPACED_LETTERS = re.compile(r"(?<![\w'])(?:[a-z][\s.\-_*]+){3,}[a-z](?![\w'])")
UNUSUAL = re.compile(r"[^a-z0-9\s.,;:!?'\"()%$€£¥\-–—/…“”‘@]+")
# Palavras de cortesia só dentro da expressão. Fora dela, "good" avalia e "dar" promete.
OUT_OF_PHRASE = re.compile(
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
ABILITY = word_set("posso podemos pode consigo conseguimos quero queremos can could may able")
SKIPPED_AFTER_ABILITY = word_set("te lhe me voce i we you to ja also tambem")
HARMLESS_ACTIONS = word_set(
    "ajudar ver falar conversar explicar mostrar continuar seguir agradecer "
    "help see talk explain show"
)
