"""Intenção por regras: verbo + objeto, com a evidência que decidiu.

A versão anterior somava palavras soltas, e bastava "limite" com um número na frase para
virar pedido de aumento: "não quero aumentar para 900" e "meu limite era 900, por que
baixou?" alteravam o limite. Três ideias mudam isso:

- **pistas com peso.** Um substantivo solto ("limite") vale 1 e só diz o assunto: não decide,
  a menos que seja a mensagem inteira. Verbo com objeto ("aumentar ... limite") vale 3. Vence
  a pista mais específica, não a soma, e dois assuntos empatados fazem a regra se abster;
- **a pergunta decide.** Consulta, motivo e andamento são construções em volta do assunto, e
  moram em `constructions`;
- **a oração importa.** Negação, passado e pergunta são lidos na oração em que estão. Uma
  ação negada vira `reject`, nunca a ação;
- **a regra mostra o trabalho.** `RuleMatch.terms` traz as palavras que decidiram, que é o
  que o painel de bastidores exibe.

Abster-se (`intent=None`) é um resultado bom: com modelo, a mensagem vai para ele; sem
modelo, o cliente vê o menu. Um rótulo errado com confiança não tem segunda chance.
"""

import re
from dataclasses import dataclass, field
from typing import Literal

from src.nlu import constructions, framing, lexicon
from src.nlu.amounts import find_amounts, scan
from src.nlu.constructions import ALREADY_ASKED, OTHER_LIMIT, Said
from src.nlu.control import control, is_plain_yes, is_soft_yes
from src.nlu.fields import about_someone_else, extract_currencies
from src.nlu.text import clauses, clean, compose, fold, marked_clauses

INTENTS: tuple[str, ...] = (
    "credit_limit",
    "request_increase",
    "decrease_limit",
    "exchange_rate",
    "interview",
    "explain_decision",
    "request_status",
    "score_info",
    "human_handoff",
    "urgent_security",
    "my_data",
    "unsupported_service",
    "thanks",
    "greeting",
    "goodbye",
    "confirm",
    "reject",
    "off_topic",
)

# Em empate de peso, o primeiro da lista ganha: quem teve o cartão roubado não pode cair
# no menu porque a frase também fala de limite.
PRECEDENCE: tuple[str, ...] = (
    "urgent_security",
    "human_handoff",
    "my_data",
    "request_status",
    "explain_decision",
    "unsupported_service",
    "decrease_limit",
    "request_increase",
    "interview",
    "exchange_rate",
    # As duas telas mostram o score. Quem pergunta dos dois quer a que também mostra o limite.
    "credit_limit",
    "score_info",
)

# O que uma recusa anula. "Não fiz essa compra" não anula a urgência.
_REFUSABLE = frozenset(
    {"request_increase", "decrease_limit", "interview", "exchange_rate", "credit_limit"}
)
_CHANGES_THE_LIMIT = frozenset({"request_increase", "decrease_limit"})
# O que muda algo do cliente. Só vale quando é ele quem pede, agora e para si.
_CHANGES_SOMETHING = _CHANGES_THE_LIMIT | {"interview"}
# "Meu cartão não foi roubado" tranquiliza. Só a negação colada ao fato conta: "não sei se
# perdi meu cartão" continua urgente, porque aqui o erro caro é não atender.
_LOSS_DENIED = re.compile(
    r"(?<!\w)(?:nao|not|never|nunca) (?:(?:foi|fui|been|got|esta|quero|preciso|want to|need to|been) )?"
    r"(?:perdi|roubad\w+|roubaram|furtad\w+|clonad\w+|bloquear|bloqueia|bloqueie|travar|trava|trave"
    r"|congelar|congela|suspender|suspende|lose|lost|stolen|cloned|hacked|scammed|block|freeze|lock"
    r"|suspend|deactivate)(?!\w)"
)


@dataclass(frozen=True)
class RuleMatch:
    intent: str | None  # None = a regra se absteve
    terms: tuple[str, ...] = ()
    scores: dict[str, int] = field(default_factory=dict)
    # O que o cliente disse que NÃO quer, quando `intent` é "reject": permite responder
    # "certo, não vou mexer no seu limite" em vez de um "tudo bem" genérico.
    negated: str | None = None


@dataclass(frozen=True)
class _Cue:
    intent: str
    weight: int
    pattern: re.Pattern[str]
    # Algumas frases só têm um sentido: "meu limite é baixo demais" reclama, e com "?" pergunta;
    # "650 é um bom score?" pergunta, e sem "?" conta. A pista fica muda no outro caso.
    when: Literal["asks", "tells"] | None = None
    # Pede uma ação sem o verbo do pedido ("quero mais folga no cartão"). É fácil dizer o mesmo
    # recusando ou perguntando, então qualquer negação ou pergunta em volta cala a pista.
    strict: bool = False
    # Não nomeia o limite ("sobe para 6 mil"): antes do verbo só cabe quem pede. Em "o aluguel vai
    # subir para 1800" quem sobe é o aluguel.
    nameless: bool = False


def _cue(
    intent: str,
    weight: int,
    *parts: str,
    gap: int = 3,
    when: Literal["asks", "tells"] | None = None,
    strict: bool = False,
    nameless: bool = False,
) -> _Cue:
    """Partes na ordem, com até `gap` palavras quaisquer entre elas."""
    between = rf"(?: \w+){{0,{gap}}} "
    body = between.join(f"({part})" for part in parts)
    return _Cue(intent, weight, re.compile(rf"(?<!\w){body}(?!\w)"), when, strict, nameless)


_LIMIT = r"limites?|limits?"
_LIMIT_OR_CREDIT = (
    rf"{_LIMIT}|credito(?! (?:imobiliario|pessoal|consignado|rural|estudantil|rotativo))|credit(?! cards?| scores?| rating)|credit line"
)
_SCORE = constructions.SCORE
_REQUEST_NOUN = r"pedidos?|solicitacao|analise|requests?|application|proposta"
_CARD = r"cartao|cartoes|cards?"
_RAISE = lexicon.RAISE_VERBS
_LOWER = lexicon.LOWER_VERBS
# "Extend" também se diz de prazo, então só pede com a pista estrita. Recusar e pedir com
# educação valem para ele do mesmo jeito.
_ANY_RAISE = rf"{_RAISE}|extend|extending"
# "Why would I need a higher limit" e "why lower my limit" duvidam da ideia; não perguntam de decisão
# nenhuma.
_JUST_WHY = rf"why(?! (?:(?:would|should|do) i (?:need|want)|{_RAISE}|{_LOWER})(?!\w))"
_WHY = rf"por que|porque|pq|qual (?:o )?motivo|motivo|razao|com base em (?:que|qual)|{_JUST_WHY}|reason"
_WHY_EN = rf"{_JUST_WHY}|how come|on what (?:grounds|basis)|what made you"
_REFUSED_EN = (
    r"denied|deny|rejected|reject|refused|refuse|declined|decline|approved|approve|decision"
    r"|turn(?:ed)? (?:(?:me|it|this|that|us) )?down"
)
_ANYONE = r"someone|somebody|anyone|a person|a human|an agent"
# Quem não deveria estar ali, e o que faz com o que é do cliente.
_INTRUDER = (
    r"someone|somebody|they|he|she|hackers?|scammers?|thief|thieves|a (?:man|guy|stranger|woman)|some (?:guy|man|one|stranger)"
    r"|alguem|ladrao|ladroes|golpistas?|hacker|um (?:cara|homem|estranho|desconhecido|sujeito)|uma (?:mulher|pessoa)|outra pessoa"
)
_INTRUDES = (
    r"used|using|entered|entering|accessed|logged|hacked|got into|broke into|took|taken|taking|withdrew|stole|cloned|bought|spent|spending|opened"
    r"|usou|usando|entrou|entraram|acessou|acessaram|comprou|compraram|sacou|sacaram|roubou|roubaram|pegou|pegaram|clonou|trocou|gastou|gastaram|mexeu|invadiu|invadiram"
)
_MINE = (
    r"(?:my|meus?|minhas?) (?:\w+ )?(?:cards?|account|app|money|name|password|phone|cartao|conta|aplicativo|dinheiro|nome|senha|celular|cpf|dados)"
)
_SECRET = r"card (?:number|details)|passwords?|pin|otp|security code|cvv|senha|codigo|numero do (?:meu )?cartao|dados do (?:meu )?cartao|token"
# Serviços do banco que este assistente não faz. Citar um não é pedir: "paguei o boleto ontem".
_SERVICE_PT = (
    r"pix|boletos?|extratos?|faturas?|segunda via|ted|cashback|poupanca|tarifas?|anuidade|cheque especial|cheques?|saques?|transferencias?"
    r"|transferir|depositos?|depositar|emprestimos?|consignado|financiamentos?|financiar|consorcio|seguros?|investimentos?|investir|cdb|tesouro direto"
    r"|renda fixa|debito automatico|portabilidade|recarga|comprovantes?|codigo de barras|caixa eletronico|milhas|programa de pontos"
    r"|cartao (?:virtual|adicional|fisico)|conta (?:conjunta|salario|corrente|digital|poupanca)|agencias?"
)
_SERVICE_EN = (
    r"pix|statements?|invoices?|loans?|mortgages?|insurance|overdraft|cashback|savings?|wire transfers?|invest\w*|cd|certificate of deposit"
    # "Atm" sozinho é "at the moment" no chat.
    r"|direct debit|auto ?pay|standing order|annual fee|fees?|reward points|air ?miles|checkbook|cheques?|barcode|(?:an|the|your|nearest) atm|atms|branch(?:es)?"
    r"|(?:virtual|debit|additional|replacement) card|(?:joint|business|savings|checking) account|receipts?"
)
# Só valores com cara de limite: "me sobe para 6 mil", e não "subir para o 3 andar".
_VALUE = r"\d{1,3} \d{3}|\d{3,}|\d+ ?(?:mil|k|thousand|grand)|\d+k|\w+ (?:mil|thousand)|(?:mil|thousand)"
_BILL = r"contas?|boletos?|faturas?|luz|agua|internet|iptu|ipva|multas?"

# ------------------------------------------------------------------ pistas em português

_CUES_PT = [
    # Consulta
    _cue("credit_limit", 1, r"limites?|credito(?! (?:imobiliario|pessoal|consignado|rural|estudantil))|saldo|disponivel"),
    # "Quero um limite": pede sem dizer qual. A tela mostra o atual e oferece o próximo passo.
    _cue("credit_limit", 2, r"quero|queria|preciso de", _LIMIT + r"(?! maiorzinh)", gap=1),
    # O limite é do cartão novo que a pessoa quer, e não do que ela tem.
    _cue("unsupported_service", 5, r"quero|queria|preciso|pedir|solicitar|fazer|trocar", r"(?:outro|novo|segundo|de|mais um) cartao", _LIMIT, gap=4),
    _cue("unsupported_service", 3, r"quero|queria|preciso|voces|tem|como", r"credito (?:pessoal|imobiliario|consignado|rural|estudantil)", gap=4),
    _cue("unsupported_service", 3, r"ativar|desbloquear|cadastrar|emitir", r"cartao|aplicativo|app|chave", gap=3),
    _cue("credit_limit", 2, r"quanto tenho|quanto (?:eu )?(?:ainda )?posso gastar|quanto (?:eu )?(?:tenho|posso) de"),
    # Aumento
    _cue("request_increase", 3, _RAISE, _LIMIT_OR_CREDIT, gap=4),
    _cue("request_increase", 3, r"aumento", r"d[eo]|no|para|em", _LIMIT_OR_CREDIT, gap=1),
    _cue("request_increase", 3, r"melhorar|melhora|melhore|melhorem", _LIMIT, gap=2, strict=True),
    # "Não tenho mais limite" e "meu limite é maior que o dela" contam; não pedem.
    _cue("request_increase", 3, rf"(?<!tenho )(?<!tem )(?<!resta )(?<!sobra )(?<!sobrou )(?<!por )(?:mais|maior) (?:(?:um )?(?:pouco|pouquinho|tico|tiquinho|bocado) de |de )?(?:{_LIMIT_OR_CREDIT})"),
    _cue("request_increase", 3, r"(?:um|uns|umas) (?:pouco|pouquinho|tico|tiquinho|bocado) (?:a )?mais de", _LIMIT_OR_CREDIT, gap=0),
    _cue("request_increase", 3, _LIMIT_OR_CREDIT, r"(?:um pouco |bem |muito |(?:que )?(?:seja|fosse|fique) (?:um pouco |bem )?)?(?:maior(?:zinho)?|mais alto|melhor)(?! (?:do )?que| d[oa] que)", gap=0),
    _cue("request_increase", 3, _LIMIT_OR_CREDIT, r"(?:muito )?(?:baixo|pequeno|pouco)|insuficiente", gap=1, strict=True),
    _cue("request_increase", 3, _LIMIT_OR_CREDIT, r"nao (?:esta )?(?:da|dando|basta|bastando|chega|chegando|cobre|cobrindo|e suficiente|e o suficiente)(?! (?:para|pra) (?:ver|acessar|consultar|achar))", gap=1),
    _cue("request_increase", 3, r"elevacao|ampliacao|majoracao|acrescimo|incremento|expansao|subida|aumentada|aumentinho|esticada|reajuste|upgrade", r"d[eo]|no|na|em", _LIMIT_OR_CREDIT, gap=1),
    # "Aumenta pra 3500": sem o nome do limite, mas com o valor aonde chegar.
    _cue("request_increase", 3, rf"(?:{_RAISE})", r"(?:ai |isso |ele |it |logo |para mim )?(?:para|ate|to) (?:uns |r )?(?:" + _VALUE + ")", gap=0, strict=True, nameless=True),
    _cue("request_increase", 3, r"(?:da|dar|de|deem) (?:um|uma) \w+ (?:n[oe]|nesse|neste|em)", _LIMIT, gap=1, strict=True),
    _cue("request_increase", 2, r"(?:quero|pedir|solicitar|fazer|preciso de|queria|gostaria de) (?:um |de |outro )?aumento"),
    _cue("request_increase", 1, r"aumento|aumentar|aumenta|ampliar|elevar"),
    _cue("request_increase", 3, _LIMIT, r"(?:muito |bem )?(?:baixo|pequeno|apertado|curto) demais|(?:muito )?apertado", gap=1, strict=True),
    _cue("request_increase", 3, r"mais|maior", r"folga|margem|espaco|folego", r"cartao|limite|credito", gap=1, strict=True),
    _cue("request_increase", 3, r"folga|margem|espaco|folego", r"maior", r"cartao|limite|credito", gap=1, strict=True),
    _cue("request_increase", 3, rf"me (?:{_RAISE})", r"para|ate", _VALUE, gap=0, strict=True),
    # Redução
    _cue("decrease_limit", 3, _LOWER, _LIMIT_OR_CREDIT, gap=4),
    _cue("decrease_limit", 3, r"volta|voltar|volte|retornar", _LIMIT, gap=2),
    _cue("decrease_limit", 3, r"reducao|diminuicao|corte|rebaixamento", r"d[eo]|no|em", _LIMIT_OR_CREDIT, gap=1),
    _cue("decrease_limit", 3, _LOWER, _CARD, r"(?:para|to|ate) (?:r )?(?:" + _VALUE + ")", gap=2, strict=True),
    _cue("decrease_limit", 3, rf"(?:{_LOWER}) (?:ele |isso |it |this |that )?(?:para|to|ate|down to|back to) (?:uns |r )?(?:{_VALUE})", strict=True, nameless=True),
    _cue("decrease_limit", 3, _LIMIT_OR_CREDIT, r"(?:mais|maior|mais alto) (?:do )?que (?:o que )?(?:eu )?(?:preciso|uso|quero|gasto|necessario)", gap=2),
    _cue("decrease_limit", 5, r"(?:volta|volte|volta[r]?|deixa|deixe|bota|coloca|poe)", r"(?:como|ao que|o que|no que) (?:era|estava)|(?:ao|para o) (?:valor )?(?:anterior|antigo|original)", gap=2, strict=True),
    _cue("decrease_limit", 3, _LIMIT_OR_CREDIT, r"menor|mais baixo|alto demais", gap=1),
    _cue("decrease_limit", 3, r"menor|menos", _LIMIT, gap=0),
    _cue("decrease_limit", 3, r"devolve|devolva|devolvam|quero|queria|restaura|restaurar|volta|traz", _LIMIT, r"antigo|anterior|original|de antes|que eu tinha", gap=2, strict=True),
    # O dono fica de fora do trecho, para a pista começar no limite e contar como queixa do tamanho.
    _cue("decrease_limit", 3, rf"(?:(?<=meu )|(?<=esse )|(?<=este ))(?:{_LIMIT})", r"(?:muito |bem )?(?:alto|grande) demais|muito alto", gap=1, strict=True),
    _cue("decrease_limit", 3, r"tira|tirar|tire|remove|remover|desconta", rf"(?:{_VALUE})(?: reais)?", r"d[oe]", _LIMIT, gap=1, strict=True),
    _cue("decrease_limit", 3, r"tira|tirar|tire|remove|remover|take|knock", r"um pouco|um tanto|uma parte|a bit|some", r"d[oe]|off|from|out of", _LIMIT, gap=1, strict=True),
    _cue("decrease_limit", 4, r"cancela|cancelar|cancele|desfaz|desfazer|desfaca|reverter|reverte|tira|tirar|tirem|retira|retirar|remove|remover", r"aumento", gap=2),
    _cue("decrease_limit", 5, r"nao (?:preciso|quero|uso|gasto) (?:de |d?esse |d?este |um |mais |ter ){0,3}(?:limite|credito) (?:todo|tao (?:alto|grande)|(?:alto|grande) assim|desse tamanho|alto|exagerado)"),
    _cue("decrease_limit", 5, r"nao (?:preciso|quero|uso|gasto) (?:de )?(?:tanto|tudo isso|todo esse)", _LIMIT_OR_CREDIT, gap=1),
    # "Bota em 2 mil" não diz se sobe ou desce; o "só" diz.
    _cue("decrease_limit", 3, rf"(?:bota|botar|coloca|colocar|poe|deixa|deixar|mantem|fixa) (?:o |meu |o meu )?(?:{_LIMIT}) (?:em|para) (?:r )?(?:{_VALUE})(?: reais)?", r"so|apenas|somente|no maximo", gap=0, strict=True),
    # Entrevista e perfil
    _cue("interview", 4, r"aumentar|aumenta|subir|melhorar|melhora|elevar|recuperar", _SCORE, gap=3),
    _cue("interview", 3, r"atualizar|atualiza|mudar|alterar|refazer|informar|corrigir|editar",
         r"perfil|cadastro|renda|salario|dados|informacoes", gap=3),
    # O salário mínimo é do país, não do cliente.
    _cue("interview", 3, r"renda|salario(?! minimo)", r"aumentou|mudou|subiu|cresceu|diminuiu|caiu|melhorou|dobrou", gap=2),
    _cue("interview", 3, r"virei|agora sou|agora estou|consegui|arrumei", r"servidora?|concursad[oa]|registrad[oa]|efetiv\w+|clt|carteira assinada", gap=3),
    _cue("interview", 3, r"reavaliar|reavalia|reavaliem|reassess|re evaluate|reevaluate", r"me|minha|meu|perfil|my|profile", gap=1),
    _cue("interview", 3, r"passei (?:em |n)(?:um |o )?concurso|quitei (?:as |todas as |minhas |todas as minhas |todas )?dividas"),
    _cue("interview", 3, r"(?:mudei|troquei) de (?:emprego|trabalho)|fui promovid[oa]"),
    _cue("interview", 3, r"(?:comecei|entrei|estou|consegui) (?:em |n)?(?:um |o )?(?:emprego|trabalho|cargo) novo"),
    # O aumento de salário é notícia sobre a renda, não pedido de limite.
    _cue("interview", 3, r"(?:ganhei|recebi|tive|consegui) (?:um |uma )?(?:aumento|promocao|reajuste)", r"salario|salarial|trabalho|emprego|servico|empresa|firma", gap=2),
    _cue("interview", 3, r"(?:ganho|ganhando|recebo|recebendo) (?:bem |muito )?mais (?:agora|que antes|do que)", when="tells"),
    # A de emprego e a da televisão também são entrevistas.
    _cue("interview", 2, r"(?<!depois da )(?<!antes da )entrevista(?! (?:de (?:emprego|trabalho|estagio)|d[oa]|com|para)(?!\w))|questionario|recadastro"),
    _cue("interview", 1, r"perfil|cadastro|renda|dados financeiros|informacoes financeiras"),
    # Câmbio
    _cue("exchange_rate", 1, r"cambio|moedas?|cotacao|cotacoes|converter|conversao"),
    # Explicação
    _cue("explain_decision", 4, _WHY, r"negad[oa]s?|negaram|negou|recusad[oa]s?|recusaram|recusou|recusa|reprovad[oa]s?|aprovou|aprovad[oa]|aprovaram|reprovou|decisao", gap=5),
    _cue("explain_decision", 4, _WHY, _LIMIT, gap=4),
    _cue("explain_decision", 4, _WHY, r"baixou|abaixou|caiu|diminuiu|mudou|diminuiram|baixaram|abaixaram|cortaram|reduziram", gap=4),
    _cue("explain_decision", 4, r"quem (?:mudou|aumentou|alterou|baixou|mexeu|tocou|autorizou)", rf"{_LIMIT}|isso", gap=3),
    _cue("explain_decision", 4, r"(?:nao|nunca) (?:pedi|solicitei|autorizei)", rf"aumento|{_LIMIT}", gap=4),
    # O passado conta o que o banco fez; "aumentaram meu limite para 9 mil" não pede nada.
    _cue("explain_decision", 4, r"aumentou|aumentaram|subiu|subiram|(?:deu|deram) (?:mais|menos|outro)|baixou|baixaram|abaixou|abaixaram|diminuiu|diminuiram|reduziu|reduziram|cortou|cortaram|mudaram|alteraram", _LIMIT, gap=2),
    _cue("explain_decision", 4, _LIMIT, r"foi (?:aumentado|reduzido|diminuido|baixado|cortado|alterado|mudado)", gap=1),
    _cue("explain_decision", 4, r"explica|explicar|explique|entender|entendi|discordo", r"decisao|recusa|negativa|resultado", gap=3),
    _cue("explain_decision", 4, r"o que", r"recusarem|recusaram|negarem|negaram|reprovarem|reprovaram", gap=5),
    # Andamento
    _cue("request_status", 5, r"status|andamento|situacao|posicao|resposta|retorno|previsao|novidade|cancela|cancelar|cade", _REQUEST_NOUN, gap=3),
    _cue("request_status", 5, _REQUEST_NOUN, r"foi (?:aprovado|negado|analisado|aceito)|aprovado|saiu|andamento|demora", gap=3),
    _cue("request_status", 5, r"quando|em que pe|resposta|retorno", r"aumento|pedido|solicitacao", gap=5),
    _cue("request_status", 5, r"(?:aumento|limite|pedido|valor) que (?:eu )?(?:pedi|solicitei)", r"ja|saiu|novidade|resposta|resultado|aprovaram|liberaram", gap=2),
    # "E aquele aumento que eu pedi, já saiu?": a pergunta ficou na outra oração.
    _cue("request_status", 3, r"(?:aumento|limite|pedido) que (?:eu )?(?:pedi|solicitei)"),
    _cue("request_status", 5, r"ja|novidade|noticia|resposta|retorno", r"(?:aumento|limite|o|valor) que (?:eu )?(?:pedi|solicitei)", gap=2),
    _cue("request_status", 5, r"ja (?:analisaram|avaliaram|olharam|viram|decidiram|responderam|aprovaram)", rf"{_REQUEST_NOUN}|aumento|que (?:eu )?pedi", gap=3),
    # Score
    _cue("score_info", 5, r"atrapalha|derruba|piora|abaixa", _SCORE, gap=2),
    _cue("score_info", 4, r"de onde", r"vem|sai|saiu|tiram|tiraram", _SCORE, gap=4),
    _cue("score_info", 4, _SCORE, r"(?:bom|ruim|baixo|alto|razoavel)(?! para)", gap=2, when="asks"),
    _cue("score_info", 4, r"(?:que|qual|quanto de) score", r"preciso|precisa|necessario", gap=2),
    _cue("score_info", 4, r"saber como|entender como", r"melhora|sobe|aumenta|funciona", _SCORE, gap=1),
    _cue("score_info", 4, r"como", r"(?:chegam|chega|chegaram|calculam|definem|sabem)", _SCORE, gap=3),
    _cue("score_info", 4, r"como (?:funciona|e|se)|o que (?:e|significa|quer dizer)|para que serve", _SCORE, gap=3),
    _cue("score_info", 4, _SCORE, r"funciona|calculad[oa]|calcula|calculam|composto|significa", gap=3),
    _cue("score_info", 5, r"influencia|afeta|impacta|prejudica|pesa|conta|conta para o|compoe", _SCORE, gap=3),
    _cue("score_info", 4, r"vai|pode|isso|vou", rf"{_LOWER}|afetar|prejudicar|cair|piorar|mexer|perder", _SCORE, gap=2),
    _cue("score_info", 4, _WHY, _SCORE, gap=3),
    # Segurança
    _cue("urgent_security", 6, r"roubaram|roubad[oa]|furtaram|furtad[oa]|perdi|perderam|clonaram|clonad[oa]|sumiu|levaram|bloquear|bloqueio|bloqueia|bloqueie", _CARD, gap=4),
    _cue("urgent_security", 6, _CARD, r"(?:foi |esta |estava )?(?:roubad[oa]|furtad[oa]|clonad[oa]|perdid[oa])|sumiu", gap=3),
    _cue("urgent_security", 6, r"compras?|cobrancas?|transacao|transacoes|pix|transferencia|saque|debito", r"(?:eu )?(?:nao|nunca) (?:fiz|reconheco|autorizei|realizei|pedi)", gap=5),
    _cue("urgent_security", 6, r"compras?|cobrancas?|transacao|transacoes|pix|transferencia|saque|debito", r"nao (?:e|foi|era|sao|foram) (?:minhas?|meus?|feit[oa]s? por mim)", gap=3),
    _cue("urgent_security", 6, r"trava|travar|trave|congela|congelar|congele|suspende|suspender|desativa|desativar", _CARD, gap=2),
    _cue("urgent_security", 6, r"(?:usando|gastando com|mexendo n[oa]|comprando com) (?:o |a )?(?:meu cartao|minha conta|meu nome)"),
    # "Carteira" também é a de trabalho, e a esquecida em casa não está na mão de ninguém.
    _cue("urgent_security", 6, r"(?:esqueci|perdi|deixei|larguei|roubaram|levaram|furtaram) (?:a |minha |a minha )?(?:carteira|bolsa|mochila)(?! de (?:trabalho|motorista|identidade|habilitacao))(?!.* (?:em casa|no trabalho))"),
    _cue("urgent_security", 6, r"passei|informei|dei|contei|mandei|falei|entreguei", r"(?:o |a |meu |minha )(?:senha|codigo|token|cvv)", gap=1),
    _cue("urgent_security", 6, r"ligou|ligaram|mandou mensagem|mandaram mensagem", r"(?:dizendo|falando) que (?:era|eram) d[oa] banco", gap=2),
    _cue("urgent_security", 6, r"nao (?:reconheco|fiz|autorizei)", r"compras?|cobrancas?|transacao|gasto|pix|debito|transferencia", gap=3),
    _cue("urgent_security", 6, r"fizeram|tiraram|sacaram|transferiram|usaram|entraram|mexeram|invadiram|hackearam|clonaram", r"minha conta|meu cartao|meu dinheiro|meu nome|minha senha", gap=4),
    _cue("urgent_security", 6, r"conta", r"(?:foi )?(?:invadida|hackeada|clonada|roubada)", gap=2),
    _cue("urgent_security", 6, r"(?:cai|caindo|vitima|sofri|levei)", r"golpe|fraude", gap=3),
    _cue("urgent_security", 6, r"fui (?:assaltad[oa]|roubad[oa]|furtad[oa]|hackead[oa]|enganad[oa])|denunciar (?:um |uma )?(?:golpe|fraude)"),
    _cue("urgent_security", 6, r"nao (?:acho|encontro|sei onde esta)", rf"(?:o )?meu (?:{_CARD})", gap=1),
    _cue("urgent_security", 6, r"compras?|cobrancas?|gastos?", r"estranh[oa]s?|suspeit[oa]s?|desconhecid[oa]s?", gap=1),
    _cue("urgent_security", 6, rf"(?<!can )(?<!could )(?:{_INTRUDER})", _INTRUDES, _MINE, gap=3),
    _cue("urgent_security", 6, r"entraram|acessaram|invadiram|hackearam|usaram|clonaram|gastaram|compraram|(?:tao|estao|andam) (?:usando|mexendo|gastando)", _MINE, gap=3),
    _cue("urgent_security", 6, r"contestar|contesto|dispute|estornar|estorno|chargeback", r"compras?|cobrancas?|purchases?|charges?|transactions?|transac\w+|payments?", gap=3),
    _cue("urgent_security", 6, r"gave|given|shared|sent|told|passei|dei|informei|mandei|contei|passou|deu|informou", _SECRET, gap=5),
    _cue("urgent_security", 6, r"clicked|cliquei|clicou", r"links?", gap=5),
    _cue("urgent_security", 6, r"money|cash|funds|balance|dinheiro|grana|saldo", r"missing|disappeared|vanished|was taken|(?:gone|moved)(?: \w+){0,2} (?:from|out of)|(?:has |have )?moved$|sumiu|desapareceu|sumindo|evaporou", gap=4),
    _cue("urgent_security", 6, r"(?:guy|man|woman|person|someone|somebody|cara|homem|mulher|pessoa|alguem)", r"pretend\w*|claim\w*|fingi\w+|dizendo ser|se passando|se passou", r"bank|banco|voces|you|gerente|manager", gap=5),
    _cue("urgent_security", 6, r"estelionato|estelionatario|vitima d[eo]|clonagem"),
    _cue("urgent_security", 6, r"fez|fizeram|abriram|abriu|pegaram|pegou", r"(?:n?o|em) meu nome", gap=5),
    _cue("urgent_security", 6, r"sumiu|desapareceu|sumiram", r"dinheiro|grana|saldo", gap=4),
    _cue("urgent_security", 6, r"stole|stolen|robbed|snatched|roubaram|furtaram|levaram|roubado|furtado", r"phone|cellphone|wallet|purse|bag|celular|telefone|carteira|bolsa", gap=4),
    _cue("urgent_security", 6, r"phone|cellphone|wallet|purse|bag|celular", r"(?:was |got |been |foi )(?:stolen|snatched|roubado|furtado|robbed)", gap=2),
    _cue("urgent_security", 6, r"(?:acho que|parece|sera que|foi|e|possivel|suspeita de|think|looks like|seems|is this|was|possible|suspect)", r"(?:um |uma |a )?(?:golpe|fraude|scam|fraud|phishing)", gap=2),
    _cue("urgent_security", 6, r"golpistas?|estelionatario|falso (?:funcionario|atendente|gerente)"),
    _cue("urgent_security", 6, r"pedindo|pediram|pediu", r"(?:a )?minha senha|meu codigo", gap=1),
    # Dados pessoais
    _cue("my_data", 5, r"apagar|apaga|excluir|exclui|deletar|deleta|remover|exportar|baixar|copia|acessar|mostrar?|mostre|quais|que", r"(?:os |dos )?(?:meus )?dados(?! financeiros)", gap=2),
    _cue("my_data", 5, r"o que", r"(?:sabe|sabem|tem|guarda|guardam) (?:sobre|de) mim", gap=2),
    _cue("my_data", 5, r"(?:que|quais) (?:informacoes|dados|coisas)", r"(?:sobre|de) mim", gap=4),
    _cue("my_data", 5, r"apagar|apaga|excluir|exclui|deletar|deleta|remover|remove", r"tudo", r"(?:sobre|de) mim", gap=3),
    _cue("my_data", 5, r"lgpd|privacidade|dados pessoais"),
    _cue("my_data", 5, r"(?:com|usam|usa|protegem|vendem|compartilham)", r"(?:os |as )?(?:meus dados|minhas informacoes)", gap=1),
    _cue("my_data", 5, r"esquece|esqueca|esquecer|apaga|apagar", r"(?:de|sobre) mim|meu historico", gap=5),
    # Fora do escopo do assistente, mas assunto de banco
    _cue("unsupported_service", 5, _LIMIT, r"(?:diario |noturno |para |por |d[aeo] |no |na |nas |nos )+(?:meu |minha |fazer )?(?:pix|transferencias?|saques?|ted|cheque especial|emprestimos?|transferir|sacar|boletos?)", gap=1),
    _cue("unsupported_service", 5, r"want|need|get|order|apply|open|request", r"(?<!my )(?:another|new|second|different|other) (?:credit )?card", _LIMIT, gap=4),
    _cue("unsupported_service", 3, r"activate|unlock|unblock|link", r"cards?|app|account", gap=3),
    _cue("unsupported_service", 3, r"what|how much|why|is there", r"(?:the )?(?:interest|late fee|annual fee)", gap=3),
    _cue("unsupported_service", 5, r"(?:pix|transfer|transfers|withdrawal|atm|cash|overdraft|debit|loan|wire|payment) limits?"),
    _cue("unsupported_service", 5, _LIMIT, r"(?:for|on|to) (?:my |the )?(?:how much i can )?(?:pix|transfers?|withdrawals?|withdraw|overdraft|wires?|atm|loans?)", gap=1),
    _cue("unsupported_service", 2, r"vencimento|due date|valor", r"faturas?|boletos?|bill|invoice", gap=2),
    _cue("unsupported_service", 5, r"encerrar|fechar|cancelar|cancelo|encerro|fecho|encerra|cancela|apagar|apaga|excluir|exclui|deletar|deleta", r"(?:a |minha )?conta(?! \w*salario)|meu cartao|o cartao", gap=1),
    _cue("unsupported_service", 5, r"atualizar|mudar|alterar|trocar|corrigir|atualiza|muda", r"endereco|telefone|email|e mail|senha|celular|cep", gap=2),
    _cue("unsupported_service", 3, r"esqueci|perdi|trocar|recuperar|desbloquear|redefinir", r"senha", gap=2),
    _cue("unsupported_service", 3, r"quero|queria|preciso|pedir|solicitar|fazer|fazem|contratar|voces tem|tem|oferecem|oferece|como", r"cartao de credito|cartao novo|novo cartao|emprestimos?|financiamento|seguro|consorcio|investimentos?|poupanca|portabilidade", gap=3),
    _cue("unsupported_service", 2, r"quero|queria|preciso|gostaria|posso|consigo|como|onde|tem|voces|me (?:manda|mandem|envia|passa|da)|cancela|cancelar|qual|quanto", _SERVICE_PT, gap=5),
    _cue("unsupported_service", 1, _SERVICE_PT),
    _cue("unsupported_service", 3, _CARD, r"(?:novo |fisico )?(?:nao|num|nunca|ainda) (?:\w+ )?(?:chegou|chego|chega|veio|foi entregue)", gap=2),
    _cue("unsupported_service", 3, r"abrir|abro|abre|abra", r"(?:uma |outra |a )?conta(?! de demonstracao| de teste)", gap=1),
    # Só o infinitivo: "pago 200 de luz" é uma despesa contada na entrevista.
    _cue("unsupported_service", 2, r"pagar|como pago", rf"(?:a |o |um |uma |minha |meu |as |minhas )?(?:{_BILL})", gap=0),
    _cue("unsupported_service", 2, r"mandar|enviar", r"dinheiro", gap=1),
    _cue("unsupported_service", 2, r"horario|endereco|telefone", r"agencias?", gap=2),
    _cue("unsupported_service", 2, r"juros", r"emprestimos?|financiamento|cartao", gap=3),
]  # fmt: skip

# ------------------------------------------------------------------ pistas em inglês

_CUES_EN = [
    _cue("credit_limit", 1, r"limits?|credit(?! cards?)|balance(?! sheet)"),
    _cue("score_info", 1, _SCORE),
    _cue("credit_limit", 2, r"(?:how much|the most|the max|the maximum)", r"i can", r"spend|put|charge|use", gap=1),
    _cue("credit_limit", 2, r"how much", r"(?:can|could|may) i (?:spend|use)|(?:limit|credit) (?:do i have|is left|have i got)|(?:is )?available", gap=2),
    _cue("credit_limit", 2, r"how much (?:am i|are we|i am|we are) (?:allowed|able) to (?:spend|charge|use|borrow)"),
    _cue("request_increase", 3, _RAISE, _LIMIT_OR_CREDIT, gap=4),
    _cue("request_increase", 3, r"(?:bump|boost|raise|move|push|get|bring) me up to", _VALUE, gap=0, strict=True),
    _cue("request_increase", 2, r"can we (?:go|move|get) (?:up )?to", rf"(?:{_VALUE})(?=$| reais| please| instead| now)", gap=0, strict=True),
    _cue("request_increase", 3, r"more|extra|additional", r"room|headroom|leeway|spending power", _CARD + r"|limit|credit", gap=2, strict=True),
    _cue("request_increase", 3, rf"{_LIMIT}|credit line", r"too (?:low|small|tight|short)", gap=3, strict=True),
    _cue("request_increase", 3, r"extend|extending", _LIMIT_OR_CREDIT, gap=4, strict=True),
    # "I have no more credit" e "my limit is higher than I need" contam; não pedem.
    _cue("request_increase", 3, rf"(?<!no )(?<!any )(?<!much )(?:higher|bigger|larger|more|greater|extra|additional) (?:\w+ )?(?:{_LIMIT_OR_CREDIT})"),
    _cue("request_increase", 3, _LIMIT_OR_CREDIT, r"increase|raise|enhancement|upgrade|extension", gap=0),
    _cue("request_increase", 3, r"get|have|want|need|like|see", _LIMIT_OR_CREDIT, r"(?:to be |to go )?(?:raised|increased|higher|bigger|up)(?! than)", gap=3),
    _cue("request_increase", 3, _LIMIT_OR_CREDIT, r"(?:not|is not) (?:enough|high enough)", gap=1),
    _cue("request_increase", 3, r"can|could|may|would|will|want|need|like|make|let", _LIMIT_OR_CREDIT, r"(?:to )?(?:go|be) (?:up|higher|bigger)", gap=1),
    _cue("request_increase", 3, r"^(?:(?:please|just|hey|ok|and|can you|could you|would you|i want to|i want you to|i need to) )*up (?:my|the|our)", _LIMIT_OR_CREDIT, gap=1),
    _cue("request_increase", 3, r"add|adding|adiciona|adicionar|acrescenta|acrescentar|soma", r"(?:to|no|ao|em|on) (?:my |the |meu |the |o )?(?:card |cartao )?" + f"(?:{_LIMIT_OR_CREDIT})", gap=4, strict=True),
    _cue("request_increase", 3, r"push", _LIMIT_OR_CREDIT, gap=2),
    _cue("request_increase", 3, r"improve", _LIMIT, gap=2, strict=True),
    _cue("request_increase", 2, r"(?:want|need|request|like|get) (?:a |an |the )?(?:increase|raise it)"),
    _cue("request_increase", 3, r"increase|raise|enhancement|upgrade|extension|expansion", r"(?:of|in|on|to|for) (?:my|the|our)", _LIMIT_OR_CREDIT, gap=1),
    _cue("request_increase", 3, r"(?:a )?(?:bit|little|lot|touch) more|some more|a few more", r"credit|limit|room|space|spending power", gap=1, strict=True),
    # "Make my limit reach 5k", "could my limit be 6,000?"
    _cue("request_increase", 3, r"make|get|have|want|bring|take|push|can|could|possible", _LIMIT, rf"(?:to |up to |be |reach |go to |hit )+(?:r )?(?:{_VALUE})", gap=2, strict=True),
    _cue("request_increase", 3, r"(?:can|could|may|would)", _LIMIT, r"be (?:raised|increased|higher|bigger|extended|bumped)", gap=2),
    _cue("request_increase", 2, r"raise|increase|bump", r"it", gap=0),
    _cue("decrease_limit", 3, rf"{_LOWER}|smaller|less", _LIMIT_OR_CREDIT, gap=4),
    _cue("decrease_limit", 3, r"(?:put|bring|set|move|take|turn)", _LIMIT, r"back|down", gap=2),
    _cue("decrease_limit", 3, r"take|knock|shave|remove", rf"(?:{_VALUE})", r"off|from", _LIMIT, gap=1, strict=True),
    _cue("decrease_limit", 3, r"want|need|give|restore|bring|get|have", r"(?:old|previous|former|original)", _LIMIT, gap=2, strict=True),
    _cue("decrease_limit", 3, _LIMIT, r"too high|too big|too much", gap=1),
    _cue("decrease_limit", 3, _LIMIT_OR_CREDIT, r"(?:more|higher|bigger|larger) than (?:what )?i (?:need|want|use|spend|can)", gap=2),
    _cue("decrease_limit", 3, r"make|get|want|like|have|need|keep", _LIMIT, r"(?:to be |to go |be |go )?(?:smaller|lower|less|down|reduced|lowered)", gap=2),
    _cue("decrease_limit", 3, _LIMIT, r"reduction|decrease|cut|downgrade", gap=0),
    _cue("decrease_limit", 3, r"reduction|decrease|downgrade", r"(?:of|in|on|to|for) (?:my|the|our)", _LIMIT_OR_CREDIT, gap=1),
    _cue("decrease_limit", 5, r"(?:put|bring|set|take|change|move|switch|turn|get)", r"(?:it|this|that|limit) back", r"to (?:what|how|where|the (?:old|original|previous)|\d+)|(?:down|please|now)|as it was", gap=2, strict=True),
    _cue("decrease_limit", 3, rf"(?:set|put|keep|cap) (?:my |the )?(?:{_LIMIT}) (?:at|to) (?:r )?(?:{_VALUE})(?: reais)?", r"only|max|maximum|tops", gap=0, strict=True),
    _cue("decrease_limit", 4, r"cancel|undo|revert|reverse|take back|take away|remove|get rid of", r"increase|raise", gap=2),
    _cue("decrease_limit", 5, rf"do not (?:need|want|use) (?:to have )?(?:such a|so|that|this|a) (?:high|big|large|much) (?:of )?(?:an? )?(?:{_LIMIT})"),
    _cue("decrease_limit", 5, rf"do not (?:need|want|use) (?:a )?(?:{_LIMIT}) (?:that|this|so) (?:high|big|large)"),
    _cue("interview", 4, r"improve|improving|raise|increase|increasing|boost|fix|grow|build|higher|better", _SCORE, gap=3),
    _cue("decrease_limit", 3, r"go back to|return to|restore", r"(?:my )?(?:old|previous|original|former)", _LIMIT, gap=1),
    _cue("decrease_limit", 5, r"do not (?:need|want|use) (?:that much|so much|this much|all this|all that)", _LIMIT_OR_CREDIT, gap=1),
    _cue("interview", 3, r"improve", r"credit", gap=1),
    _cue("interview", 3, r"(?:started|got|have|found) a new", r"job|position", gap=1),
    _cue("interview", 3, r"(?:got|had|received|gave me) (?:a |my )?(?:pay |salary )?(?:raise|rise|promotion)|(?:was|got|been) promoted"),
    _cue("interview", 3, r"(?:changed|switched) (?:my )?(?:jobs?|careers?|employers?)"),
    _cue("interview", 3, r"(?:i|we) (?:am |are |now )?(?:earn|earning|make|making) (?:\w+ )?more (?:now|than before|these days)", when="tells"),
    _cue("interview", 3, r"update|updating|change|edit|correct|redo", r"profile|income|salary|details|information|info|job|employment", gap=3),
    _cue("interview", 3, r"income|salary|(?<!minimum )wages?|earnings|pay|paycheck|expenses", r"(?:went|has gone|goes) (?:up|down)|changed|increased|decreased|dropped|is higher|is lower", gap=1),
    _cue("interview", 2, r"(?<!job )(?<!after the )(?<!before the )interview(?! (?:with|at|for|on)(?!\w))|questionnaire"),
    _cue("interview", 3, r"answer|responder|refazer|redo|retake", r"(?:the |your |as |those )?(?:questions|perguntas)", gap=1),
    _cue("interview", 1, r"profile|income"),
    _cue("exchange_rate", 2, r"exchange rates?|currency|currencies|conversion rate"),
    _cue("exchange_rate", 1, r"exchange|convert|conversion"),
    _cue("explain_decision", 4, _WHY_EN, _REFUSED_EN, gap=6),
    _cue("explain_decision", 4, _WHY_EN, _LIMIT, gap=6),
    _cue("explain_decision", 4, _WHY_EN, r"drop|dropped|go down|went down|lowered|reduced|decreased|fall|cut", gap=5),
    _cue("explain_decision", 4, r"who (?:changed|raised|increased|lowered|touched|messed with|set|put|did)", rf"{_LIMIT}|that|this", gap=2),
    # "Can you cut my limit?" pede; "you cut my limit" conta.
    _cue("explain_decision", 4, r"(?<!can )(?<!could )(?<!will )(?<!would )(?:you|they|bank) (?:just |already )?(?:raised|increased|lowered|reduced|decreased|cut|dropped|changed)", _LIMIT, gap=2),
    _cue("explain_decision", 4, _LIMIT, r"(?:was|got|has been|have been) (?:raised|increased|lowered|reduced|decreased|cut|dropped|changed)", gap=0),
    _cue("explain_decision", 4, r"(?:never|did not) (?:ask|asked|request|requested|authorize|authorized)", rf"increase|raise|{_LIMIT}", gap=4),
    _cue("explain_decision", 4, r"explain|understand", r"decision|denial|rejection|refusal|outcome", gap=3),
    _cue("explain_decision", 4, r"reason", r"denied|denial|rejection|rejected|refusal|decision", gap=5),
    _cue("request_status", 5, r"status|update|progress|news|hear back|answer|cancel|withdraw", _REQUEST_NOUN, gap=4),
    _cue("request_status", 5, r"(?:was|is|has|did)", rf"(?:my|the) (?:limit )?(?:increase|{_REQUEST_NOUN})", r"approved|denied|reviewed|accepted|gone through|go through|ready|processed", gap=2),
    _cue("request_status", 5, r"did you|have you|has|have", r"review|reviewed|look at|looked at|seen|received|process", _REQUEST_NOUN, gap=3),
    _cue("request_status", 5, r"(?:made|make|reached|reach|taken) (?:a |any |your |the )?decision", rf"{_REQUEST_NOUN}|increase|raise", gap=3),
    _cue("request_status", 5, r"news|word|update|answer", r"on|about|regarding", rf"(?:{_REQUEST_NOUN}|increase|raise|limit) (?:that )?i (?:asked for|requested|applied for|sent)", gap=2),
    _cue("request_status", 5, r"is|are", rf"(?:my|the) (?:limit )?(?:increase|raise|{_REQUEST_NOUN})", r"pending|on hold|under review|in review|being (?:reviewed|processed)", gap=2),
    _cue("request_status", 5, r"when|where", r"answer|response|reply|decision|request|application", gap=4),
    _cue("score_info", 4, r"how do you", r"come up with|calculate|get|decide|set|work out", _SCORE, gap=2),
    _cue("score_info", 4, r"what", _SCORE, r"(?:do i|would i|is|are) (?:need|needed|required)", gap=1),
    _cue("score_info", 4, r"counts?|counted", r"toward|towards|against|for", _SCORE, gap=2),
    _cue("score_info", 4, r"how (?:does|do|is|are)|what (?:is|are|does)", r"(?:a |the |my )?(?:credit )?scores?", r"work|works|calculated|computed|mean|based on|made of", gap=2),
    _cue("score_info", 4, r"what is (?:a|the) (?:credit )?score"),
    _cue("score_info", 4, r"what (?:goes into|makes up|is behind|factors into)", _SCORE, gap=3),
    _cue("score_info", 4, r"where", _SCORE, r"come from", gap=3),
    _cue("score_info", 4, r"good|bad|decent|poor|low|high", _SCORE, gap=0, when="asks"),
    _cue("score_info", 4, _SCORE, r"good|bad|decent|poor|low|high", gap=3, when="asks"),
    _cue("score_info", 5, r"affects?|influences?|hurts?|impacts?|determines?|damages?", _SCORE, gap=2),
    _cue("score_info", 5, r"(?:will|can|could|would|does) (?:this|that|it)", rf"{_LOWER}|hurt|affect|damage|change", _SCORE, gap=2),
    _cue("score_info", 4, r"why", _SCORE, gap=3),
    _cue("urgent_security", 6, r"stole|stolen|steal|lost|lose|cloned|block|blocking|missing|hacked|misplaced", _CARD, gap=3),
    _cue("urgent_security", 6, _CARD, r"(?:was |is |got |has been |were )?(?:stolen|lost|cloned|hacked|missing|compromised|gone)", gap=2),
    _cue("urgent_security", 6, r"(?:did not|never) (?:make|made|authorize|authorized|do|buy|recogni[sz]e)", r"purchase|charge|charges|transaction|payment|transfer|withdrawal", gap=3),
    _cue("urgent_security", 6, r"purchase|charge|charges|transaction|payment|transfer|withdrawal", r"(?:i )?(?:did not|never) (?:make|made|authorize|authorized|recogni[sz]e|do)", gap=3),
    _cue("urgent_security", 6, r"purchases?|charges?|transactions?|payments?|transfers?|withdrawals?", r"i (?:did not|never|do not) (?:make|made|authori[sz]ed?|recogni[sz]e|remember|do)", gap=6),
    _cue("urgent_security", 6, r"(?:did not|never) (?:buy|bought|order|ordered) (?:any of )?(?:this|that|these|those|it)"),
    _cue("urgent_security", 6, rf"(?:{_ANYONE}) (?:else )?(?:is |was |has |has been )?(?:using|used|spending on|got into|accessed)", r"my (?:card|cards|account|name)", gap=1),
    _cue("urgent_security", 6, r"(?:left|forgot|dropped) my (?:wallet|purse|handbag)(?!.* at home)"),
    _cue("urgent_security", 6, r"(?:got|been|was|were) (?:\w+ )?(?:scammed|conned|phished|defrauded|tricked|swindled)"),
    _cue("urgent_security", 6, r"freeze|lock|suspend|deactivate", _CARD, gap=2),
    _cue("urgent_security", 6, r"do not recogni[sz]e", r"purchase|charge|charges|transaction|payment|transfer", gap=2),
    _cue("urgent_security", 6, r"unauthori[sz]ed|fraudulent|identity theft|suspicious (?:activity|charge|transaction)"),
    _cue("urgent_security", 6, r"account", r"(?:was |got |has been |is )?(?:hacked|compromised|stolen|broken into)", gap=1),
    _cue("urgent_security", 6, r"(?:report|reporting|victim|there is|had)", r"fraud|scam|theft", gap=3),
    _cue("urgent_security", 6, r"(?:was|got|been) (?:robbed|mugged|hacked)"),
    _cue("urgent_security", 6, r"purchase|charge|charges|transaction|payment", r"(?:is|are|was) not mine", gap=2),
    _cue("urgent_security", 6, r"(?:can not|could not) find", r"my (?:card|cards)", gap=1),
    _cue("urgent_security", 6, r"(?:took|taken|taking|withdrew|moved)", r"money|card|cash", r"(?:from|out of|without)", gap=3),
    _cue("urgent_security", 6, _CARD, r"(?:was |were |got )taken", gap=2),
    _cue("urgent_security", 6, r"(?:gave|shared|told|sent)", r"password|pin|code", gap=2),
    _cue("urgent_security", 6, r"(?:asking|asked) for", r"my (?:password|pin|code)", gap=0),
    _cue("urgent_security", 6, r"opened|took out", r"account|loan|card", r"in my name", gap=2),
    _cue("urgent_security", 6, r"unknown|strange|weird", r"purchase|charge|charges|transaction|transactions|payment", gap=0),
    _cue("urgent_security", 6, r"(?:taken|stolen) from me|(?:levaram|tiraram|tomaram) de mim"),
    _cue("urgent_security", 6, r"fake (?:call|caller|agent|website|email|message)|scammers?|fraudsters?"),
    _cue("my_data", 5, r"(?:is|are|keep|how)", r"my (?:data|information|records)", r"safe|secure|protected|private|stored|used", gap=1),
    _cue("my_data", 5, r"wipe|erase|delete|remove", r"records|history", gap=2),
    _cue("my_data", 5, r"what|which", r"data|information|info", r"(?:about|on|of) me", gap=5),
    _cue("my_data", 5, r"delete|remove|export|download|copy|use|access", r"(?:of )?my (?:personal )?(?:data|information)", gap=1),
    _cue("my_data", 5, r"erase|delete|wipe|remove|forget", r"everything|all", r"(?:about|on|of) me", gap=4),
    _cue("my_data", 5, r"gdpr|privacy|personal data"),
    _cue("unsupported_service", 5, r"close|closing|cancel|delete", r"(?:my |the )?(?:bank )?account|(?:my |the )?credit card|my card", gap=1),
    _cue("unsupported_service", 5, r"update|change|reset|forgot|recover", r"address|phone|email|password|pin", gap=2),
    _cue("unsupported_service", 3, r"want|need|get|apply for|order|offer|have", r"credit card|new card|debit card|loans?|mortgages?|insurance|savings account|investments?", gap=2),
    _cue("unsupported_service", 2, r"mortgages?|open (?:a |an )?(?:\w+ )?savings|(?:make|making) a (?:deposit|payment|transfer|withdrawal)"),
    _cue("unsupported_service", 2, r"branch|branches", r"hours|address|open|near|close|closing", gap=2),
    _cue("unsupported_service", 2, r"copy|due date|pay|see|send", r"(?:card |credit card )?bill", gap=3),
    _cue("unsupported_service", 2, r"want|need|like|how|where|can|could|do you|which|what|when|send me|get|set up|cancel|does|is there", _SERVICE_EN, gap=5),
    _cue("unsupported_service", 1, _SERVICE_EN),
    _cue("unsupported_service", 3, _CARD, r"(?:has not|have not|not|never|still) (?:\w+ )?(?:arrived|arrive|come|been delivered|delivered|received|here)", gap=2),
    _cue("unsupported_service", 3, r"not (?:received|got|gotten)", _CARD, gap=3),
    _cue("unsupported_service", 2, r"transfer|send|wire|deposit|withdraw", r"money|cash|funds", gap=2),
    _cue("unsupported_service", 2, r"pay", r"(?:a |my |the )bills?", gap=1),
    _cue("unsupported_service", 2, r"(?:to|can i|could i|do i) pay (?:a |my |the )?\w+ bills?"),
]  # fmt: skip

_CUES = [*_CUES_PT, *_CUES_EN]

# ------------------------------------------------------------------ negação, passado, pergunta

# Muito mais larga que `_REFUSAL`, e por isso só vale para as pistas estritas.
_ANY_NEGATION = lexicon.alternatives(
    r"nao|nem|nunca|jamais|sem|ninguem|nobody|no one|para de|pare de|parem de|chega de|evita|evite"
    # "No" sozinho fica de fora: em português é a preposição de "mais folga no cartão".
    r"|not|never|no (?:need|way|more|reason)|without|stop|avoid|quit"
)
# Quem recusa. "Não consigo", "não dá pra aumentar?" e "não sei meu limite" ficam de fora:
# têm um "não" e são pedidos.
_REFUSAL = re.compile(
    r"(?<!\w)(?:"
    r"(?<!quem )(?:nao|nem|nunca|jamais) (?:\w+ ){0,1}?(?:quero|queria|preciso|precisa(?! ser)|desejo|gostaria"
    rf"|pretendo|vou querer|vou (?:{_ANY_RAISE}|{_LOWER}|atualizar|mudar|alterar|refazer|pedir|fazer)|e para|era para|mexe|mexa|muda|mude|altera|altere)"
    rf"|(?:nao|nem|nunca|jamais) (?:(?:me|o|a|meu|mais) ){{0,2}}(?:{_ANY_RAISE}|{_LOWER})"
    r"|(?:do not|not|never|does not|will not|would not) (?:\w+ ){0,1}?"
    r"(?:want|wanna|need|wish|like|interested|plan|going|touch|change)"
    rf"|(?:do not|not|never) (?:{_ANY_RAISE}|{_LOWER})"
    # "Don't you lower it" proíbe; "can't you raise it?" pede.
    rf"|(?:do not|never) (?:(?:you|ever|dare|even) ){{1,3}}(?:{_ANY_RAISE}|{_LOWER})"
    rf"|(?:under no circumstances|(?:em|sob) (?:hipotese|circunstancia) (?:alguma|nenhuma)|would hate to)"
    rf"(?: \w+){{0,2}}? (?:{_ANY_RAISE}|{_LOWER})"
    rf"|(?:changed my mind (?:about|on)|mudei de ideia (?:sobre|quanto a)|desisti d[eo])(?: \w+){{0,2}}?"
    rf" (?:{_ANY_RAISE}|{_LOWER}|aumento|increase)"
    r"|no need for (?:\w+ ){0,2}?(?:limit|increase|raise|credit)"
    # Recusas sem "não": "parem de aumentar", "stop raising", "no need to raise".
    r"|de jeito nenhum|de forma alguma|no way|ultima coisa que (?:eu )?(?:quero|preciso)|last thing (?:that )?i (?:want|need)"
    r"|(?:nem (?:pense|pensem|pensar|venha|venham)(?: em)?|nada de|sem|evit(?:a|e|em|ar)"
    rf"|(?:para|pare|parem|parar) de) (?:\w+ ){{0,1}}?(?:{_ANY_RAISE}|{_LOWER})"
    rf"|(?:stop|quit|avoid|without|refuse to|no need to|no reason to|rather not) (?:\w+ ){{0,2}}?(?:{_ANY_RAISE}|{_LOWER})"
    # "12 mil não": em português a negação também fecha a frase.
    r"|(?:\d|mil|k|milhao|milhoes|reais) nao$"
    # "quero o aumento, não a entrevista"
    r"|^(?:e |and |but |mas )?(?:nao|not) (?:a|o|as|os|um|uma|the|an|essa|esse)"
    r"|(?:no more|chega de) (?:\w+ )?(?:increases?|aumentos?)"
    # "leave my limit alone", "deixa meu limite em paz"
    r"|(?:leave|keep) (?:\w+ ){1,3}?(?:alone|as is|as it is|unchanged)"
    r"|(?:deixa|deixe|deixem) (?:\w+ ){1,3}?(?:em paz|quiet[oa]|do jeito que esta)"
    r"|not (?:after|looking (?:for|to)|asking (?:for|to|you to)|trying to)|nao estou (?:pedindo|atras de|procurando)"
    r")(?!\w)"
)
# Fala da mudança sem pedir: condição ("se aumentar, eu cancelo"), medo, opinião e o que já foi
# pedido. Não é recusa, então a regra se cala em vez de responder "reject". "Se puder aumentar" e
# "if possible" são só educação e continuam sendo pedidos.
_ONLY_TALKS_ABOUT = re.compile(
    r"^(?:(?:e|mas|and|but|so|entao) )?(?:if|unless|before|after|se|caso|antes de|depois de) "
    r"(?!(?:\w+ ){0,3}?(?:possible|can|could|may|possivel|puder\w*|pudess\w+|der|podem?)(?!\w))"
    r"|(?<!\w)(?:(?:scared|afraid|terrified|worried|nervous) (?:of|about|to)|(?:medo|receio|pavor) de"
    r"|(?:last (?:time|week|month|year)|yesterday)(?: \w+){0,2} (?:asked|requested|tried|wanted)"
    r"|(?:denied|refused|rejected|declined|negaram|negou|recusaram|recusou) (?:my|me|meu|o meu|the)"
    r"|(?:was|were) going to|eu ia|imagin[ae]|suppose|supondo|doubt|duvido"
    r"|(?:never|not|nunca|nao) (?:\w+ )?(?:said|told|mentioned|asked|disse|falei|pedi|mencionei)"
    # "Aumento de limite é cilada", "a higher limit is dangerous": opinião, com verbo de ser.
    rf"|(?:aumento (?:de|do) (?:{_LIMIT})|(?:mais|maior) (?:{_LIMIT})|(?:higher|bigger|more) (?:{_LIMIT})|(?:{_LIMIT}) (?:maior|increases?|raises?))"
    r" (?:e|sao|is|are|parece|seems?|looks?|traz|means?|makes?|brings?|costuma|virou)(?! (?:o que|what|possible|possivel|necess\w+|needed|required))"
    r"|falando (?:de|em|sobre) (?:aumento|limite)|talking about|(?:sobre|about) (?:aumento|(?:limit )?increases?)"
    # "Você aumenta o de todo mundo", "o limite aumenta sozinho": presente que conta, não pede.
    rf"|(?:{_LIMIT}) (?:\w+ )?(?:aumenta|sobe|diminui|abaixa|baixa)"
    r"|(?<!can )(?<!could )(?<!would )(?<!will )(?<!may )(?<!not )(?<!if )(?:you|they|we|banks?|people) (?:(?:always|never|only|just|keep|usually|all|guys) )*"
    r"(?:raise|increase|lower|cut|reduce|decrease)"
    # "Did you raise my limit?" pergunta o que já aconteceu.
    r"|(?<!why )(?:did|have|has|had) (?:you|they|the bank|someone|somebody|anyone|it)"
    # Outra pessoa mexendo no limite é um alerta. "Can someone raise it?" continua sendo pedido.
    r"|(?<!can )(?<!could )(?<!will )(?:someone|somebody|they|he|she|hackers?|scammers?|thief|alguem|eles?|elas?"
    r"|golpistas?|ladrao)(?! (?:pode|podem|poderia|consegue|can|could|say|says)(?!\w))(?: \w+){1,4}? "
    rf"(?:{_ANY_RAISE}|{_LOWER})"
    r"|(?:call|calls|called|calling|ligaram|ligou|mensagem|ad|email|sms|propaganda|anuncio)(?: \w+){0,2}"
    r" (?:said|saying|offering|asking|dizia|dizendo|falando|oferecendo|pedindo)"
    r"|would (?:only|just)|would be (?:a |an )?(?:\w+ )?(?:disaster|mistake|nightmare|bad|terrible|risky)"
    r"|so (?:me )?(?:faria|ia|iria|vai|pioraria|atrapalharia)"
    r"|seria (?:um |uma )?(?:\w+ )?(?:absurdo|erro|desastre|pesadelo|problema|pessim[oa]|ruim)"
    r")(?!\w)"
)
# "why do you not raise my limit?" sugere, não recusa.
_WHY_NOT = re.compile(r"(?<!\w)(?:why|por que|porque)(?: \w+){0,3} (?:nao|not)(?!\w)")
_OWNED_OR_PAST = lexicon.alternatives(
    r"tenho|tinha|era|eram|foi|estava|gastei|usei|paguei|devo|devendo|ganho|recebo|ganhei|caiu"
    # "I make 5k" conta uma renda; "make it 5k" pede.
    r"|sobra|sobrou|i have|i had|had|has|was|were|used to|spent|used|owe|earn|(?:i|we|and|also) make"
)
_THEM = (
    rf"(?:{lexicon.OTHER_PEOPLE}|{lexicon.DEPENDENT_NOUNS}|vizinh[oa]|colegas?|cunhad[oa]|net[oa]"
    r"|neighbou?r|colleague|coworker|cousin|uncle|aunt|nephew|niece|grand(?:son|daughter|ma|pa))"
)
# "O limite do meu filho" e "my wife's limit", que `clean` deixa como "my wife limit": o "meu" é do
# filho, e o limite é dele.
_LIMIT_OF_THEIRS = re.compile(
    r"(?<!\w)(?:limites? (?:de credito )?del[ea]s?"
    r"|limite?s? (?:de credito )?(?:d[aeo]s?|para(?: [oa]s?)?|for|of) (?:(?:meus?|minhas?|my|the) )?"
    rf"(?:{_THEM}|cpf|him|her|them)"
    rf"|(?:{_THEM}|his|her|their) (?:credit |card )?limits?)(?!\w)"
)
_MY_LIMIT = re.compile(r"(?<!\w)(?:meu|my) (?:credit |card )?limite?(?!\w)")
# "Quero sacar 9 mil do limite": o valor é do saque, não do limite.
_SPENDING = lexicon.alternatives(
    r"sacar|gastar|usar|transferir|parcelar|pagar|comprar|financiar"
    r"|withdraw|spend|use|transfer|pay|buy"
)
_PEOPLE = (
    rf"{lexicon.OTHER_PEOPLE}|filh[oa]|vizinh[oa]|cunhad[oa]|net[oa]|soci[oa]|colega|inquilin[oa]|funcionari[oa]|client[ea]|patra[oa]|genro|nora|afilhad[oa]"
    r"|son|daughter|kid|child|cousin|uncle|aunt|neighbou?r|grandmother|grandfather|grandma|grandpa"
    r"|coworker|colleague|tenant|landlord|employee|client|nephew|niece|in law|buddy"
)
# "My wife's limit" perde o apóstrofo em `clean` e vira "my wife limit", que parecia "my limit".
_THEIR_LIMIT = re.compile(
    rf"(?<!\w)(?:{_PEOPLE}) (?:\w+ )?(?:{_LIMIT}|{_SCORE}|credit)(?!\w)"
    # "O limite do cartão adicional do meu filho", "the limit on my son's card".
    rf"|(?<!\w)(?:{_LIMIT}|{_SCORE}|credito|cartao|card) (?:(?:adicional|do cartao|do cartao adicional) )?(?:d[aeo]|of|on|for)"
    rf" (?:(?:o|a|the) )?(?:(?:meu|minha|my|our|nosso|nossa) )?(?:{_PEOPLE})(?!\w)"
)
# "Meu cunhado pediu aumento": o sujeito é outra pessoa.
_THEY_DID = re.compile(
    rf"(?:(?:e|and|but|mas|so|also|o|a|the) )*(?:meus?|minhas?|my) (?:{_PEOPLE})(?: \w+){{1,}}"
)
_ABOUT_CREDIT = lexicon.alternatives(rf"{_LIMIT_OR_CREDIT}|{_SCORE}|aumento|increase|raise")
_MY_OWN = re.compile(
    rf"(?<!\w)(?:meus?|minhas?|my) (?:(?!(?:{_PEOPLE}) )\w+ ){{0,2}}?(?:{_LIMIT}|{_SCORE}|credito?|renda|salario|income|salary)(?!\w)"
)
# "Limite 9000", "9 mil de limite por favor": sem verbo, mas é só o limite e o valor.
# Com qualquer outra palavra ("9 mil de limite é muito") a frase comenta, não pede.
_AROUND_A_BARE_LIMIT = frozenset(
    """
    limite limites limit limits credito credit de do da of a o um uma an the meu my para to ate at
    em por favor please r rs brl reais real novo new ai entao so just uns about
    """.split()
)
_WISH = lexicon.alternatives(
    f"{lexicon.WISH_VERBS}|{lexicon.CHANGE_VERBS}|mudar|request|solicito|pedir|give me"
)

_QUESTION_WORD = re.compile(
    r"(?:(?:e|mas|and|but|so|entao|ai|oi|ola|hi|hey|hello|ah|voce|ok) )*"
    r"(?:qual|quais|quanto|quanta|quantos|quantas|quando|onde|quem|como|por que|pq|o que|que horas"
    r"|cade|sera que|compensa|vale a pena|adianta"
    # "Devo 5 mil ao banco" conta uma dívida; "devo aumentar" pergunta.
    rf"|(?:eu )?(?:devo|deveria) (?:{_ANY_RAISE}|{_LOWER})"
    r"|(?:does|do|did|will|would|can|could|is) (?:raising|increasing|lowering|reducing|getting|asking)"
    r"|what|which|how|when|where|who|why|whose"
    r"|(?:is|are|was|were|am|do|does|did|has|have|had|will|would|could|should|can|may)"
    r" (?:i|you|he|she|it|we|they|my|the|this|that|there|your)"
    # "Does everyone get 5000?" pergunta dos outros. "Can anyone raise my limit?" pede.
    r"|(?:is|are|do|does|did|has|have)(?: (?:most|many|other|all|some|your|any))?"
    r" (?:people|customers|clients|users|others|folks|most|everyone|everybody|anyone|anybody))(?!\w)"
)
_INDIRECT_QUESTION = lexicon.alternatives(
    r"(?:quero|queria|gostaria de|preciso) (?:saber|entender)|me (?:diz|diga|fala|explica)"
    r"|(?:want|like|need) to (?:know|understand)|tell me|i wonder|wondering"
)
# "Pode aumentar meu limite?" e "can I get a higher limit?" pedem uma ação com educação.
_POLITE_REQUEST = re.compile(
    r"(?<!\w)(?:"
    r"(?:voce |voces )?(?:pode|podem|poderia|poderiam|consegue|conseguem|da para|daria para|tem como"
    r"|teria como|sera que da para|posso|como (?:faco|eu faco|fazer) para|que tal|como"
    r"|(?:e|seria) possivel|(?:tem|teria|existe) (?:jeito|forma|possibilidade) de)"
    rf" (?:\w+ ){{0,2}}?(?:{_ANY_RAISE}|{_LOWER}|{lexicon.CHANGE_VERBS}|ter|pedir|solicitar|ser|atualizar|fazer|ver|melhorar)"
    # "I was wondering if you could...": o rodeio é educação, e o pedido vem logo depois.
    r"|(?:(?:can|could|would|will|may) (?:not )?(?:you|i|we|anyone|anybody|someone|somebody)|if (?:you|i|we) (?:can|could|would)"
    r"|(?:is|would) it (?:be )?possible to|is there (?:a|any) way to)"
    r" (?:(?:please|kindly|possibly|like|maybe|just) )?"
    rf"(?:{_ANY_RAISE}|{_LOWER}|{lexicon.CHANGE_VERBS}|up|have|request|ask|apply|update|improve|show|check|give|do something|help)"
    r"|how (?:do|can|could|would) i (?:\w+ ){0,1}?"
    rf"(?:{_ANY_RAISE}|{_LOWER}|{lexicon.CHANGE_VERBS}|request|ask|apply|update|improve)"
    r"|how about|what about"
    r")(?!\w)"
)


_ASKS_WHAT_FOR = re.compile(r"(?:para que|what for)$")
_ASKS_WHY = re.compile(r"(?:(?:e|mas|and|but|so|entao) )?(?:por que|porque|pq|why)(?!\w)")


def _is_question_clause(clause: str, *, marked: bool) -> bool:
    # "Why would I raise my limit?" tem a forma do pedido educado e duvida dele.
    if _ASKS_WHY.match(clause) and not _WHY_NOT.search(clause):
        return True
    if _POLITE_REQUEST.search(clause):
        return False
    if _QUESTION_WORD.match(clause) or _INDIRECT_QUESTION.search(clause):
        return True
    if _ASKS_WHAT_FOR.search(clause):
        return True
    # "e 1000?" é uma contraproposta; "tenho 12 mil de limite?" é uma pergunta.
    words = [word for word in clause.split() if not word.isdigit() and word not in ("mil", "k", "e", "and")]
    return marked and len(words) > 2


def is_question(text: str) -> bool:
    """Pede informação. Pedido educado ("pode aumentar meu limite?") não é pergunta."""
    folded = fold(text)
    pieces = re.split(r"(?<=[?!;\n])|,(?!\d)|\.(?!\d)", folded)
    return any(
        _is_question_clause(cleaned, marked=piece.rstrip().endswith("?"))
        for piece in pieces
        if (cleaned := clean(piece))
    )


def _refuses(clause: str) -> bool:
    return _REFUSAL.search(clause) is not None and _WHY_NOT.search(clause) is None


def _backs_off(parts: list[str]) -> bool:
    """A última oração desiste do que as outras pediram ("raise it to 9k, but not today").

    Só a última: em "9 mil não, 10 mil" e "no, raise it" a recusa veio antes do pedido.
    """
    said = [clause for clause in parts if not _THANKS.fullmatch(clause)]
    if len(said) < 2:
        return False
    last = re.sub(r"^(?:mas|but|so que|and|e) ", "", said[-1])
    if last == "desisti" and any(framing.only_mentions(clause) for clause in said[:-1]):
        # "Eu ia baixar o limite, mas desisti" conta a história toda: não há pedido para recusar.
        return False
    return control(last) in ("no", "cancel") or _NOT_FOR_NOW.fullmatch(last) is not None


_NOT_FOR_NOW = re.compile(
    r"not (?:today|now|yet|anymore|any more|right now|this (?:time|month|year))|i can not afford (?:it|that)|no way"
    r"|forget it|never mind|deixa para la|esquece|nem pensar|deus me livre"
)


def is_negated(text: str) -> bool:
    """A mensagem recusa a ação que cita, e nenhuma outra oração a pede.

    "não quero 10 mil, quero 12 mil" não está negada: a segunda oração é um pedido. "12 mil
    não, 10 mil" também não.
    """
    parts = clauses(text)
    if _backs_off(parts):
        return True
    refused = False
    for clause in parts:
        if _refuses(clause):
            refused = True
        elif _is_only_a_value(clause):
            return False
        elif _WISH.search(clause) and (find_amounts(clause) or _action_in(clause)):
            return False
    return refused


def _is_only_a_value(clause: str) -> bool:
    """ "9 mil de limite por favor", "limite 9000", "10 mil": o valor e mais nada."""
    found = scan(clause).found
    around = clause[: found[0].start] + clause[found[-1].end :] if found else clause
    has_value = bool(found) or any(char.isdigit() for char in clause)
    known = _AROUND_A_BARE_LIMIT | lexicon.MULTIPLIERS.keys()
    return has_value and all(word in known or word.isdigit() for word in around.split())


# ------------------------------------------------------------------ assunto de fora

# Temas, não frases: pergunta aberta ("quem descobriu o brasil?") continua sem rótulo,
# porque nenhum vocabulário fechado cobre conhecimento geral sem errar no resto. Ficaram
# de fora palavras que também são de banco: "receita" (renda, Receita Federal), "time"
# (equipe), "capital" (de giro), "tempo" (prazo), "gas" e "power" (contas da casa).
_OFF_TOPIC = lexicon.alternatives(
    r"speed limits?|age limits?|limites? de (?:velocidade|idade)|"
    r"previsao do tempo|clima|chuva|chover|chovendo|calor|nublado|temperatura"
    r"|futebol|basquete|volei|jogos?|placar|campeonato|torcedor"
    r"|piadas?|poemas?|poesia|filmes?|novela|musicas?|cinema|horoscopo|signo|fofoca"
    r"|dever de casa|licao de casa|trabalho d[ae] escola|redacao|equacao|matematica|traduzir|traducao"
    r"|copa do mundo|nevar|neve|receitas? d[eo] (?:bolo|pao|torta|frango|massa|doce)|traduz|traduza"
    r"|quanto e \d+ (?:vezes|mais|menos|x|dividido por) \d+"
    r"|world cup|snow|snowing|rain|poems?|what is \d+ (?:times|plus|minus|x|divided by) \d+"
    r"|eleicao|eleicoes|politica|politico|presidente|votar"
    r"|capital da|capital of|sentimentos|feelings"
    r"|weather|raining|sunny|temperature|football|soccer|basketball|games?|championship"
    r"|cricket|tennis|rugby|nba|nfl|premier league|olympics|goalkeeper|match|matches"
    r"|chove|chovera|sol|frio|flamengo|corinthians|palmeiras|brasileirao|libertadores|olimpiadas|gol|gols"
    # "Ok, campeão" chama a pessoa; o campeão de alguma coisa é assunto de esporte.
    r"|campeao (?:d[aeo]|mundial|brasileiro|olimpico)|(?:foi|e|sera) (?:o )?campeao"
    r"|python|javascript|html|programming|script|coding|programar|programacao"
    r"|actors?|actress|singer|netflix|episode|lyrics|riddles?|essay|novel|books?|dinosaurs?|planets?|moon|animals?"
    r"|ator|atriz|cantor|cantora|livros?|charada|planetas?|lua|dinossauros?|animal|animais|horas sao|que dia e hoje"
    r"|how (?:tall|old|far|big|deep) is|how many (?:people|countries|planets|states)|what day is (?:it|today)|curiosidades?|fun fact"
    r"|como (?:se )?(?:faz|fazer|faco|cozinha|prepara) (?:um |uma |o |a )?(?:bolo|pao|arroz|feijao|feijoada|cafe|macarrao|carne|pizza|brigadeiro|lasanha)"
    r"|(?:melhor|maior) (?:time|jogador|banda|filme|livro) (?:do|da|de)|(?:do you have|voce tem) (?:a |um |uma )?(?:girlfriend|boyfriend|wife|namorad[oa]|esposa|familia|family|filhos)"
    r"|write (?:me )?(?:an? )?(?:email|letter|story|song|poem|essay)|escreve(?:r)? (?:um|uma) (?:carta|texto|historia|redacao|email)"
    r"|population of|president of|who (?:invented|wrote|discovered|painted)|quem (?:inventou|escreveu|pintou)|meaning of life|sentido da vida"
    r"|restaurants?|restaurantes?|pizza|cook|bake|cozinhar|headache|dor de cabeca|dieta|diet|workout"
    r"|what time (?:does|do) \w+ (?:\w+ )?(?:open|close|shut)|que horas (?:abre|fecha)|what time is it"
    r"|jokes?|poetry|movies?|films?|songs?|music|horoscope|zodiac|gossip|recipes?"
    r"|homework|equation|maths?|translate|translation|elections?|politics|president"
)
_ASSISTANT_IDENTITY = re.compile(
    r"(?<!\w)(?:voce e (?:um |uma )?(?:humano|humana|pessoa|robo|bot|maquina|ia|real|de verdade)"
    r"|(?:qual|como) (?:e )?(?:o )?seu nome|quantos anos voce tem"
    r"|what is your name|how old are you"
    r"|are you (?:a |an )?(?:real )?(?:human|person|robot|bot|machine|ai|chatbot|real))(?!\w)"
)
# Um destes na frase veta `off_topic`: responder "só falo de banco" a quem perdeu o cartão
# no cinema é pior do que mostrar o menu.
_BANKING_CONTEXT = lexicon.alternatives(
    r"agencias?|anuidade|assalt\w+|aplicativo|app|atendente|atendimento|bancos?|boletos?|cartao"
    r"|cartoes|cashback|cobrancas?|comprar|comprei|compras?|cpf|debito|depositos?|dinheiro"
    r"|dividas?|emprestimos?|estorno|extratos?|faturas?|financiamento|fraude|furt\w+|gerente|golpe"
    r"|investimentos?|juros|pagamentos?|pagar|paguei|parcelas?|pix|poupanca|roub\w+|sacar|saque"
    r"|seguro|senha|tarifas?|taxas?|transferencias?|transferir"
    r"|accounts?|cards?|banks?|payments?|pay|paid|bills?|loans?|money|fees?|interest|transfers?"
    r"|password|branch|refund|charges?|charged|purchases?|buy|bought|deposits?|withdraw\w*|debts?"
    r"|insurance|fraud|scam|stolen|stole"
)
# "conta" é substantivo ("minha conta") e verbo ("me conta uma piada").
_ACCOUNT_NOUN = re.compile(
    r"(?<!\w)(?:(?:minha|sua|na|da|abrir|fechar|abrir uma|numero da) contas?"
    r"|contas? (?:corrente|digital|salario|poupanca|conjunta))(?!\w)"
)
# "sou professor de matemática": o cliente fala de si, e profissão importa para o crédito.
_SELF_DESCRIPTION = re.compile(
    r"^(?:eu )?(?:sou|trabalho (?:com|como|de|em|na|no|para))(?!\w)"
    r"|^i (?:am an? |work (?:with|as|in|at|for) )"
)
# Pede algo, mas não responde a uma oferta: "PODE repetir?" e "QUERO falar com alguém".
_NOT_AN_ANSWER = lexicon.alternatives(
    r"nao entendi|nao compreendi|como assim|repetir|repete|explicar|explica|esclarecer|reformular"
    r"|falar de novo|dizer de novo|falar com|me atender|repeat|rephrase|explain|not understand"
)
# "Obrigadaa": ênfase com uma letra a mais. Com três ou mais, quem resolve é `clean`.
_DOUBLED_END = re.compile(r"([^\W\d_])\1$")
_THANKS = re.compile(f"{lexicon.THANKS_PT}|{lexicon.THANKS_EN}")
_GREETING = re.compile(f"{lexicon.GREETING_PT}|{lexicon.GREETING_EN}")
_GREETING_FIRST = re.compile(rf"(?:{lexicon.GREETING_PT}|{lexicon.GREETING_EN})(?!\w)")
# "Não quero outro pedido, só saber daquele": a recusa abre a frase, e o que se quer vem depois.
_SAYS_WHAT_INSTEAD = re.compile(
    r"(?:(?:mas|but|e|and) )?(?:so|apenas|somente|just|only|quero|queria|i (?:just |only |would |want|need))(?!\w)"
)
_PLEASANTRY = re.compile(
    rf"(?:{lexicon.GREETING_PT}|{lexicon.GREETING_EN}|{lexicon.PLEASANTRY})(?: (?:{lexicon.TRAILING_FILLERS}))*"
)
_CONTROL_INTENT = {"yes": "confirm", "no": "reject", "cancel": "reject", "goodbye": "goodbye"}

# "Obrigada pela ajuda com o limite": o assunto está dentro do agradecimento.
_THANKS_AT_LENGTH = re.compile(
    rf"(?:(?:{lexicon.LEADING_FILLERS}|muito|many|finally|finalmente|nossa|wow|ah|e|and|mas|but|then|so much|yes|sim|eu|i|we|a gente|really|do|so) )*?"
    r"(?:obrigad[oa]|obrigadao|brigad[oa]|brigadao|brigadinh[oa]|valeu|agradec\w+|grat[oa]|gratidao|thanks|thank you|ty|cheers|appreciate|appreciated)(?!\w)(?: \w+){0,12}"
)
_NOT_JUST_THANKS = lexicon.alternatives(
    r"mas|but|nada|nothing|quero|queria|preciso|gostaria|want|need|can|could|pode|podem|poderia|would|if|se|nao|not|no|never|nunca|when|quando|you (?:to|can)"
)


def _is_thanks(clause: str) -> bool:
    if _THANKS.fullmatch(clause) or _THANKS.fullmatch(_DOUBLED_END.sub(r"\1", clause)):
        return True
    return _THANKS_AT_LENGTH.fullmatch(clause) is not None and not _NOT_JUST_THANKS.search(clause)


_GOES_AHEAD = lexicon.alternatives(lexicon.GOES_AHEAD)


# "Tenho sim, no cartão": diz onde, e continua sendo sim.
_SAYS_WHERE = re.compile(
    r"(?:(?:so|apenas|just|only) )?(?:no|na|nos|nas|em|on|in|com|with)(?! (?:teoria|theory|principio|principle|partes?|part)(?!\w))(?: \w+){1,4}"
)


def _is_only_a_yes(parts: list[str]) -> bool:
    """ "Sim claro, e eu sou o papa" zomba, e "exato, esse é o problema" reclama. `confirm` pode
    gravar, então só vale quando o que acompanha o "sim" também aceita."""
    return all(
        control(clause) == "yes"
        or _is_thanks(clause)
        or _PLEASANTRY.fullmatch(clause)
        or re.fullmatch(lexicon.LEADING_FILLERS, clause)
        or (_SAYS_WHERE.fullmatch(clause) and not framing.mocks(clause))
        or (_GOES_AHEAD.search(clause) and not framing.only_mentions(clause) and not _ANY_NEGATION.search(clause))
        for clause in parts
    )


# "Bye" e "tchau" no fim de uma frase curta despedem do mesmo jeito.
_ENDS_WITH_BYE = re.compile(
    r"(?:\w+ ){0,8}(?:bye|bye bye|goodbye|good bye|tchau|xau|adeus|ate logo|ate mais|see you|see ya|see you (?:later|soon|tomorrow|around))(?: (?!(?:nao|not|money|dinheiro|cash)(?!\w))\w+){0,3}"
)


_NOT_LEAVING_YET = lexicon.alternatives(lexicon.NOT_LEAVING_YET)
_CONDITIONS_A_YES = lexicon.alternatives(lexicon.CONDITIONS_A_YES)


def _says_goodbye(text: str, parts: list[str]) -> str | None:
    """Uma oração despede e nenhuma outra pergunta ou pede. Encerrar no meio de um assunto custa
    um novo login, então qualquer dúvida desfaz."""
    if "?" in text:
        return None
    goodbye = next((c for c in parts if control(c) == "goodbye" or _ENDS_WITH_BYE.fullmatch(c)), None)
    others = [clause for clause in parts if clause != goodbye]
    if goodbye is None or _NOT_JUST_THANKS.search(goodbye):
        return None
    if any(
        _NOT_LEAVING_YET.search(clause) or _CONDITIONS_A_YES.match(clause)
        for clause in others
        if control(clause) is None and not _is_thanks(clause)
    ):
        return None
    calm = all(
        _is_thanks(c) or _GREETING.fullmatch(c) or control(c) in ("goodbye", "yes", "no")
        or (len(c.split()) <= _SMALL_TALK_LENGTH and not (_ASKS_FOR.search(c) or _WISH.search(c)))
        for c in others
    )
    return goodbye if calm else None


def _is_off_topic(whole: str) -> bool:
    """Só afirma quando há um tema de fora E nenhum sinal de banco. Na dúvida, abstém-se."""
    if _SELF_DESCRIPTION.search(whole) or _BANKING_CONTEXT.search(whole):
        return False
    # "Pedi uma pizza agora" conta o dia; não pergunta nada.
    if ALREADY_ASKED.search(whole) or _ALREADY_DONE.match(whole):
        return False
    if _ACCOUNT_NOUN.search(whole):
        return False
    if _OFF_TOPIC.search(whole):
        return True
    # "Você é um robô? eu queria resolver isso": quem reclama do robô não quer saber dele.
    identity = _ASSISTANT_IDENTITY.search(whole)
    return identity is not None and len(whole.split()) - len(identity.group().split()) <= _SMALL_TALK_LENGTH


_SMALL_TALK_LENGTH = 6
_ASKS_HOW_YOU_ARE = lexicon.alternatives(
    r"tudo (?:bem|bom|certo|joia|tranquilo)|como (?:vai|vao|esta|estao)|how (?:are|is|have) (?:you|things|it|your|everyone)|alright|all right"
)


def _only_small_talk(text: str, rest: list[str]) -> bool:
    """O que vem com o "oi" não pergunta nem pede ("que calor!", "nice to meet you")."""
    other = [clause for clause in rest if not _PLEASANTRY.fullmatch(clause)]
    if "?" in text and not all(map(_ASKS_HOW_YOU_ARE.search, other)):
        return False
    return all(
        len(clause.split()) <= _SMALL_TALK_LENGTH and not (_WISH.search(clause) or _LOOKS_UP.search(clause))
        for clause in other
    )


# ------------------------------------------------------------------ pontuação


def _action_in(clause: str) -> bool:
    return any(
        cue.pattern.search(clause)
        for cue in _CUES
        if cue.weight >= 2 and cue.intent in ("request_increase", "decrease_limit", "interview")
    )


@dataclass
class _Evidence:
    # Intenções que a mensagem inteira cala: o limite é de outra pessoa, ou o tom é de ironia.
    muted: frozenset[str] = frozenset()
    # O que veio entre aspas é fala de outra pessoa.
    quoted: str = ""
    scores: dict[str, int] = field(default_factory=dict)
    terms: dict[str, list[str]] = field(default_factory=dict)
    refused: str | None = None
    # Houve um verbo de mudança que não era pedido. A mensagem tem assunto, então um "yeah" ou um
    # "claro" dela não responde a nada.
    only_mentioned: bool = False

    def add(self, intent: str, weight: int, terms: list[str]) -> None:
        if intent in self.muted:
            self.only_mentioned = True
            return
        self.scores[intent] = max(weight, self.scores.get(intent, 0))
        known = self.terms.setdefault(intent, [])
        known.extend(term for term in terms if term not in known)

    def refuse(self, intent: str, terms: list[str]) -> None:
        if intent in self.muted:
            self.only_mentioned = True
            return
        if self.refused is None or PRECEDENCE.index(intent) < PRECEDENCE.index(self.refused):
            self.refused = intent
        self.terms.setdefault("reject", []).extend(terms)


_LIMIT_WORD = lexicon.alternatives(_LIMIT)
_PROFILE_STATEMENT = lexicon.alternatives(
    r"ganho|recebo|i earn|i make|minha renda e|my income(?: is)?|my salary(?: is)?"
    r"|(?:meus? |minhas? )(?:gastos?|despesas?|aluguel) (?:e|sao)|eu gasto|i spend"
    r"|my (?:expenses|rent)(?: (?:is|are))?"
)


def _someone_elses(clause: str, position: int) -> bool:
    """ "Minha mãe quer aumentar o limite dela": o pedido não é sobre a conta do cliente."""
    theirs = (
        about_someone_else(clause, position)
        or _THEIR_LIMIT.search(clause) is not None
        or (_THEY_DID.match(clause) is not None and _ABOUT_CREDIT.search(clause) is not None)
    )
    return theirs and _MY_OWN.search(clause) is None


# Coisas que também "têm" limite. O que sobra antes de "'s limit" é o nome de alguém.
_NOT_A_PERSON = frozenset(
    """
    card account bank company credit score system app policy plan visa mastercard month year week day
    today tomorrow yesterday it that this what who he she there here let everyone everybody one
    """.split()
)
_THE_LIMIT = r"(?:(?:new|current|own|total|credit|card|card's) ){0,2}limits?(?!\w)"
# "John's limit", "Mr. Smith's credit limit". O apóstrofo some em `clean`, e "raise john limit to
# 9000" virava uma proposta na conta de quem escreveu.
_NAMED_LIMIT_EN = re.compile(rf"(?:(?:mr|mrs|ms|dr)\.? )?(?<!\w)(?P<who>[^\W\d_]+)(?:'s|(?<=s)') (?={_THE_LIMIT})")
# No celular o apóstrofo não vem: "raise johns limit". Sem ele, só o verbo na frente diz que é posse.
_NAMED_LIMIT_BARE = re.compile(
    rf"(?<!\w)(?:{_RAISE}|{_LOWER}|set|change|check|see|show(?: me)?|what is|whats) "
    rf"(?P<who>[^\W\d_]{{3,}}s) (?={_THE_LIMIT})"
)
_BARE_BUT_NOT_A_NAME = frozenset(
    "this his its ours yours cards accounts todays months years banks credits previous plus less pls various".split()
)
# "O limite do João": em português a maiúscula é o que separa a pessoa do cartão.
_NAMED_LIMIT_PT = re.compile(
    r"(?P<limit>\b[Ll]imite(?: de cr[ée]dito)? )d[aeo] (?P<who>[A-ZÀ-Ý][a-zà-ÿ]+)(?: [A-ZÀ-Ý][a-zà-ÿ]+)*"
)
_CAPITALISED_THINGS = frozenset(
    "cartao banco conta credito visa mastercard nubank itau bradesco santander inter caixa pix score cliente".split()
)


def _name_as_friend(text: str) -> str:
    """Troca o nome próprio por "my friend", que o resto das regras já sabe que é outra pessoa."""

    def in_english(match: re.Match[str]) -> str:
        return match.group() if match["who"] in _NOT_A_PERSON else "my friend's "

    def bare(match: re.Match[str]) -> str:
        who = match["who"]
        if who in _BARE_BUT_NOT_A_NAME or _BANKING_CONTEXT.search(who):
            return match.group()
        return f"{match.group()[: match.start('who') - match.start()]}my friend's "

    def in_portuguese(match: re.Match[str]) -> str:
        return match.group() if fold(match["who"]) in _CAPITALISED_THINGS else f"{match['limit']}do meu amigo"

    if (portuguese := _NAMED_LIMIT_PT.sub(in_portuguese, compose(text))) != compose(text):
        return portuguese
    folded = fold(text)
    named = _NAMED_LIMIT_BARE.sub(bare, _NAMED_LIMIT_EN.sub(in_english, folded))
    # Sem nome nenhum, o texto segue como veio: os acentos ainda separam "tô" de "to".
    return text if named == folded else named


def is_for_someone_else(text: str) -> bool:
    """O limite, ou o valor citado, é de outra pessoa ("raise my wife's limit", "my wife wants to
    raise hers to 9000", "raise John's limit"). Sem valor na oração, só a posse decide."""
    if framing.names_another_owner(text) and _MY_OWN.search(clean(text)) is None:
        # A classificação já se cala com "o limite da joana". Sem isto o fluxo não dizia por quê.
        return True
    text = _name_as_friend(text)
    return any(
        (_LIMIT_OF_THEIRS.search(clause) is not None and _MY_LIMIT.search(clause) is None)
        or _someone_elses(clause, found[0].start if (found := scan(clause).found) else 0)
        for clause in clauses(text)
    )


def _score_clause(
    clause: str, evidence: _Evidence, mood: Literal["asks", "tells"], *, backs_off: bool
) -> None:
    refused = backs_off or _refuses(clause)
    # "Pedi aumento ontem" conta um pedido feito; quem espera a resposta não pede de novo.
    only_talk = (
        _ONLY_TALKS_ABOUT.search(clause) is not None or ALREADY_ASKED.search(clause) is not None
    )
    for cue in _CUES:
        if cue.when not in (None, mood):
            continue
        match = cue.pattern.search(clause)
        if match is None:
            continue
        if cue.nameless and not _is_asked_for(clause, match):
            continue
        if cue.strict and (mood == "asks" or _ANY_NEGATION.search(clause[: match.end()])):
            continue
        if (cue.intent in _REFUSABLE or cue.intent == "score_info") and _someone_elses(clause, match.start()):
            continue
        # "Se baixarem meu limite eu fecho a conta" ameaça; não é um pedido de encerramento.
        if cue.intent == "unsupported_service" and only_talk and _LIMIT_WORD.search(clause):
            continue
        # "Quem disse que eu quero mais limite?" não quer nem ver.
        if cue.intent == "credit_limit" and cue.weight > 1 and framing.is_told_or_supposed(clause, match.start()):
            continue
        # "As perguntas da entrevista são chatas" comenta; para começar uma é preciso querer ou perguntar.
        if cue.intent == "interview" and cue.weight == 2 and mood == "tells":
            before, after = clause[: match.start()], clause[match.end() :]
            if not (framing.has_a_lead_in(before) or _STARTS_IT.search(before) or framing.is_a_fragment(before, after)):
                continue
        # "Minha renda não mudou" e "quero aumento de salário" têm as palavras, e não a novidade.
        if cue.intent == "interview" and _ANY_NEGATION.search(match.group()):
            continue
        if cue.intent == "request_increase" and _LIMIT_WORD.search(clause) is None and _PAY_RISE.search(clause):
            evidence.only_mentioned = True
            continue
        if (
            cue.intent in _CHANGES_THE_LIMIT
            and not refused
            and cue.weight < 5
            and (not _is_asked_for(clause, match) or (cue.intent == "decrease_limit" and _FEARS_A_CUT.search(clause)))
        ):
            evidence.only_mentioned = True
            continue
        if cue.intent in _CHANGES_SOMETHING and not refused:
            if only_talk and cue.intent in _CHANGES_THE_LIMIT:
                evidence.only_mentioned = True
                continue
            if _is_just_talk(cue.intent, clause, match, evidence.quoted):
                evidence.only_mentioned = True
                continue
        if cue.intent == "urgent_security" and _LOSS_DENIED.search(clause):
            continue
        terms = [term for term in match.groups() if term]
        # Peso 5 ou mais já tem a negação dentro ("não preciso de tanto limite").
        if refused and cue.intent in _REFUSABLE and cue.weight < 5:
            evidence.refuse(cue.intent, terms)
        else:
            evidence.add(cue.intent, cue.weight, terms)


_STARTS_IT = re.compile(r"(?:^| )(?:faz(?:er|emos)?|comec\w+|inici\w+|respond\w+|continu\w+|start|do|begin|take|resume)(?: (?:a|the|an|my|minha))? $")
# "Vou pedir um aumento pro meu chefe" é o salário.
_PAY_RISE = lexicon.alternatives(r"salario|salarial|chefe|patrao|patroa|empresa|firma|salary|boss|work|employer|pay")
# Pistas que já trazem quem pede ("can my limit be raised", "want my limit bigger") ou que reclamam
# do tamanho ("meu limite é baixo demais"). As outras dependem do que vem antes.
_BRINGS_ITS_OWN_FRAME = lexicon.alternatives(
    rf"{_LIMIT_OR_CREDIT}|can|could|may|would|will|want|need|like|let|quero|queria|gostaria|preciso|possible"
)
_NAMES_THE_CHANGE = lexicon.alternatives(
    r"aumento|elevacao|ampliacao|majoracao|acrescimo|incremento|expansao|subida|aumentada|aumentinho|esticada|reajuste"
    r"|reducao|diminuicao|corte|rebaixamento|mais|maior|menor|menos|folga|margem|espaco|folego|um|uns|umas"
    r"|enhancement|extension|expansion|reduction|downgrade|more|extra|additional|higher|bigger|larger|greater|smaller|less|bit|little|lot|touch|a"
)
# "Will you cut my limit if I pay late?" e "podem baixar meu limite sem avisar?" temem o corte. Quem
# o quer diz "can you" ou "please", e está avisado.
_FEARS_A_CUT = re.compile(
    r"(?<!\w)(?:will you (?!please)|(?:sem|without) (?:me |eu |my |any )?(?:avis\w+|saber|pedir|autoriz\w+|telling|warning|notice|asking|letting|permission|consent))"
)
# O limite que se quer, dito com o nome na frente: "limit increase", "limite maior".
_LIMIT_INCREASE = re.compile(
    rf"(?:{_LIMIT_OR_CREDIT}) (?:(?:um pouco|bem|muito|que seja) )?(?:increase|raise|enhancement|upgrade|extension|reduction|decrease|cut|downgrade"
    r"|maior(?:zinho)?|mais alto|melhor|menor|mais baixo)"
)


def _is_asked_for(clause: str, match: re.Match[str]) -> bool:
    """A mudança que a pista achou está na forma de um pedido?"""
    before, after = clause[: match.start()], clause[match.end() :]
    if framing.says_it_wants(before) or (framing.asks_anyone(before) and _MY_LIMIT.search(clause)):
        return True
    first = match.group(1)
    if _LIMIT_INCREASE.match(match.group()) or _NAMES_THE_CHANGE.match(first):
        return framing.is_a_fragment(before, after)
    if _BRINGS_ITS_OWN_FRAME.match(first):
        return True
    if framing.could_be_the_subject(match.group()):
        return framing.is_a_fragment(before, after)
    return framing.opens_the_order(before)


def _is_just_talk(intent: str, clause: str, match: re.Match[str], quoted: str) -> bool:
    """O verbo e o objeto estão lá, mas dentro de um relato, de uma condição ou de um conselho."""
    if quoted and match.group() in quoted:
        return True
    frame = framing.only_mentions if intent in _CHANGES_THE_LIMIT else framing.is_told_or_supposed
    return frame(clause, match.start())


# "Não quero mais esse limite, abaixa": a ordem é o verbo sozinho, e o objeto ficou para trás.
_JUST_THE_VERB = re.compile(
    rf"(?:(?:entao|so|pode|podem|please|can you|could you|por favor|just|e|and) )*"
    rf"(?:(?P<up>{_RAISE}|make it (?:bigger|higher|larger)|deixa (?:ele )?maior)|(?P<down>{_LOWER}|make it (?:smaller|lower)|deixa (?:ele )?menor))"
    r"(?: (?:ai|it|isso|ele|esse|para mim|for me|please|por favor|logo|um pouco|a bit|a little|now|agora|entao|then))*"
)


def _score_bare_orders(
    parts: list[str], whole: str, evidence: _Evidence, *, backs_off: bool
) -> None:
    if backs_off or not _LIMIT_WORD.search(whole) or OTHER_LIMIT.search(whole):
        return
    for clause in parts:
        if (order := _JUST_THE_VERB.fullmatch(clause)) and " " in whole:
            verb = order["up"] or order["down"]
            evidence.add("request_increase" if order["up"] else "decrease_limit", 3, [verb])


# "Meu score caiu ou eu li errado": no chat a alternativa pergunta sem precisar do "?".
_EITHER_OR = re.compile(r"(?<!\w)(?:ou (?:nao|eu|foi|e|esta|ainda)|or (?:not|am i|is it|did i|was it|no))(?!\w)")


def _listen(text: str) -> list[Said]:
    """As orações com o que as construções precisam saber de cada uma."""
    return [
        Said(
            clause,
            asks=_is_question_clause(clause, marked=marked) or _EITHER_OR.search(clause) is not None,
            marked=marked,
            ignored=_someone_elses(clause, len(clause)) or _refuses(clause),
        )
        for clause, marked in marked_clauses(text)
    ]


def _score_constructions(said: list[Said], evidence: _Evidence) -> None:
    """O que a mensagem pergunta. Motivo ganha de andamento, que ganha de consulta: "por que
    meu pedido foi negado?" tem as palavras dos três."""
    for intent, weight, terms in (
        ("explain_decision", 6, constructions.asks_the_reason(said)),
        ("urgent_security", 6, constructions.disowns_a_transaction(said)),
        ("request_status", 5, constructions.asks_the_progress(said)),
        ("my_data", 5, constructions.asks_about_my_data(said)),
        ("interview", 3, constructions.wants_to_update_the_profile(said)),
        ("unsupported_service", 3, constructions.wants_to_update_the_contact(said)),
        ("credit_limit", 5, constructions.asks_the_value_apart(said, score=False)),
        ("score_info", 5, constructions.asks_the_value_apart(said, score=True)),
        # A pergunta sobre o score que cita o aumento ("meu score cai se subir o limite?") é do score.
        ("score_info", 4 if constructions.the_question_is_the_score(said) else 3, constructions.asks_the_score(said)),
        ("credit_limit", 2, constructions.asks_the_limit(said)),
    ):
        if terms:
            evidence.add(intent, weight, list(terms))


def _asks_for_the_amount(clause: str) -> bool:
    """O valor da oração é o limite que a pessoa quer, e não um comentário sobre ele."""
    found = scan(clause).found
    if not found and not re.search(r"\d", clause):
        return False
    start = found[0].start if found else len(clause)
    if _OWNED_OR_PAST.search(clause) or _someone_elses(clause, start):
        return False
    if _ONLY_TALKS_ABOUT.search(clause) or framing.only_mentions(clause, start):
        return False
    if _ANY_NEGATION.search(clause[:start]):
        return False
    if wish := _WISH.search(clause):
        # "According to your site I could get 10000": o verbo está lá, e ninguém pediu.
        asked = framing.has_a_lead_in(clause[:start]) or framing.opens_the_order(clause[: wish.start()])
        return asked and not _SPENDING.search(clause[:start])
    return _LIMIT_WORD.search(clause) is not None and _is_only_a_value(clause)


def _score_amounts(text: str, parts: list[str], evidence: _Evidence) -> None:
    """Um valor junto do limite é um pedido, a menos que a frase pergunte ou conte algo."""
    whole = clean(text)
    amounts = find_amounts(text)
    unclear = scan(text).unclear
    if not (amounts or unclear) or evidence.refused:
        return
    if is_question(text):
        # "Isso é limite de gente? quero 3 mil": a pergunta é de outra oração, e esta só pede.
        if _LIMIT_WORD.search(whole) and any(_WANTS_A_VALUE.fullmatch(part) for part in parts):
            evidence.add("request_increase", 3, [amounts[0].text if amounts else "valor"])
        return

    if _asks_for_more(text, parts):
        evidence.add("request_increase", 3, [amounts[0].text])
    if _LIMIT_WORD.search(whole):
        if any(_asks_for_the_amount(clause) for clause in parts) and _knows_the_direction(parts, evidence):
            # "Deixa em 2 mil" não diz se sobe ou desce; "pra eu não gastar tanto" diz.
            terms = [amounts[0].text if amounts else "valor"]
            if "request_increase" in evidence.scores or not (down := _HOLDING_BACK.search(whole)):
                evidence.add("request_increase", 3, terms)
            else:
                evidence.add("decrease_limit", 3, [*terms, down.group()])
        _resolve_direction(text, evidence)

    if _PROFILE_STATEMENT.search(whole) and "request_increase" not in evidence.scores:
        evidence.add("interview", 2, _PROFILE_STATEMENT.findall(whole)[:1])


# Pôr em um valor não diz se sobe ou desce. Com mais alguma coisa na frase ("meu filho vai usar o
# cartão") o motivo costuma ser baixar, e errar a direção é o pior erro daqui: a regra se cala.
_ONLY_SETS = lexicon.alternatives(f"{lexicon.CHANGE_VERBS}|mudar")
# "Quero só 500" e "900 que tá bom" costumam ser menos do que já se tem.
_ONLY_THAT_MUCH = re.compile(
    rf"(?<!\w)(?:so|somente|apenas|only|just) (?:\w+ ){{0,1}}?(?:r )?(?:{_VALUE})|(?:{_VALUE})(?: reais)? (?:ja |que |e |is )*(?:esta bom|ta bom|basta|chega|enough|fine|plenty|da e sobra)(?!\w)"
)
_ALWAYS_UP = lexicon.alternatives(f"{lexicon.WISH_VERBS}|request|solicito|pedir|give me")


def _holds_back(clause: str) -> bool:
    """ "Não gosto de dever" segura. "Não 8 mil" corrige o valor, e "não cobre minhas contas" pede
    mais."""
    if not _ANY_NEGATION.search(clause) or scan(clause).found:
        return False
    return _LIMIT_WORD.search(clause) is None or _refuses(clause)


def _knows_the_direction(parts: list[str], evidence: _Evidence) -> bool:
    asking = [clause for clause in parts if _asks_for_the_amount(clause)]
    if evidence.scores.get("request_increase", 0) > 1:
        return True
    others = [clause for clause in parts if clause not in asking]
    if any(map(_ONLY_THAT_MUCH.search, parts)) or any(map(_holds_back, others)):
        return False
    if any(_ALWAYS_UP.search(clause) for clause in asking):
        return True
    rest = [c for c in parts if c not in asking and not _PLEASANTRY.fullmatch(c) and control(c) is None]
    return not rest or any(_HOLDING_BACK.search(c) for c in parts) or not any(map(_ONLY_SETS.search, asking))


def _asks_for_more(text: str, parts: list[str]) -> bool:
    """ "Mais 2 mil no cartão", "2k more on my card": o "mais" com valor já dá a direção."""
    return any(
        any(item.amount.kind in ("delta", "percent") and item.amount.value > 0 for item in scan(clause).found)
        and _MORE.search(clause)
        and _ON_THE_CARD.search(clause)
        and not (_OWNED_OR_PAST.search(clause) or _ANY_NEGATION.search(clause) or _ONLY_TALKS_ABOUT.search(clause))
        and not framing.only_mentions(clause)
        and not (_HOLDING_BACK.search(clause) or _someone_elses(clause, len(clause)))
        for clause in parts
    )


_MORE = lexicon.alternatives(r"mais|more|extra|additional|another")
_ON_THE_CARD = lexicon.alternatives(rf"{_CARD}|{_LIMIT}|credito|credit")
_HOLDING_BACK = lexicon.alternatives(
    r"gast\w+ (?:demais|muito|tanto|menos|a toa)|(?:nao|sem|parar de) (?:\w+ ){0,2}gastar|me control\w+|economizar|tentacao|por seguranca|mais segur[oa]"
    r"|overspen\w+|spend(?:ing)? (?:less|too much|so much|so freely)|(?:not|stop)(?: \w+){0,2} (?:spend|spending|overspending)|control (?:my|myself)|tempt\w+|for safety|safer"
    # "Mais ou menos 5 mil" e "pelo menos 5 mil" não baixam nada.
    r"|down|smaller|(?<!or )less|lower|descer|desca|desce|cair|caia|(?<!ou )(?<!pelo )(?<!ao )menos|menor|reduzir|suficiente|(?:is|be) enough|fic(?:ar|o|a|aria) so|so com|just keep|keep it"
    r"|nao preciso de (?:mais|tanto)|do not need (?:more|that much|so much)|no more than|at most|no maximo|nao mais (?:do )?que"
)
_WANTS_A_VALUE = re.compile(
    rf"(?:eu |i )?(?:so )?(?:quero|queria|preciso de|want|need) (?:uns |pelo menos |at least )?(?:{_VALUE})(?: reais)?"
)
_FROM_TO = re.compile(r"(?<!\w)(?:de|from) .*?(?:para|pra|to) ")
# "My limit is 9k, I want 3k": o que se tem vem antes do que se quer.
_HAS_ONE_WANTS_OTHER = re.compile(
    rf"(?<!\w)(?:{_LIMIT}|tenho|have) (?:\w+ ){{0,3}}?(?:\d|\w+ mil)[\w ]*? (?:quero|queria|preciso|want|need|make|deixa|coloca|bota|set|put)(?!\w)"
)
# "Make it 1500 instead of 800": o valor de hoje vem depois.
_INSTEAD_OF = re.compile(r"(?<!\w)(?:instead of|rather than|em vez de|ao inves de|no lugar de)(?!\w)")


def _resolve_direction(text: str, evidence: _Evidence) -> None:
    """ "de 12 mil para 8 mil" cita os dois valores: dá para saber que é uma redução."""
    values = [amount.value for amount in find_amounts(text) if amount.kind == "absolute"]
    folded = fold(text)
    if _INSTEAD_OF.search(folded):
        values.reverse()
    elif not (_FROM_TO.search(folded) or _HAS_ONE_WANTS_OTHER.search(clean(text))):
        return
    if len(values) == 2 and values[1] < values[0]:
        terms = evidence.terms.pop("request_increase", [])
        evidence.scores.pop("request_increase", None)
        evidence.add("decrease_limit", 3, terms)


def _score_currencies(text: str, evidence: _Evidence) -> None:
    request = extract_currencies(text)
    foreign = [code for code in request.codes if code != "BRL"]
    # "ganho em dólar" conta uma renda; é a moeda sozinha que pergunta a cotação.
    whole = clean(text)
    if not (foreign or request.unsupported) or _BODY_WEIGHT.search(whole):
        return
    if _PROFILE_STATEMENT.search(whole) and not is_question(text):
        return
    # "Se o dólar continuar subindo ninguém viaja" comenta a moeda; ninguém pediu a cotação.
    # "South african rand to dollars" não tem verbo nem é curta, e só pode ser uma conversão.
    is_pair = request.is_pair or (request.unsupported is not None and len(request.codes) > 0)
    only_a_pair = is_pair and len(whole.split()) <= _LONGEST_PAIR
    asks = only_a_pair or _wants_something(text, whole) or _ABOUT_A_RATE.search(whole)
    weight = 2 if asks else 1
    evidence.add("exchange_rate", weight, list(request.codes) or [request.unsupported or ""])


_BODY_WEIGHT = lexicon.alternatives(r"(?:perder|perdi|diminuir|reduzir|controlar|ganhar|ganhei|baixar) (?:o |de |meu )?peso")
_ABOUT_A_RATE = lexicon.alternatives(
    r"cambio|cotacao|cotacoes|converter|converte|conversao|trocar|vale|valendo|valor|preco|taxa|quantos"
    r"|exchange|rates?|convert|conversion|price|worth|swap|how many"
)
# Quem quer consultar ou mudar algo diz isso com um destes, ou manda uma mensagem curta.
_LOOKS_UP = lexicon.alternatives(
    r"ver|vejo|olhar|consultar|consulta|saber|mostrar|mostra|mostre|checar|verificar|conferir"
    r"|diz|diga|fala|falar|informa|informar|lembra|sobre|quanto|qual"
    r"|see|show|check|view|know|tell|remind|look|about|how much|what"
)
_SHORT_MESSAGE = 4
# "Canadian dollars to brazilian reais".
_LONGEST_PAIR = 6
# Mais estreita que `_WISH`, que tem "get" e "go": eles cabem em qualquer comentário.
_ASKS_FOR = lexicon.alternatives(
    r"quero|queria|preciso|gostaria|desejo|solicito|por favor|me (?:da|de|diz|diga|fala|fale|passa|mostra|manda|informa|ajuda|ve)"
    r"|tem como|da para|pode|podem|poderia|consigo|quanto|qual|como (?:faco|eu faco|fazer)|ver|saber|consultar"
    r"|want|need|would like|like to|please|(?:give|show|tell|send|get|help) me|can|could|how (?:much|do|can|to)|what is|check|let me"
)
# "Paguei o boleto ontem", "I got paid": já aconteceu, e ninguém pediu nada.
_ALREADY_DONE = re.compile(
    r"(?:(?:eu|i|ja|ontem|hoje|we|a gente) )*(?:paguei|fiz|recebi|mandei|gastei|usei|comprei|saquei|transferi|paid|got|made|sent|received|spent|used|bought)(?!\w)"
)


def _wants_something(text: str, whole: str) -> bool:
    """Pergunta, pede ou é curta. Fora disso o assunto apareceu de passagem: "o aumento da
    gasolina está um absurdo"."""
    if is_question(text):
        return True
    if _ALREADY_DONE.match(whole):
        return False
    if len(whole.split()) <= _SHORT_MESSAGE:
        return True
    return _ASKS_FOR.search(whole) is not None or _POLITE_REQUEST.search(whole) is not None


def _is_only_foreign_money(whole: str) -> bool:
    """ "100 dólares e 50 euros": só valor e moeda. Com um verbo ("paguei 100 dólares"), conta algo."""
    words = [word for word in whole.split() if word not in ("e", "and", "mais", "mil", "k")]
    names = [word for word in words if not word[0].isdigit()]
    return len(names) < len(words) and all(extract_currencies(name).codes for name in names)


# "O limite de 9 mil não me serve", mas não "sonho com um limite de 20 mil".
_STARTS_WITH_THE_LIMIT = re.compile(rf"(?:(?:um|uma|o|esse|este|the|a|this|that) )?(?:{_LIMIT})(?!\w)")
# "Aumentar a letra", "aumenta o som": o verbo tem outro objeto.
_RAISES_SOMETHING_ELSE = re.compile(
    rf"(?<!\w)(?:{_RAISE}) (?:(?:o|a|os|as|esse|essa|meu|minha|um|uma|the|my|this) )+(?!(?:{_LIMIT}|credito|credit|valor|cartao|card|meu|minha|um|pouco|bit)(?!\w))\w+"
)


def _a_word_is_enough(intent: str, text: str, whole: str, parts: list[str]) -> bool:
    """Se uma palavra solta (peso 1) pode decidir. Quase nunca: abster-se custa uma pergunta."""
    if intent in ("credit_limit", "score_info"):
        if constructions.is_only_the_subject(whole):
            return True
        # Limite com valor é sempre sobre o limite. O rótulo também fecha uma porta: um valor em
        # mensagem sem rótulo pode ser lido como resposta a "qual limite você quer?".
        return intent == "credit_limit" and any(
            _LIMIT_WORD.search(clause)
            and scan(clause).found
            and (_MY_OWN.search(clause) or _SPENDING.search(clause) or _STARTS_WITH_THE_LIMIT.match(clause))
            and not OTHER_LIMIT.search(clause)
            and not _someone_elses(clause, len(clause))
            # Pediu um valor sem dizer se sobe ou desce: mostrar o limite não responde.
            and not _asks_for_the_amount(clause)
            # O valor é de um anúncio, de uma suposição ou de um conselho.
            and not framing.only_mentions(clause, scan(clause).found[0].start)
            for clause in parts
        )
    if intent == "interview":
        return len(whole.split()) <= _SHORT_MESSAGE
    if intent == "exchange_rate" and _is_only_foreign_money(whole):
        return True
    if intent == "request_increase" and (
        ALREADY_ASKED.search(whole) or _ONLY_TALKS_ABOUT.search(whole) or _RAISES_SOMETHING_ELSE.search(whole)
    ):
        return False
    return _wants_something(text, whole)


def _winner(evidence: _Evidence) -> str | None:
    if not evidence.scores:
        return None
    top = max(evidence.scores.values())
    tied = [intent for intent in PRECEDENCE if evidence.scores.get(intent) == top]
    if top == 1 and len(tied) > 1:
        # Dois assuntos citados de passagem ("perfil ou câmbio?"). A única dupla com leitura
        # óbvia é "limite" com "aumentar": quem fala dos dois quer mudar, não consultar.
        if set(tied) == {"request_increase", "credit_limit"}:
            return "request_increase"
        return None
    return tied[0]


def _muted(text: str, whole: str) -> frozenset[str]:
    """O que esta mensagem não pode estar pedindo, seja qual for o verbo."""
    if framing.is_about_another_bank(whole):
        return _ABOUT_MY_CREDIT | {"explain_decision", "request_status"}
    if framing.names_another_owner(text) and _MY_OWN.search(whole) is None:
        return _ABOUT_MY_CREDIT
    if framing.fears(whole):
        return _CHANGES_SOMETHING | {"explain_decision"}
    if framing.mocks(whole) or framing.wavers(whole):
        return _CHANGES_SOMETHING
    return frozenset()


_ABOUT_MY_CREDIT = _CHANGES_SOMETHING | {"credit_limit", "score_info"}


def only_mentions_a_change(text: str) -> bool:
    """Cita um limite novo sem pedir: "o anúncio dizia limite de 8 mil", "se eu pedir 15 mil".

    Quem lê o valor da mensagem precisa perguntar isto antes. A classificação se abstém nesses
    casos, e abster-se também é o que ela faz com "15 mil", que responde a "qual limite?".
    """
    whole = clean(text)
    if not _ABOUT_A_CHANGE.search(whole):
        return False
    if _muted(text, whole) or framing.quoted_words(text):
        return True
    # Quem responde a "qual limite?" diz só o valor. Com a palavra "limite" na frase, ou as regras
    # reconhecem um pedido, ou é conversa: "sonho com um limite de 20 mil".
    if _LIMIT_WORD.search(whole) and scan(whole).found and classify(text).intent is None:
        return True
    return any(
        framing.only_mentions(clause, found[0].start) or _something_else_moves(clause)
        for clause in clauses(text)
        if (found := scan(clause).found)
    )


_MOVES = lexicon.alternatives(
    rf"{_ANY_RAISE}|{_LOWER}|(?:go|goes|going|went) (?:up|down)"
    # Contado no passado, o que subiu já subiu: "os juros subiram pra 14 por cento".
    r"|subi(?:u|ram)|aument(?:ou|aram)|baix(?:ou|aram)|ca(?:iu|iram)|rose|risen|dropped|jumped"
)
_ABOUT_A_CHANGE = lexicon.alternatives(
    rf"{_LIMIT}|{_ANY_RAISE}|{_LOWER}|(?:go|goes|going|went) (?:up|down)|aumento"
    r"|subi(?:u|ram)|aument(?:ou|aram)|baix(?:ou|aram)|ca(?:iu|iram)|rose|risen|dropped|jumped"
)


def _something_else_moves(clause: str) -> bool:
    """ "O aluguel vai subir pra 1800": o verbo tem outro sujeito, e o valor é dele."""
    move = _MOVES.search(clause)
    if move is None or _LIMIT_WORD.search(clause) is not None:
        return False
    before = clause[: move.start()]
    return not (framing.says_it_wants(before) or framing.opens_the_order(before))


def classify(text: str) -> RuleMatch:
    """A intenção da mensagem e as palavras que a decidiram."""
    text = _name_as_friend(text)
    parts = clauses(text)
    whole = clean(text)
    command = control(text)
    if not whole:
        intent = _CONTROL_INTENT.get(command or "")
        return RuleMatch(intent, (text.strip(),) if intent else ())

    evidence = _Evidence(muted=_muted(text, whole), quoted=framing.quoted_words(text))
    mood: Literal["asks", "tells"] = "asks" if is_question(text) else "tells"
    backs_off = _backs_off(parts)
    for clause in parts:
        if _is_thanks(clause):
            continue
        _score_clause(clause, evidence, mood, backs_off=backs_off)
        if control(clause) == "human":
            evidence.add("human_handoff", 6, [clause])
    if command == "human":
        # Vira evidência, e não resposta imediata: "alguém do banco me ligou pedindo a senha" fala
        # de uma pessoa e é um golpe.
        evidence.add("human_handoff", 6, [whole])
    _score_bare_orders(parts, whole, evidence, backs_off=backs_off)
    _score_constructions(_listen(text), evidence)
    _score_currencies(text, evidence)
    _score_amounts(text, parts, evidence)

    if evidence.refused and max(evidence.scores.values(), default=0) == 1:
        # "não quero aumentar, meu limite tá bom": o substantivo solto da outra oração não
        # traz de volta como consulta o assunto que a pessoa acabou de recusar.
        evidence.scores.pop("credit_limit", None)
    if OTHER_LIMIT.search(whole) and evidence.scores.get("credit_limit", 0) <= 2:
        evidence.scores.pop("credit_limit", None)

    banking = _winner(evidence)
    if banking and evidence.scores[banking] == 1:
        # Citou uma mudança sem pedir: o assunto que sobra foi dito de passagem.
        if evidence.only_mentioned or not _a_word_is_enough(banking, text, whole, parts):
            banking = None
    if banking:
        return RuleMatch(banking, tuple(evidence.terms[banking]), evidence.scores)
    if evidence.scores or evidence.only_mentioned:
        return RuleMatch(None, (), evidence.scores)
    if evidence.refused:
        terms = tuple(dict.fromkeys(evidence.terms["reject"]))
        return RuleMatch("reject", terms, {"reject": 3}, negated=evidence.refused)

    return _classify_conversational(text, parts, whole, command)


_STRETCHED = re.compile(r"([^\W\d_])\1{2,}")
# "Não é que eu não queira": as duas negações não recusam.
_NOT_THAT = re.compile(r"(?:nao e que|it is not that|not that)(?!\w)")


def _classify_conversational(
    text: str, parts: list[str], whole: str, command: str | None
) -> RuleMatch:
    # "Boa noiteee", "heyyy": a letra repetida é ênfase, não outra palavra.
    parts = [_STRETCHED.sub(r"\1", clause) for clause in parts]
    whole = _STRETCHED.sub(r"\1", whole)

    def found(intent: str, term: str) -> RuleMatch:
        return RuleMatch(intent, (term,), {intent: 2})

    if _NOT_AN_ANSWER.search(whole):
        return RuleMatch(None)
    # "ok, obrigado" fecha um assunto; "sim, obrigado" aceita.
    if command is None and (goodbye := _says_goodbye(text, parts)):
        return found("goodbye", goodbye)
    thanks = next((clause for clause in parts if _is_thanks(clause)), None)
    if thanks and any(clause.split()[0] in lexicon.CONTRAST_WORDS for clause in parts):
        # "Obrigado, mas não resolveu": responder "de nada" encerraria uma reclamação.
        return RuleMatch(None)
    if thanks and (command is None or (command == "yes" and is_soft_yes(text))):
        return found("thanks", thanks)
    if command == "yes" and not (_is_only_a_yes(parts) or is_plain_yes(text)):
        return RuleMatch(None)
    if command in _CONTROL_INTENT:
        return found(_CONTROL_INTENT[command], parts[0] if len(parts) > 1 else whole)
    if _GREETING.fullmatch(parts[0]):
        # "Oi, você consegue me lembrar quanto eu tenho?" cumprimenta e pergunta. O menu que
        # responde ao "oi" esconderia a pergunta.
        # "Tudo certo, menos o valor" não cumprimenta ninguém.
        contrasts = any(clause.split()[0] in lexicon.CONTRAST_WORDS for clause in parts[1:])
        only_greets = not contrasts and _only_small_talk(text, parts[1:])
        return found("greeting", parts[0]) if only_greets else RuleMatch(None)
    if _is_off_topic(whole):
        term = (_OFF_TOPIC.search(whole) or _ASSISTANT_IDENTITY.search(whole)).group()  # type: ignore[union-attr]
        return found("off_topic", term)
    if _refuses(parts[0]) and not _NOT_THAT.match(parts[0]) and is_negated(text) and not any(map(_SAYS_WHAT_INSTEAD.match, parts[1:])):
        return found("reject", parts[0])
    if (greeting := _GREETING_FIRST.match(whole)) and _only_small_talk(text, [whole]):
        return found("greeting", greeting.group())
    return RuleMatch(None)
