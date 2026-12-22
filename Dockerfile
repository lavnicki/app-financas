FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# `pg_dump` do `finapp backup` (RK3): cliente 17 do repositório oficial PGDG (chave assinada). Precisa
# ser >= ao Postgres do Supabase; o job `container` do CI falha se o major for menor que 17.
# Para subir o major, veja docs/backup.md.
ARG PG_MAJOR=17
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl gnupg \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
        https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    && gpg --show-keys --with-colons /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
        | grep -q '^fpr:::::::::B97B0AFCAA1A47F044F244A07FCC7D46ACCC4CF8:' \
    && . /etc/os-release \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" \
        > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update \
    && apt-get install -y --no-install-recommends "postgresql-client-${PG_MAJOR}" \
    && apt-get purge -y --auto-remove curl gnupg \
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
