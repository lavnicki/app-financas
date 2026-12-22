# finapp

Aplicativo de finanças pessoais. Este README cobre o ambiente local de desenvolvimento.

## Banco local (Postgres)

O Postgres roda em Docker, só na sua máquina, exposto apenas em `127.0.0.1:5433`. Usuário e senha (`finapp`/`finapp`) são fictícios e valem só para uso local.

```
docker compose up -d db          # sobe o banco
docker compose down              # para o banco (os dados ficam no volume)
docker compose exec db psql -U finapp   # abre o shell do psql
```

O app lê a configuração **só de variáveis de ambiente** `FINAPP_*` (ou de arquivos montados em `FINAPP_SECRETS_DIR`); ele **não** carrega um arquivo `.env`. Se `FINAPP_DB_URL` não estiver nem no ambiente nem num arquivo em `FINAPP_SECRETS_DIR`, a configuração não valida. A lista de nomes está em `.env.example`. Para o banco local, defina no terminal antes de rodar o app:

```
# PowerShell
$env:FINAPP_DB_URL = "postgresql://finapp:finapp@localhost:5433/finapp"

# bash
export FINAPP_DB_URL=postgresql://finapp:finapp@localhost:5433/finapp
```

Nunca coloque segredo real em arquivo do repositório.

## Modo local (provider fictício)

- `finapp dev` sobe o app com o provider fictício, só contra um Postgres em `localhost`.
- `finapp sync --provider fake` precisa de `FINAPP_ENV` diferente de `prod` (`dev` ou `test`); sem a variável vale `prod` e o comando é recusado.
- As fixtures vêm de `tests/fixtures/pluggy/` no repositório. Fora dele (por exemplo, numa imagem), defina `FINAPP_FIXTURES_DIR` com o diretório; se ele não existir, os dois comandos saem com 1.

## Checks

```
python scripts/check.py
```

Roda ruff (lint e formato), mypy e pytest com cobertura, na mesma ordem do CI. Funciona no Windows e no Linux, sem `make`.
