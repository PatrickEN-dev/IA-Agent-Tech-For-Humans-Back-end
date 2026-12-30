"""Leitura da linguagem do cliente, em português e inglês, sem modelo e sem rede.

Tudo aqui é determinístico e puro: recebe texto, devolve valores tipados. Quem decide o
que fazer com eles é a conversa; quem decide crédito é a política.

O pacote não reexporta nada de propósito: `src.i18n.detect` usa `src.nlu.text`, e um
`__init__` que importasse as regras fecharia o ciclo. Importe do módulo certo:

    text      normalização para comparar textos        amounts   valores em dinheiro
    dates     datas                                    fields    CPF, vínculo, dependentes...
    profile   vários campos em uma frase               control   cancelar, sim, não, tchau
    signup    cadastro: nome, abrir conta, gerar CPF   rules     intenção da mensagem
    lexicon   as palavras, separadas por idioma        subjects  os assuntos de uma mensagem

As regras de intenção têm mais três peças: `intent`, com os passos de `rules` um por arquivo;
`framing`, que separa quem pede de quem só conta; e `constructions`, que reconhece as perguntas.
"""
