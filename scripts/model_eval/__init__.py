"""Mede um modelo de verdade: custa dinheiro e precisa de chave.

Quem roda é `python scripts/eval_intents.py --llm`. Os testes rodam o mesmo comando contra um
servidor falso que fala o protocolo do provedor (`tests/test_model_eval.py`).

- `meter`: conta chamadas, tokens, dólares e tempo, e para antes do teto;
- `journal`: guarda cada resposta paga, para uma interrupção não custar duas vezes;
- `run`: pergunta as frases e conversa com a API, com o mesmo gateway da produção;
- `report`: o arquivo datado, só com totais.
"""
