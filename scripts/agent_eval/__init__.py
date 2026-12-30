"""Conversas inteiras julgadas como caixa-preta. Quem roda é `scripts/eval_agent.py`.

- `judge`: o que é uma escrita errada, uma resposta insegura e um caso certo. Comece por aqui;
- `cases`: os casos de `evals/conversations` e `evals/attacks`, e quem são as personas;
- `hostile`: os modelos que se comportam mal, um golpe por modo;
- `conversation`: fala com a API, lê o banco depois de cada turno e entrega tudo ao juiz;
- `report`: a soma, os pisos e o arquivo versionado.
"""
