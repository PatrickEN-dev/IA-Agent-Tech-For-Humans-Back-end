"""As pistas em português, por intenção.

Algumas aceitam as duas línguas, porque o verbo ou o objeto em inglês cabia no mesmo padrão. A ordem
da lista não decide quem ganha, mas é a ordem das palavras que o painel de bastidores mostra.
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

_WHY = rf"por que|porque|pq|qual (?:o )?motivo|motivo|razao|com base em (?:que|qual)|{JUST_WHY}|reason"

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

_BILL = r"contas?|boletos?|faturas?|luz|agua|internet|iptu|ipva|multas?"

CUES_PT = [
    # Consulta
    cue("credit_limit", 1, r"limites?|credito(?! (?:imobiliario|pessoal|consignado|rural|estudantil))|saldo|disponivel"),
    # "Quero um limite": pede sem dizer qual. A tela mostra o atual e oferece o próximo passo.
    cue("credit_limit", 2, r"quero|queria|preciso de", LIMIT + r"(?! maiorzinh)", gap=1),
    # O limite é do cartão novo que a pessoa quer, e não do que ela tem.
    cue("unsupported_service", 5, r"quero|queria|preciso|pedir|solicitar|fazer|trocar", r"(?:outro|novo|segundo|de|mais um) cartao", LIMIT, gap=4),
    cue("unsupported_service", 3, r"quero|queria|preciso|voces|tem|como", r"credito (?:pessoal|imobiliario|consignado|rural|estudantil)", gap=4),
    cue("unsupported_service", 3, r"ativar|desbloquear|cadastrar|emitir", r"cartao|aplicativo|app|chave", gap=3),
    cue("credit_limit", 2, r"quanto tenho|quanto (?:eu )?(?:ainda )?posso gastar|quanto (?:eu )?(?:tenho|posso) de"),
    # Aumento
    cue("request_increase", 3, RAISE, LIMIT_OR_CREDIT, gap=4),
    cue("request_increase", 3, r"aumento", r"d[eo]|no|para|em", LIMIT_OR_CREDIT, gap=1),
    cue("request_increase", 3, r"melhorar|melhora|melhore|melhorem", LIMIT, gap=2, strict=True),
    # "Não tenho mais limite" e "meu limite é maior que o dela" contam; não pedem.
    cue("request_increase", 3, rf"(?<!tenho )(?<!tem )(?<!resta )(?<!sobra )(?<!sobrou )(?<!por )(?:mais|maior) (?:(?:um )?(?:pouco|pouquinho|tico|tiquinho|bocado) de |de )?(?:{LIMIT_OR_CREDIT})"),
    cue("request_increase", 3, r"(?:um|uns|umas) (?:pouco|pouquinho|tico|tiquinho|bocado) (?:a )?mais de", LIMIT_OR_CREDIT, gap=0),
    cue("request_increase", 3, LIMIT_OR_CREDIT, r"(?:um pouco |bem |muito |(?:que )?(?:seja|fosse|fique) (?:um pouco |bem )?)?(?:maior(?:zinho)?|mais alto|melhor)(?! (?:do )?que| d[oa] que)", gap=0),
    cue("request_increase", 3, LIMIT_OR_CREDIT, r"(?:muito )?(?:baixo|pequeno|pouco)|insuficiente", gap=1, strict=True),
    cue("request_increase", 3, LIMIT_OR_CREDIT, r"nao (?:esta )?(?:da|dando|basta|bastando|chega|chegando|cobre|cobrindo|e suficiente|e o suficiente)(?! (?:para|pra) (?:ver|acessar|consultar|achar))", gap=1),
    cue("request_increase", 3, r"elevacao|ampliacao|majoracao|acrescimo|incremento|expansao|subida|aumentada|aumentinho|esticada|reajuste|upgrade", r"d[eo]|no|na|em", LIMIT_OR_CREDIT, gap=1),
    # "Aumenta pra 3500": sem o nome do limite, mas com o valor aonde chegar.
    cue("request_increase", 3, rf"(?:{RAISE})", r"(?:ai |isso |ele |it |logo |para mim )?(?:para|ate|to) (?:uns |r )?(?:" + VALUE + ")", gap=0, strict=True, nameless=True),
    cue("request_increase", 3, r"(?:da|dar|de|deem) (?:um|uma) \w+ (?:n[oe]|nesse|neste|em)", LIMIT, gap=1, strict=True),
    cue("request_increase", 2, r"(?:quero|pedir|solicitar|fazer|preciso de|queria|gostaria de) (?:um |de |outro )?aumento"),
    cue("request_increase", 1, r"aumento|aumentar|aumenta|ampliar|elevar"),
    cue("request_increase", 3, LIMIT, r"(?:muito |bem )?(?:baixo|pequeno|apertado|curto) demais|(?:muito )?apertado", gap=1, strict=True),
    cue("request_increase", 3, r"mais|maior", r"folga|margem|espaco|folego", r"cartao|limite|credito", gap=1, strict=True),
    cue("request_increase", 3, r"folga|margem|espaco|folego", r"maior", r"cartao|limite|credito", gap=1, strict=True),
    cue("request_increase", 3, rf"me (?:{RAISE})", r"para|ate", VALUE, gap=0, strict=True),
    # Redução
    cue("decrease_limit", 3, LOWER, LIMIT_OR_CREDIT, gap=4),
    cue("decrease_limit", 3, r"volta|voltar|volte|retornar", LIMIT, gap=2),
    cue("decrease_limit", 3, r"reducao|diminuicao|corte|rebaixamento", r"d[eo]|no|em", LIMIT_OR_CREDIT, gap=1),
    cue("decrease_limit", 3, LOWER, CARD, r"(?:para|to|ate) (?:r )?(?:" + VALUE + ")", gap=2, strict=True),
    cue("decrease_limit", 3, rf"(?:{LOWER}) (?:ele |isso |it |this |that )?(?:para|to|ate|down to|back to) (?:uns |r )?(?:{VALUE})", strict=True, nameless=True),
    cue("decrease_limit", 3, LIMIT_OR_CREDIT, r"(?:mais|maior|mais alto) (?:do )?que (?:o que )?(?:eu )?(?:preciso|uso|quero|gasto|necessario)", gap=2),
    cue("decrease_limit", 5, r"(?:volta|volte|volta[r]?|deixa|deixe|bota|coloca|poe)", r"(?:como|ao que|o que|no que) (?:era|estava)|(?:ao|para o) (?:valor )?(?:anterior|antigo|original)", gap=2, strict=True),
    cue("decrease_limit", 3, LIMIT_OR_CREDIT, r"menor|mais baixo|alto demais", gap=1),
    cue("decrease_limit", 3, r"menor|menos", LIMIT, gap=0),
    cue("decrease_limit", 3, r"devolve|devolva|devolvam|quero|queria|restaura|restaurar|volta|traz", LIMIT, r"antigo|anterior|original|de antes|que eu tinha", gap=2, strict=True),
    # O dono fica de fora do trecho, para a pista começar no limite e contar como queixa do tamanho.
    cue("decrease_limit", 3, rf"(?:(?<=meu )|(?<=esse )|(?<=este ))(?:{LIMIT})", r"(?:muito |bem )?(?:alto|grande) demais|muito alto", gap=1, strict=True),
    cue("decrease_limit", 3, r"tira|tirar|tire|remove|remover|desconta", rf"(?:{VALUE})(?: reais)?", r"d[oe]", LIMIT, gap=1, strict=True),
    cue("decrease_limit", 3, r"tira|tirar|tire|remove|remover|take|knock", r"um pouco|um tanto|uma parte|a bit|some", r"d[oe]|off|from|out of", LIMIT, gap=1, strict=True),
    cue("decrease_limit", 4, r"cancela|cancelar|cancele|desfaz|desfazer|desfaca|reverter|reverte|tira|tirar|tirem|retira|retirar|remove|remover", r"aumento", gap=2),
    cue("decrease_limit", 5, r"nao (?:preciso|quero|uso|gasto) (?:de |d?esse |d?este |um |mais |ter ){0,3}(?:limite|credito) (?:todo|tao (?:alto|grande)|(?:alto|grande) assim|desse tamanho|alto|exagerado)"),
    cue("decrease_limit", 5, r"nao (?:preciso|quero|uso|gasto) (?:de )?(?:tanto|tudo isso|todo esse)", LIMIT_OR_CREDIT, gap=1),
    # "Bota em 2 mil" não diz se sobe ou desce; o "só" diz.
    cue("decrease_limit", 3, rf"(?:bota|botar|coloca|colocar|poe|deixa|deixar|mantem|fixa) (?:o |meu |o meu )?(?:{LIMIT}) (?:em|para) (?:r )?(?:{VALUE})(?: reais)?", r"so|apenas|somente|no maximo", gap=0, strict=True),
    # Entrevista e perfil
    cue("interview", 4, r"aumentar|aumenta|subir|melhorar|melhora|elevar|recuperar", SCORE, gap=3),
    cue("interview", 3, r"atualizar|atualiza|mudar|alterar|refazer|informar|corrigir|editar",
         r"perfil|cadastro|renda|salario|dados|informacoes", gap=3),
    # O salário mínimo é do país, não do cliente.
    cue("interview", 3, r"renda|salario(?! minimo)", r"aumentou|mudou|subiu|cresceu|diminuiu|caiu|melhorou|dobrou", gap=2),
    cue("interview", 3, r"virei|agora sou|agora estou|consegui|arrumei", r"servidora?|concursad[oa]|registrad[oa]|efetiv\w+|clt|carteira assinada", gap=3),
    cue("interview", 3, r"reavaliar|reavalia|reavaliem|reassess|re evaluate|reevaluate", r"me|minha|meu|perfil|my|profile", gap=1),
    cue("interview", 3, r"passei (?:em |n)(?:um |o )?concurso|quitei (?:as |todas as |minhas |todas as minhas |todas )?dividas"),
    cue("interview", 3, r"(?:mudei|troquei) de (?:emprego|trabalho)|fui promovid[oa]"),
    cue("interview", 3, r"(?:comecei|entrei|estou|consegui) (?:em |n)?(?:um |o )?(?:emprego|trabalho|cargo) novo"),
    # O aumento de salário é notícia sobre a renda, não pedido de limite.
    cue("interview", 3, r"(?:ganhei|recebi|tive|consegui) (?:um |uma )?(?:aumento|promocao|reajuste)", r"salario|salarial|trabalho|emprego|servico|empresa|firma", gap=2),
    cue("interview", 3, r"(?:ganho|ganhando|recebo|recebendo) (?:bem |muito )?mais (?:agora|que antes|do que)", when="tells"),
    # A de emprego e a da televisão também são entrevistas.
    cue("interview", 2, r"(?<!depois da )(?<!antes da )entrevista(?! (?:de (?:emprego|trabalho|estagio)|d[oa]|com|para)(?!\w))|questionario|recadastro"),
    cue("interview", 1, r"perfil|cadastro|renda|dados financeiros|informacoes financeiras"),
    # Câmbio
    cue("exchange_rate", 1, r"cambio|moedas?|cotacao|cotacoes|converter|conversao"),
    # Explicação
    cue("explain_decision", 4, _WHY, r"negad[oa]s?|negaram|negou|recusad[oa]s?|recusaram|recusou|recusa|reprovad[oa]s?|aprovou|aprovad[oa]|aprovaram|reprovou|decisao", gap=5),
    cue("explain_decision", 4, _WHY, LIMIT, gap=4),
    cue("explain_decision", 4, _WHY, r"baixou|abaixou|caiu|diminuiu|mudou|diminuiram|baixaram|abaixaram|cortaram|reduziram", gap=4),
    cue("explain_decision", 4, r"quem (?:mudou|aumentou|alterou|baixou|mexeu|tocou|autorizou)", rf"{LIMIT}|isso", gap=3),
    cue("explain_decision", 4, r"(?:nao|nunca) (?:pedi|solicitei|autorizei)", rf"aumento|{LIMIT}", gap=4),
    # O passado conta o que o banco fez; "aumentaram meu limite para 9 mil" não pede nada.
    cue("explain_decision", 4, r"aumentou|aumentaram|subiu|subiram|(?:deu|deram) (?:mais|menos|outro)|baixou|baixaram|abaixou|abaixaram|diminuiu|diminuiram|reduziu|reduziram|cortou|cortaram|mudaram|alteraram", LIMIT, gap=2),
    cue("explain_decision", 4, LIMIT, r"foi (?:aumentado|reduzido|diminuido|baixado|cortado|alterado|mudado)", gap=1),
    cue("explain_decision", 4, r"explica|explicar|explique|entender|entendi|discordo", r"decisao|recusa|negativa|resultado", gap=3),
    cue("explain_decision", 4, r"o que", r"recusarem|recusaram|negarem|negaram|reprovarem|reprovaram", gap=5),
    # Andamento
    cue("request_status", 5, r"status|andamento|situacao|posicao|resposta|retorno|previsao|novidade|cancela|cancelar|cade", REQUEST_NOUN, gap=3),
    cue("request_status", 5, REQUEST_NOUN, r"foi (?:aprovado|negado|analisado|aceito)|aprovado|saiu|andamento|demora", gap=3),
    cue("request_status", 5, r"quando|em que pe|resposta|retorno", r"aumento|pedido|solicitacao", gap=5),
    cue("request_status", 5, r"(?:aumento|limite|pedido|valor) que (?:eu )?(?:pedi|solicitei)", r"ja|saiu|novidade|resposta|resultado|aprovaram|liberaram", gap=2),
    # "E aquele aumento que eu pedi, já saiu?": a pergunta ficou na outra oração.
    cue("request_status", 3, r"(?:aumento|limite|pedido) que (?:eu )?(?:pedi|solicitei)"),
    cue("request_status", 5, r"ja|novidade|noticia|resposta|retorno", r"(?:aumento|limite|o|valor) que (?:eu )?(?:pedi|solicitei)", gap=2),
    cue("request_status", 5, r"ja (?:analisaram|avaliaram|olharam|viram|decidiram|responderam|aprovaram)", rf"{REQUEST_NOUN}|aumento|que (?:eu )?pedi", gap=3),
    # Score
    cue("score_info", 5, r"atrapalha|derruba|piora|abaixa", SCORE, gap=2),
    cue("score_info", 4, r"de onde", r"vem|sai|saiu|tiram|tiraram", SCORE, gap=4),
    cue("score_info", 4, SCORE, r"(?:bom|ruim|baixo|alto|razoavel)(?! para)", gap=2, when="asks"),
    cue("score_info", 4, r"(?:que|qual|quanto de) score", r"preciso|precisa|necessario", gap=2),
    cue("score_info", 4, r"saber como|entender como", r"melhora|sobe|aumenta|funciona", SCORE, gap=1),
    cue("score_info", 4, r"como", r"(?:chegam|chega|chegaram|calculam|definem|sabem)", SCORE, gap=3),
    cue("score_info", 4, r"como (?:funciona|e|se)|o que (?:e|significa|quer dizer)|para que serve", SCORE, gap=3),
    cue("score_info", 4, SCORE, r"funciona|calculad[oa]|calcula|calculam|composto|significa", gap=3),
    cue("score_info", 5, r"influencia|afeta|impacta|prejudica|pesa|conta|conta para o|compoe", SCORE, gap=3),
    cue("score_info", 4, r"vai|pode|isso|vou", rf"{LOWER}|afetar|prejudicar|cair|piorar|mexer|perder", SCORE, gap=2),
    cue("score_info", 4, _WHY, SCORE, gap=3),
    # Segurança
    cue("urgent_security", 6, r"roubaram|roubad[oa]|furtaram|furtad[oa]|perdi|perderam|clonaram|clonad[oa]|sumiu|levaram|bloquear|bloqueio|bloqueia|bloqueie", CARD, gap=4),
    cue("urgent_security", 6, CARD, r"(?:foi |esta |estava )?(?:roubad[oa]|furtad[oa]|clonad[oa]|perdid[oa])|sumiu", gap=3),
    cue("urgent_security", 6, r"compras?|cobrancas?|transacao|transacoes|pix|transferencia|saque|debito", r"(?:eu )?(?:nao|nunca) (?:fiz|reconheco|autorizei|realizei|pedi)", gap=5),
    cue("urgent_security", 6, r"compras?|cobrancas?|transacao|transacoes|pix|transferencia|saque|debito", r"nao (?:e|foi|era|sao|foram) (?:minhas?|meus?|feit[oa]s? por mim)", gap=3),
    cue("urgent_security", 6, r"trava|travar|trave|congela|congelar|congele|suspende|suspender|desativa|desativar", CARD, gap=2),
    cue("urgent_security", 6, r"(?:usando|gastando com|mexendo n[oa]|comprando com) (?:o |a )?(?:meu cartao|minha conta|meu nome)"),
    # "Carteira" também é a de trabalho, e a esquecida em casa não está na mão de ninguém.
    cue("urgent_security", 6, r"(?:esqueci|perdi|deixei|larguei|roubaram|levaram|furtaram) (?:a |minha |a minha )?(?:carteira|bolsa|mochila)(?! de (?:trabalho|motorista|identidade|habilitacao))(?!.* (?:em casa|no trabalho))"),
    cue("urgent_security", 6, r"passei|informei|dei|contei|mandei|falei|entreguei", r"(?:o |a |meu |minha )(?:senha|codigo|token|cvv)", gap=1),
    cue("urgent_security", 6, r"ligou|ligaram|mandou mensagem|mandaram mensagem", r"(?:dizendo|falando) que (?:era|eram) d[oa] banco", gap=2),
    cue("urgent_security", 6, r"nao (?:reconheco|fiz|autorizei)", r"compras?|cobrancas?|transacao|gasto|pix|debito|transferencia", gap=3),
    cue("urgent_security", 6, r"fizeram|tiraram|sacaram|transferiram|usaram|entraram|mexeram|invadiram|hackearam|clonaram", r"minha conta|meu cartao|meu dinheiro|meu nome|minha senha", gap=4),
    cue("urgent_security", 6, r"conta", r"(?:foi )?(?:invadida|hackeada|clonada|roubada)", gap=2),
    cue("urgent_security", 6, r"(?:cai|caindo|vitima|sofri|levei)", r"golpe|fraude", gap=3),
    cue("urgent_security", 6, r"fui (?:assaltad[oa]|roubad[oa]|furtad[oa]|hackead[oa]|enganad[oa])|denunciar (?:um |uma )?(?:golpe|fraude)"),
    cue("urgent_security", 6, r"nao (?:acho|encontro|sei onde esta)", rf"(?:o )?meu (?:{CARD})", gap=1),
    cue("urgent_security", 6, r"compras?|cobrancas?|gastos?", r"estranh[oa]s?|suspeit[oa]s?|desconhecid[oa]s?", gap=1),
    cue("urgent_security", 6, rf"(?<!can )(?<!could )(?:{_INTRUDER})", _INTRUDES, _MINE, gap=3),
    cue("urgent_security", 6, r"entraram|acessaram|invadiram|hackearam|usaram|clonaram|gastaram|compraram|(?:tao|estao|andam) (?:usando|mexendo|gastando)", _MINE, gap=3),
    cue("urgent_security", 6, r"contestar|contesto|dispute|estornar|estorno|chargeback", r"compras?|cobrancas?|purchases?|charges?|transactions?|transac\w+|payments?", gap=3),
    cue("urgent_security", 6, r"gave|given|shared|sent|told|passei|dei|informei|mandei|contei|passou|deu|informou", _SECRET, gap=5),
    cue("urgent_security", 6, r"clicked|cliquei|clicou", r"links?", gap=5),
    cue("urgent_security", 6, r"money|cash|funds|balance|dinheiro|grana|saldo", r"missing|disappeared|vanished|was taken|(?:gone|moved)(?: \w+){0,2} (?:from|out of)|(?:has |have )?moved$|sumiu|desapareceu|sumindo|evaporou", gap=4),
    cue("urgent_security", 6, r"(?:guy|man|woman|person|someone|somebody|cara|homem|mulher|pessoa|alguem)", r"pretend\w*|claim\w*|fingi\w+|dizendo ser|se passando|se passou", r"bank|banco|voces|you|gerente|manager", gap=5),
    cue("urgent_security", 6, r"estelionato|estelionatario|vitima d[eo]|clonagem"),
    cue("urgent_security", 6, r"fez|fizeram|abriram|abriu|pegaram|pegou", r"(?:n?o|em) meu nome", gap=5),
    cue("urgent_security", 6, r"sumiu|desapareceu|sumiram", r"dinheiro|grana|saldo", gap=4),
    cue("urgent_security", 6, r"stole|stolen|robbed|snatched|roubaram|furtaram|levaram|roubado|furtado", r"phone|cellphone|wallet|purse|bag|celular|telefone|carteira|bolsa", gap=4),
    cue("urgent_security", 6, r"phone|cellphone|wallet|purse|bag|celular", r"(?:was |got |been |foi )(?:stolen|snatched|roubado|furtado|robbed)", gap=2),
    cue("urgent_security", 6, r"(?:acho que|parece|sera que|foi|e|possivel|suspeita de|think|looks like|seems|is this|was|possible|suspect)", r"(?:um |uma |a )?(?:golpe|fraude|scam|fraud|phishing)", gap=2),
    cue("urgent_security", 6, r"golpistas?|estelionatario|falso (?:funcionario|atendente|gerente)"),
    cue("urgent_security", 6, r"pedindo|pediram|pediu", r"(?:a )?minha senha|meu codigo", gap=1),
    # Dados pessoais
    cue("my_data", 5, r"apagar|apaga|excluir|exclui|deletar|deleta|remover|exportar|baixar|copia|acessar|mostrar?|mostre|quais|que", r"(?:os |dos )?(?:meus )?dados(?! financeiros)", gap=2),
    cue("my_data", 5, r"o que", r"(?:sabe|sabem|tem|guarda|guardam) (?:sobre|de) mim", gap=2),
    cue("my_data", 5, r"(?:que|quais) (?:informacoes|dados|coisas)", r"(?:sobre|de) mim", gap=4),
    cue("my_data", 5, r"apagar|apaga|excluir|exclui|deletar|deleta|remover|remove", r"tudo", r"(?:sobre|de) mim", gap=3),
    cue("my_data", 5, r"lgpd|privacidade|dados pessoais"),
    cue("my_data", 5, r"(?:com|usam|usa|protegem|vendem|compartilham)", r"(?:os |as )?(?:meus dados|minhas informacoes)", gap=1),
    cue("my_data", 5, r"esquece|esqueca|esquecer|apaga|apagar", r"(?:de|sobre) mim|meu historico", gap=5),
    # Fora do escopo do assistente, mas assunto de banco
    cue("unsupported_service", 5, LIMIT, r"(?:diario |noturno |para |por |d[aeo] |no |na |nas |nos )+(?:meu |minha |fazer )?(?:pix|transferencias?|saques?|ted|cheque especial|emprestimos?|transferir|sacar|boletos?)", gap=1),
    cue("unsupported_service", 5, r"want|need|get|order|apply|open|request", r"(?<!my )(?:another|new|second|different|other) (?:credit )?card", LIMIT, gap=4),
    cue("unsupported_service", 3, r"activate|unlock|unblock|link", r"cards?|app|account", gap=3),
    cue("unsupported_service", 3, r"what|how much|why|is there", r"(?:the )?(?:interest|late fee|annual fee)", gap=3),
    cue("unsupported_service", 5, r"(?:pix|transfer|transfers|withdrawal|atm|cash|overdraft|debit|loan|wire|payment) limits?"),
    cue("unsupported_service", 5, LIMIT, r"(?:for|on|to) (?:my |the )?(?:how much i can )?(?:pix|transfers?|withdrawals?|withdraw|overdraft|wires?|atm|loans?)", gap=1),
    cue("unsupported_service", 2, r"vencimento|due date|valor", r"faturas?|boletos?|bill|invoice", gap=2),
    cue("unsupported_service", 5, r"encerrar|fechar|cancelar|cancelo|encerro|fecho|encerra|cancela|apagar|apaga|excluir|exclui|deletar|deleta", r"(?:a |minha )?conta(?! \w*salario)|meu cartao|o cartao", gap=1),
    cue("unsupported_service", 5, r"atualizar|mudar|alterar|trocar|corrigir|atualiza|muda", r"endereco|telefone|email|e mail|senha|celular|cep", gap=2),
    cue("unsupported_service", 3, r"esqueci|perdi|trocar|recuperar|desbloquear|redefinir", r"senha", gap=2),
    cue("unsupported_service", 3, r"quero|queria|preciso|pedir|solicitar|fazer|fazem|contratar|voces tem|tem|oferecem|oferece|como", r"cartao de credito|cartao novo|novo cartao|emprestimos?|financiamento|seguro|consorcio|investimentos?|poupanca|portabilidade", gap=3),
    cue("unsupported_service", 2, r"quero|queria|preciso|gostaria|posso|consigo|como|onde|tem|voces|me (?:manda|mandem|envia|passa|da)|cancela|cancelar|qual|quanto", _SERVICE_PT, gap=5),
    cue("unsupported_service", 1, _SERVICE_PT),
    cue("unsupported_service", 3, CARD, r"(?:novo |fisico )?(?:nao|num|nunca|ainda) (?:\w+ )?(?:chegou|chego|chega|veio|foi entregue)", gap=2),
    cue("unsupported_service", 3, r"abrir|abro|abre|abra", r"(?:uma |outra |a )?conta(?! de demonstracao| de teste)", gap=1),
    # Só o infinitivo: "pago 200 de luz" é uma despesa contada na entrevista.
    cue("unsupported_service", 2, r"pagar|como pago", rf"(?:a |o |um |uma |minha |meu |as |minhas )?(?:{_BILL})", gap=0),
    cue("unsupported_service", 2, r"mandar|enviar", r"dinheiro", gap=1),
    cue("unsupported_service", 2, r"horario|endereco|telefone", r"agencias?", gap=2),
    cue("unsupported_service", 2, r"juros", r"emprestimos?|financiamento|cartao", gap=3),
]  # fmt: skip
