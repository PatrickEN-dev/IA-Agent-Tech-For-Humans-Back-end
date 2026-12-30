"""Assunto que não é de banco: tempo, futebol, piada, ou se quem responde é um robô.

Só afirma quando há um tema de fora e nenhum sinal de banco. Na dúvida se cala, e o cliente vê o menu.
"""

import re

from src.nlu import lexicon
from src.nlu.constructions import ALREADY_ASKED
from src.nlu.intent.questions import ALREADY_DONE
from src.nlu.intent.vocabulary import BANKING_CONTEXT, SMALL_TALK_LENGTH

# Temas, não frases: pergunta aberta ("quem descobriu o brasil?") continua sem rótulo,
# porque nenhum vocabulário fechado cobre conhecimento geral sem errar no resto. Ficaram
# de fora palavras que também são de banco: "receita" (renda, Receita Federal), "time"
# (equipe), "capital" (de giro), "tempo" (prazo), "gas" e "power" (contas da casa).
_THEMES = lexicon.alternatives(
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


def off_topic_words(whole: str) -> str | None:
    """As palavras que mostram o tema de fora, ou `None` se há qualquer sinal de banco."""
    if _SELF_DESCRIPTION.search(whole) or BANKING_CONTEXT.search(whole) or _ACCOUNT_NOUN.search(whole):
        return None
    # "Pedi uma pizza agora" conta o dia; não pergunta nada.
    if ALREADY_ASKED.search(whole) or ALREADY_DONE.match(whole):
        return None
    if theme := _THEMES.search(whole):
        return theme.group()
    identity = _ASSISTANT_IDENTITY.search(whole)
    if identity is None:
        return None
    # "Você é um robô? eu queria resolver isso": quem reclama do robô não quer saber dele.
    around = len(whole.split()) - len(identity.group().split())
    return identity.group() if around <= SMALL_TALK_LENGTH else None
