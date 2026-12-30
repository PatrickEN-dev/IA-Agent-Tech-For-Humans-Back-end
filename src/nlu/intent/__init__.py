"""A intenção de uma mensagem, em partes. A porta de entrada é `src.nlu.rules`.

Na ordem em que `classify` passa por elas; cada arquivo só importa os que estão acima dele:

    vocabulary       pedaços de padrão usados por mais de um arquivo
    cue              o que é uma pista: intenção, peso e padrão
    cues_pt          as pistas em português
    cues_en          as pistas em inglês
    evidence         o que foi achado na mensagem, e qual intenção ganha
    ownership        de quem é o limite: do cliente ou de outra pessoa
    questions        pergunta, pedido educado ou comentário
    refusals         o que o cliente disse que não quer
    change_requests  a mudança foi pedida, ou só citada
    limit_amounts    um valor junto do limite, e a direção dele
    scoring          aplica as pistas à mensagem
    off_topic        assunto que não é de banco
    small_talk       oi, obrigado, tchau, sim e não

Para uma frase que saiu com a intenção errada: `classify(frase).terms` mostra as palavras que
decidiram. Falta uma pista? `cues_*`. A pista casou e não devia? `scoring.score_clause`.
"""
