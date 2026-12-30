# Dois estágios: o primeiro instala as dependências, o segundo é o que roda. O pip e o cache
# dele ficam para trás.
#
# A base é fixada pelo digest: a tag é um ponteiro que muda, e o digest é o conteúdo que o CI
# testou. O Dependabot abre um PR quando sai uma base nova.
FROM python:3.12.16-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS build

WORKDIR /build
COPY requirements.txt .
# Só wheels: sem compilador na imagem, um pacote que precise de um falha aqui, e não em produção.
RUN python -m venv --without-pip /opt/venv \
    && pip --python /opt/venv/bin/python install --no-cache-dir --only-binary=:all: -r requirements.txt

FROM python:3.12.16-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1

WORKDIR /app
# Uid numérico e fixo, para um orquestrador conseguir conferir que não é o root.
RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app \
    && install --directory --owner app --group app data

COPY --from=build /opt/venv /opt/venv
COPY src ./src
COPY scripts/seed.py ./scripts/seed.py
# Os números que a página pública mostra são os que o CI mediu, e não os de uma nova conta.
COPY evals/*.json ./evals/
# O código é do root e o processo não escreve nele, então os .pyc precisam nascer aqui. Num plano
# que dorme, é tempo a menos em cada primeira visita.
RUN python -m compileall -q src

# A única pasta gravável é a do SQLite.
USER app

EXPOSE 8000

# `live` e não `ready`: reiniciar o container não conserta um banco fora do ar.
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request as r; r.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/health/live', timeout=4)"]

# O Render escolhe a porta e avisa por PORT. `exec` deixa o uvicorn como processo 1, que é quem
# recebe o SIGTERM e fecha o banco antes de sair.
# `--no-proxy-headers`: X-Forwarded-For qualquer um escreve; ver src/services/visitor.py.
# `--ws none`: nenhuma rota é WebSocket, e o pedido de um passava por fora dos nossos limites e
# escrevia o caminho dele no log.
CMD ["sh", "-c", "exec uvicorn src.main:app --host 0.0.0.0 --port ${PORT:-8000} --no-proxy-headers --no-server-header --ws none"]
