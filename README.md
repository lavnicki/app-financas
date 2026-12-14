# finapp

Aplicativo de finanças pessoais. Este README cobre o ambiente local de desenvolvimento.

## Banco local (Postgres)

O Postgres roda em Docker, só na sua máquina, exposto apenas em `127.0.0.1:5433`. Usuário e senha (`finapp`/`finapp`) são fictícios e valem só para uso local.

```
docker compose up -d db          # sobe o banco
docker compose down              # para o banco (os dados ficam no volume)
docker compose exec db psql -U finapp   # abre o shell do psql
```

A URL de conexão de exemplo está em `.env.example` (`FINAPP_DB_URL`). Copie o arquivo para `.env` para usar os valores locais; o `.env` é ignorado pelo git e nunca deve receber segredos reais no repositório.

## Checks

```
python scripts/check.py
```

Roda ruff (lint e formato), mypy e pytest com cobertura, na mesma ordem do CI. Funciona no Windows e no Linux, sem `make`.
