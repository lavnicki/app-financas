FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# `pg_dump` do `finapp backup` (RK3). Precisa ser da versão do Postgres do Supabase ou mais nova.
RUN apt-get update \
    && apt-get install -y --no-install-recommends postgresql-client \
    && rm -rf /var/lib/apt/lists/*

# Usuário sem privilégios com uid fixo (10001): o Cloud Run roda o contêiner com ele.
RUN groupadd --system --gid 10001 finapp \
    && useradd --system --uid 10001 --gid finapp --no-create-home finapp

# Só o pacote, sem o extra `dev`: testes, configs locais e dados não entram na imagem.
COPY pyproject.toml ./
COPY src ./src
RUN pip install .

# Só os YAML que o app lê (#113); o pacote fica em site-packages, então o caminho vem do ambiente.
COPY config/default_categories.yaml config/merchant_prefixes.yaml config/provider_category_map.yaml ./config/
ENV FINAPP_CONFIG_DIR=/app/config

USER 10001:10001

ENTRYPOINT ["finapp"]
CMD ["serve"]
