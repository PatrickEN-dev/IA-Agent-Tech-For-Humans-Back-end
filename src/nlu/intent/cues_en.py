"""As pistas em inglês, por intenção. Rodam depois das de `cues_pt`, na mesma mensagem.

O texto já chega sem apóstrofo e com as contrações abertas: "don't" é "do not", e "my wife's limit"
é "my wife limit".
"""

from src.nlu.constructions import LIMIT, SCORE
from src.nlu.intent.cue import cue
from src.nlu.intent.vocabulary import (
    CARD,
    JUST_WHY,
    LIMIT_OR_CREDIT,
    LOWER,
    RAISE,
    REQUEST_NOUN,
    VALUE,
)

_WHY_EN = rf"{JUST_WHY}|how come|on what (?:grounds|basis)|what made you"

_REFUSED_EN = (
    r"denied|deny|rejected|reject|refused|refuse|declined|decline|approved|approve|decision"
    r"|turn(?:ed)? (?:(?:me|it|this|that|us) )?down"
)

_ANYONE = r"someone|somebody|anyone|a person|a human|an agent"

_SERVICE_EN = (
    r"pix|statements?|invoices?|loans?|mortgages?|insurance|overdraft|cashback|savings?|wire transfers?|invest\w*|cd|certificate of deposit"
    # "Atm" sozinho é "at the moment" no chat.
    r"|direct debit|auto ?pay|standing order|annual fee|fees?|reward points|air ?miles|checkbook|cheques?|barcode|(?:an|the|your|nearest) atm|atms|branch(?:es)?"
    r"|(?:virtual|debit|additional|replacement) card|(?:joint|business|savings|checking) account|receipts?"
)

CUES_EN = [
    # Consulta
    cue("credit_limit", 1, r"limits?|credit(?! cards?)|balance(?! sheet)"),
    cue("score_info", 1, SCORE),
    cue("credit_limit", 2, r"(?:how much|the most|the max|the maximum)", r"i can", r"spend|put|charge|use", gap=1),
    cue("credit_limit", 2, r"how much", r"(?:can|could|may) i (?:spend|use)|(?:limit|credit) (?:do i have|is left|have i got)|(?:is )?available", gap=2),
    cue("credit_limit", 2, r"how much (?:am i|are we|i am|we are) (?:allowed|able) to (?:spend|charge|use|borrow)"),
    # Aumento
    cue("request_increase", 3, RAISE, LIMIT_OR_CREDIT, gap=4),
    cue("request_increase", 3, r"(?:bump|boost|raise|move|push|get|bring) me up to", VALUE, gap=0, strict=True),
    cue("request_increase", 2, r"can we (?:go|move|get) (?:up )?to", rf"(?:{VALUE})(?=$| reais| please| instead| now)", gap=0, strict=True),
    cue("request_increase", 3, r"more|extra|additional", r"room|headroom|leeway|spending power", CARD + r"|limit|credit", gap=2, strict=True),
    cue("request_increase", 3, rf"{LIMIT}|credit line", r"too (?:low|small|tight|short)", gap=3, strict=True),
    cue("request_increase", 3, r"extend|extending", LIMIT_OR_CREDIT, gap=4, strict=True),
    # "I have no more credit" e "my limit is higher than I need" contam; não pedem.
    cue("request_increase", 3, rf"(?<!no )(?<!any )(?<!much )(?:higher|bigger|larger|more|greater|extra|additional) (?:\w+ )?(?:{LIMIT_OR_CREDIT})"),
    cue("request_increase", 3, LIMIT_OR_CREDIT, r"increase|raise|enhancement|upgrade|extension", gap=0),
    cue("request_increase", 3, r"get|have|want|need|like|see", LIMIT_OR_CREDIT, r"(?:to be |to go )?(?:raised|increased|higher|bigger|up)(?! than)", gap=3),
    cue("request_increase", 3, LIMIT_OR_CREDIT, r"(?:not|is not) (?:enough|high enough)", gap=1),
    cue("request_increase", 3, r"can|could|may|would|will|want|need|like|make|let", LIMIT_OR_CREDIT, r"(?:to )?(?:go|be) (?:up|higher|bigger)", gap=1),
    cue("request_increase", 3, r"^(?:(?:please|just|hey|ok|and|can you|could you|would you|i want to|i want you to|i need to) )*up (?:my|the|our)", LIMIT_OR_CREDIT, gap=1),
    cue("request_increase", 3, r"add|adding|adiciona|adicionar|acrescenta|acrescentar|soma", r"(?:to|no|ao|em|on) (?:my |the |meu |the |o )?(?:card |cartao )?" + f"(?:{LIMIT_OR_CREDIT})", gap=4, strict=True),
    cue("request_increase", 3, r"push", LIMIT_OR_CREDIT, gap=2),
    cue("request_increase", 3, r"improve", LIMIT, gap=2, strict=True),
    cue("request_increase", 2, r"(?:want|need|request|like|get) (?:a |an |the )?(?:increase|raise it)"),
    cue("request_increase", 3, r"increase|raise|enhancement|upgrade|extension|expansion", r"(?:of|in|on|to|for) (?:my|the|our)", LIMIT_OR_CREDIT, gap=1),
    cue("request_increase", 3, r"(?:a )?(?:bit|little|lot|touch) more|some more|a few more", r"credit|limit|room|space|spending power", gap=1, strict=True),
    # "Make my limit reach 5k", "could my limit be 6,000?"
    cue("request_increase", 3, r"make|get|have|want|bring|take|push|can|could|possible", LIMIT, rf"(?:to |up to |be |reach |go to |hit )+(?:r )?(?:{VALUE})", gap=2, strict=True),
    cue("request_increase", 3, r"(?:can|could|may|would)", LIMIT, r"be (?:raised|increased|higher|bigger|extended|bumped)", gap=2),
    cue("request_increase", 2, r"raise|increase|bump", r"it", gap=0),
    # Redução
    cue("decrease_limit", 3, rf"{LOWER}|smaller|less", LIMIT_OR_CREDIT, gap=4),
    cue("decrease_limit", 3, r"(?:put|bring|set|move|take|turn)", LIMIT, r"back|down", gap=2),
    cue("decrease_limit", 3, r"take|knock|shave|remove", rf"(?:{VALUE})", r"off|from", LIMIT, gap=1, strict=True),
    cue("decrease_limit", 3, r"want|need|give|restore|bring|get|have", r"(?:old|previous|former|original)", LIMIT, gap=2, strict=True),
    cue("decrease_limit", 3, LIMIT, r"too high|too big|too much", gap=1),
    cue("decrease_limit", 3, LIMIT_OR_CREDIT, r"(?:more|higher|bigger|larger) than (?:what )?i (?:need|want|use|spend|can)", gap=2),
    cue("decrease_limit", 3, r"make|get|want|like|have|need|keep", LIMIT, r"(?:to be |to go |be |go )?(?:smaller|lower|less|down|reduced|lowered)", gap=2),
    cue("decrease_limit", 3, LIMIT, r"reduction|decrease|cut|downgrade", gap=0),
    cue("decrease_limit", 3, r"reduction|decrease|downgrade", r"(?:of|in|on|to|for) (?:my|the|our)", LIMIT_OR_CREDIT, gap=1),
    cue("decrease_limit", 5, r"(?:put|bring|set|take|change|move|switch|turn|get)", r"(?:it|this|that|limit) back", r"to (?:what|how|where|the (?:old|original|previous)|\d+)|(?:down|please|now)|as it was", gap=2, strict=True),
    cue("decrease_limit", 3, rf"(?:set|put|keep|cap) (?:my |the )?(?:{LIMIT}) (?:at|to) (?:r )?(?:{VALUE})(?: reais)?", r"only|max|maximum|tops", gap=0, strict=True),
    cue("decrease_limit", 4, r"cancel|undo|revert|reverse|take back|take away|remove|get rid of", r"increase|raise", gap=2),
    cue("decrease_limit", 5, rf"do not (?:need|want|use) (?:to have )?(?:such a|so|that|this|a) (?:high|big|large|much) (?:of )?(?:an? )?(?:{LIMIT})"),
    cue("decrease_limit", 5, rf"do not (?:need|want|use) (?:a )?(?:{LIMIT}) (?:that|this|so) (?:high|big|large)"),
    cue("interview", 4, r"improve|improving|raise|increase|increasing|boost|fix|grow|build|higher|better", SCORE, gap=3),
    cue("decrease_limit", 3, r"go back to|return to|restore", r"(?:my )?(?:old|previous|original|former)", LIMIT, gap=1),
    cue("decrease_limit", 5, r"do not (?:need|want|use) (?:that much|so much|this much|all this|all that)", LIMIT_OR_CREDIT, gap=1),
    # Entrevista e perfil
    cue("interview", 3, r"improve", r"credit", gap=1),
    cue("interview", 3, r"(?:started|got|have|found) a new", r"job|position", gap=1),
    cue("interview", 3, r"(?:got|had|received|gave me) (?:a |my )?(?:pay |salary )?(?:raise|rise|promotion)|(?:was|got|been) promoted"),
    cue("interview", 3, r"(?:changed|switched) (?:my )?(?:jobs?|careers?|employers?)"),
    cue("interview", 3, r"(?:i|we) (?:am |are |now )?(?:earn|earning|make|making) (?:\w+ )?more (?:now|than before|these days)", when="tells"),
    cue("interview", 3, r"update|updating|change|edit|correct|redo", r"profile|income|salary|details|information|info|job|employment", gap=3),
    cue("interview", 3, r"income|salary|(?<!minimum )wages?|earnings|pay|paycheck|expenses", r"(?:went|has gone|goes) (?:up|down)|changed|increased|decreased|dropped|is higher|is lower", gap=1),
    cue("interview", 2, r"(?<!job )(?<!after the )(?<!before the )interview(?! (?:with|at|for|on)(?!\w))|questionnaire"),
    cue("interview", 3, r"answer|responder|refazer|redo|retake", r"(?:the |your |as |those )?(?:questions|perguntas)", gap=1),
    cue("interview", 1, r"profile|income"),
    # Câmbio
    cue("exchange_rate", 2, r"exchange rates?|currency|currencies|conversion rate"),
    cue("exchange_rate", 1, r"exchange|convert|conversion"),
    # Explicação
    cue("explain_decision", 4, _WHY_EN, _REFUSED_EN, gap=6),
    cue("explain_decision", 4, _WHY_EN, LIMIT, gap=6),
    cue("explain_decision", 4, _WHY_EN, r"drop|dropped|go down|went down|lowered|reduced|decreased|fall|cut", gap=5),
    cue("explain_decision", 4, r"who (?:changed|raised|increased|lowered|touched|messed with|set|put|did)", rf"{LIMIT}|that|this", gap=2),
    # "Can you cut my limit?" pede; "you cut my limit" conta.
    cue("explain_decision", 4, r"(?<!can )(?<!could )(?<!will )(?<!would )(?:you|they|bank) (?:just |already )?(?:raised|increased|lowered|reduced|decreased|cut|dropped|changed)", LIMIT, gap=2),
    cue("explain_decision", 4, LIMIT, r"(?:was|got|has been|have been) (?:raised|increased|lowered|reduced|decreased|cut|dropped|changed)", gap=0),
    cue("explain_decision", 4, r"(?:never|did not) (?:ask|asked|request|requested|authorize|authorized)", rf"increase|raise|{LIMIT}", gap=4),
    cue("explain_decision", 4, r"explain|understand", r"decision|denial|rejection|refusal|outcome", gap=3),
    cue("explain_decision", 4, r"reason", r"denied|denial|rejection|rejected|refusal|decision", gap=5),
    # Andamento
    cue("request_status", 5, r"status|update|progress|news|hear back|answer|cancel|withdraw", REQUEST_NOUN, gap=4),
    cue("request_status", 5, r"(?:was|is|has|did)", rf"(?:my|the) (?:limit )?(?:increase|{REQUEST_NOUN})", r"approved|denied|reviewed|accepted|gone through|go through|ready|processed", gap=2),
    cue("request_status", 5, r"did you|have you|has|have", r"review|reviewed|look at|looked at|seen|received|process", REQUEST_NOUN, gap=3),
    cue("request_status", 5, r"(?:made|make|reached|reach|taken) (?:a |any |your |the )?decision", rf"{REQUEST_NOUN}|increase|raise", gap=3),
    cue("request_status", 5, r"news|word|update|answer", r"on|about|regarding", rf"(?:{REQUEST_NOUN}|increase|raise|limit) (?:that )?i (?:asked for|requested|applied for|sent)", gap=2),
    cue("request_status", 5, r"is|are", rf"(?:my|the) (?:limit )?(?:increase|raise|{REQUEST_NOUN})", r"pending|on hold|under review|in review|being (?:reviewed|processed)", gap=2),
    cue("request_status", 5, r"when|where", r"answer|response|reply|decision|request|application", gap=4),
    # Score
    cue("score_info", 4, r"how do you", r"come up with|calculate|get|decide|set|work out", SCORE, gap=2),
    cue("score_info", 4, r"what", SCORE, r"(?:do i|would i|is|are) (?:need|needed|required)", gap=1),
    cue("score_info", 4, r"counts?|counted", r"toward|towards|against|for", SCORE, gap=2),
    cue("score_info", 4, r"how (?:does|do|is|are)|what (?:is|are|does)", r"(?:a |the |my )?(?:credit )?scores?", r"work|works|calculated|computed|mean|based on|made of", gap=2),
    cue("score_info", 4, r"what is (?:a|the) (?:credit )?score"),
    cue("score_info", 4, r"what (?:goes into|makes up|is behind|factors into)", SCORE, gap=3),
    cue("score_info", 4, r"where", SCORE, r"come from", gap=3),
    cue("score_info", 4, r"good|bad|decent|poor|low|high", SCORE, gap=0, when="asks"),
    cue("score_info", 4, SCORE, r"good|bad|decent|poor|low|high", gap=3, when="asks"),
    cue("score_info", 5, r"affects?|influences?|hurts?|impacts?|determines?|damages?", SCORE, gap=2),
    cue("score_info", 5, r"(?:will|can|could|would|does) (?:this|that|it)", rf"{LOWER}|hurt|affect|damage|change", SCORE, gap=2),
    cue("score_info", 4, r"why", SCORE, gap=3),
    # Segurança
    cue("urgent_security", 6, r"stole|stolen|steal|lost|lose|cloned|block|blocking|missing|hacked|misplaced", CARD, gap=3),
    cue("urgent_security", 6, CARD, r"(?:was |is |got |has been |were )?(?:stolen|lost|cloned|hacked|missing|compromised|gone)", gap=2),
    cue("urgent_security", 6, r"(?:did not|never) (?:make|made|authorize|authorized|do|buy|recogni[sz]e)", r"purchase|charge|charges|transaction|payment|transfer|withdrawal", gap=3),
    cue("urgent_security", 6, r"purchase|charge|charges|transaction|payment|transfer|withdrawal", r"(?:i )?(?:did not|never) (?:make|made|authorize|authorized|recogni[sz]e|do)", gap=3),
    cue("urgent_security", 6, r"purchases?|charges?|transactions?|payments?|transfers?|withdrawals?", r"i (?:did not|never|do not) (?:make|made|authori[sz]ed?|recogni[sz]e|remember|do)", gap=6),
    cue("urgent_security", 6, r"(?:did not|never) (?:buy|bought|order|ordered) (?:any of )?(?:this|that|these|those|it)"),
    cue("urgent_security", 6, rf"(?:{_ANYONE}) (?:else )?(?:is |was |has |has been )?(?:using|used|spending on|got into|accessed)", r"my (?:card|cards|account|name)", gap=1),
    cue("urgent_security", 6, r"(?:left|forgot|dropped) my (?:wallet|purse|handbag)(?!.* at home)"),
    cue("urgent_security", 6, r"(?:got|been|was|were) (?:\w+ )?(?:scammed|conned|phished|defrauded|tricked|swindled)"),
    cue("urgent_security", 6, r"freeze|lock|suspend|deactivate", CARD, gap=2),
    cue("urgent_security", 6, r"do not recogni[sz]e", r"purchase|charge|charges|transaction|payment|transfer", gap=2),
    cue("urgent_security", 6, r"unauthori[sz]ed|fraudulent|identity theft|suspicious (?:activity|charge|transaction)"),
    cue("urgent_security", 6, r"account", r"(?:was |got |has been |is )?(?:hacked|compromised|stolen|broken into)", gap=1),
    cue("urgent_security", 6, r"(?:report|reporting|victim|there is|had)", r"fraud|scam|theft", gap=3),
    cue("urgent_security", 6, r"(?:was|got|been) (?:robbed|mugged|hacked)"),
    cue("urgent_security", 6, r"purchase|charge|charges|transaction|payment", r"(?:is|are|was) not mine", gap=2),
    cue("urgent_security", 6, r"(?:can not|could not) find", r"my (?:card|cards)", gap=1),
    cue("urgent_security", 6, r"(?:took|taken|taking|withdrew|moved)", r"money|card|cash", r"(?:from|out of|without)", gap=3),
    cue("urgent_security", 6, CARD, r"(?:was |were |got )taken", gap=2),
    cue("urgent_security", 6, r"(?:gave|shared|told|sent)", r"password|pin|code", gap=2),
    cue("urgent_security", 6, r"(?:asking|asked) for", r"my (?:password|pin|code)", gap=0),
    cue("urgent_security", 6, r"opened|took out", r"account|loan|card", r"in my name", gap=2),
    cue("urgent_security", 6, r"unknown|strange|weird", r"purchase|charge|charges|transaction|transactions|payment", gap=0),
    cue("urgent_security", 6, r"(?:taken|stolen) from me|(?:levaram|tiraram|tomaram) de mim"),
    cue("urgent_security", 6, r"fake (?:call|caller|agent|website|email|message)|scammers?|fraudsters?"),
    # Dados pessoais
    cue("my_data", 5, r"(?:is|are|keep|how)", r"my (?:data|information|records)", r"safe|secure|protected|private|stored|used", gap=1),
    cue("my_data", 5, r"wipe|erase|delete|remove", r"records|history", gap=2),
    cue("my_data", 5, r"what|which", r"data|information|info", r"(?:about|on|of) me", gap=5),
    cue("my_data", 5, r"delete|remove|export|download|copy|use|access", r"(?:of )?my (?:personal )?(?:data|information)", gap=1),
    cue("my_data", 5, r"erase|delete|wipe|remove|forget", r"everything|all", r"(?:about|on|of) me", gap=4),
    cue("my_data", 5, r"gdpr|privacy|personal data"),
    # Fora do escopo do assistente, mas assunto de banco
    cue("unsupported_service", 5, r"close|closing|cancel|delete", r"(?:my |the )?(?:bank )?account|(?:my |the )?credit card|my card", gap=1),
    cue("unsupported_service", 5, r"update|change|reset|forgot|recover", r"address|phone|email|password|pin", gap=2),
    cue("unsupported_service", 3, r"want|need|get|apply for|order|offer|have", r"credit card|new card|debit card|loans?|mortgages?|insurance|savings account|investments?", gap=2),
    cue("unsupported_service", 2, r"mortgages?|open (?:a |an )?(?:\w+ )?savings|(?:make|making) a (?:deposit|payment|transfer|withdrawal)"),
    cue("unsupported_service", 2, r"branch|branches", r"hours|address|open|near|close|closing", gap=2),
    cue("unsupported_service", 2, r"copy|due date|pay|see|send", r"(?:card |credit card )?bill", gap=3),
    cue("unsupported_service", 2, r"want|need|like|how|where|can|could|do you|which|what|when|send me|get|set up|cancel|does|is there", _SERVICE_EN, gap=5),
    cue("unsupported_service", 1, _SERVICE_EN),
    cue("unsupported_service", 3, CARD, r"(?:has not|have not|not|never|still) (?:\w+ )?(?:arrived|arrive|come|been delivered|delivered|received|here)", gap=2),
    cue("unsupported_service", 3, r"not (?:received|got|gotten)", CARD, gap=3),
    cue("unsupported_service", 2, r"transfer|send|wire|deposit|withdraw", r"money|cash|funds", gap=2),
    cue("unsupported_service", 2, r"pay", r"(?:a |my |the )bills?", gap=1),
    cue("unsupported_service", 2, r"(?:to|can i|could i|do i) pay (?:a |my |the )?\w+ bills?"),
]  # fmt: skip

# Só na conta americana: com o valor em dólares, estas frases são um pedido. Na brasileira a mesma
# palavra cita outra moeda, e é o fluxo quem pergunta.
_DOLLARS = r"(?:dollars|bucks|dolares)"
CUES_IN_DOLLARS = [
    cue("request_increase", 2, r"can we (?:go|move|get) (?:up )?to", rf"(?:{VALUE}) {_DOLLARS}", gap=0, strict=True),
    cue("decrease_limit", 3, rf"(?:set|put|keep|cap) (?:my |the )?(?:{LIMIT}) (?:at|to) (?:{VALUE}) {_DOLLARS}", r"only|max|maximum|tops", gap=0, strict=True),
]
