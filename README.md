# finapp

App web de finanças pessoais, somente leitura: importa contas, cartões e financiamentos pelo Open Finance (Meu Pluggy), categoriza os gastos e mostra quanto sobra depois da próxima fatura. É construído por agentes de IA com a [`fabrica`](https://github.com/lavnicki/fabrica), a partir das specs em `specs/app-financas/`.

**Estado (24/12/2026):** a E1 (núcleo) está no ar para um usuário, o dono. Falta o aceite com um mês real (A-T26). O detalhe do que está aberto fica no [`HANDOFF.md`](HANDOFF.md).

O repositório é público, mas os dados não: aqui só há dados fictícios. Ids de projeto, e-mails, senhas e chaves ficam no Secret Manager e nos secrets do GitHub.

## O que o app faz

| Tela | O que mostra |
|---|---|
| Início | Quanto sobra depois da próxima fatura, saldo líquido e cada conta com a data da última atualização |
| Gastos | Total do mês pela data da compra, categorias, transações e comparação entre meses; permite corrigir a categoria |
| Parcelas | O que já está comprometido nas próximas faturas, por mês e por compra |
| Conexões | Bancos conectados, última sincronização e falhas |
| Categorias | Criar, renomear, juntar e arquivar |
| Relatório (`/relatorio`) | Fechamento do mês por competência, para conferir com a fatura |

Orçamento, alertas de orçamento, recorrentes e previsão de saldo são da E2; convidados e grupo "casa", da E3. Nada disso existe ainda.

## Como funciona

```mermaid
flowchart LR
    B[Navegador] --> IAP[IAP<br/>login Google] --> WEB[finapp-web<br/>FastAPI + Jinja2 + HTMX]
    SCH[Cloud Scheduler<br/>4x por dia] --> SYNC[finapp-sync]
    PL[Pluggy] --> SYNC
    SYNC --> PG[(Supabase Postgres<br/>RLS forçado)]
    WEB --> PG
    SYNC -. falha de conexão .-> RS[Resend<br/>e-mail]
    BKP[finapp-backup<br/>semanal] --> GCS[(Cloud Storage)]
    PG --> BKP
```

- **Um pacote, uma imagem:** o web e os jobs (`finapp-sync`, `finapp-migrate`, `finapp-backup`) rodam a mesma imagem no Cloud Run.
- **Isolamento no banco:** toda tabela de usuário tem RLS forçado, e um teste por tabela é obrigatório no CI.
- **Regras puras:** `src/finapp/rules/` não tem I/O nem relógio; a data entra como parâmetro.
- **Rodada idempotente:** repetir a sincronização não muda o resultado nem desfaz uma correção do usuário.
- **Deploy:** migração, revisão canário sem tráfego, smoke test e só então 100% do tráfego, com aprovação do dono.

## Rodar localmente

Precisa de Python 3.12 e Docker. Não precisa de nenhuma conta externa: o modo local usa um provider fictício.

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
docker compose up -d db          # Postgres em 127.0.0.1:5433
export FINAPP_DB_URL=postgresql://finapp:finapp@127.0.0.1:5433/finapp
finapp dev
```

No PowerShell, use `$env:FINAPP_DB_URL = "..."`. O usuário e a senha `finapp` são fictícios e valem só para esse banco.

- `finapp dev` aplica as migrações, carrega os dados fictícios e mostra a URL e o cabeçalho `X-Dev-User` que identifica o usuário local. Ele só aceita um Postgres em `localhost`.
- O app lê a configuração **só de variáveis de ambiente** `FINAPP_*` (ou de arquivos em `FINAPP_SECRETS_DIR`) e **não** carrega um `.env`. Os nomes estão em `.env.example`.
- Sem `FINAPP_ENV`, vale `prod`, e `finapp sync --provider fake` é recusado (use `dev` ou `test`). O `finapp dev` define `dev` sozinho.
- As fixtures vêm de `tests/fixtures/pluggy/`. Fora do repositório, aponte `FINAPP_FIXTURES_DIR` para o diretório delas.
- `docker compose down` para o banco (os dados ficam no volume); `docker compose exec db psql -U finapp` abre o `psql`.

## Comandos

| Comando | Uso |
|---|---|
| `finapp dev` | App local com dados fictícios |
| `finapp serve` | Servidor web (o da imagem) |
| `finapp migrate` | Aplica as migrações pendentes |
| `finapp sync [--connection <id>] [--provider fake\|pluggy]` | Uma rodada de sincronização |
| `finapp report --month AAAA-MM --user <e-mail>` | Relatório do mês |
| `finapp user invite <e-mail> [--owner]`, `finapp user list` | Usuários |
| `finapp dump-shape --item <id>` | Grava em `dump-shape/` só a forma (chaves e tipos) dos dados da Pluggy, sem valores e sem banco |
| `finapp backup` | `pg_dump` para o bucket de backups |

## Checks

```
python scripts/check.py
```

Roda ruff (lint e formato), mypy e pytest com cobertura, como o job `quality` do CI. Os testes de `tests/db/` só rodam com `FINAPP_DB_URL` definida; com `FINAPP_REQUIRE_DB=1`, a falta do banco vira erro. No Windows, use `127.0.0.1` na URL: `localhost` tenta IPv6 a cada conexão e deixa a suíte muito mais lenta.

## Documentação

| Arquivo | Conteúdo |
|---|---|
| [`HANDOFF.md`](HANDOFF.md) | Estado atual, pendências e próximo passo |
| [`specs/app-financas/`](specs/app-financas/) | Requisitos (`spec.md`), design e ADRs (`design.md`) e tarefas (`tasks.md`) |
| [`AGENTS.md`](AGENTS.md) | Regras e mapa de código para agentes |
| [`docs/bootstrap.md`](docs/bootstrap.md) | Criar o ambiente de produção do zero |
| [`docs/deploy.md`](docs/deploy.md) | Deploy e rollback |
| [`docs/backup.md`](docs/backup.md) | Backup e restauração |
| [`infra/README.md`](infra/README.md) | Terraform |
| [`.fabrica/levels.md`](.fabrica/levels.md) | Nível de autonomia dos agentes neste produto |
