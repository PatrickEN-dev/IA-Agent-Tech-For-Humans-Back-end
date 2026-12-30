"""Tudo que envolve o modelo de linguagem.

O modelo é tratado como um terceiro não confiável que recebe dados de cliente: o que sai
passa por `redaction`, o que volta passa por `guard`, e só `gateway` sabe ligar para ele.
Este pacote não reexporta nada de propósito: importar `src.llm.redaction` (usado também
pelo trace) não pode arrastar o gateway junto.
"""
