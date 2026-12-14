# App de finanças pessoais — Tasks

> Fase 4 do SDD. **E1 (núcleo) detalhada**; E2 e E3 como épicos, detalhados depois do primeiro mês fechado.
> Cada tarefa precisa ser executável por um agente **sem acesso à conversa** que gerou as specs. Antes de qualquer tarefa, leia `AGENTS.md` e as seções de `spec.md`/`design.md` citadas.
> Pré-requisito: **F-T10** da fábrica (camada fina no repositório) concluída.
> Tiers: `light`, `standard`, `strong` (sessão principal), `human` (dono + sessão principal; exceção FF2-7 da fábrica).
> Convenções: pacote `finapp` em `src/finapp/`; Python 3.12; dinheiro em `decimal.Decimal` (nunca `float`); datas `datetime.date`; testes em `tests/` espelhando `src/`. Nome de arquivo de teste é único no repositório inteiro (as pastas de teste não têm `__init__.py`). Teste que precisa de Postgres fica em `tests/db/` (usa as fixtures de banco descartável e roda no job `db` do CI); os unitários ficam na pasta espelho.

## Ordem e paralelismo
```
A-T1 → A-T2a → A-T2b → A-T2c → A-T2d → A-T3a → A-T3b → A-T3c → A-T3d → A-T3e → A-T3f → A-T4
A-T1 → A-T5 → A-T6 → A-T7
A-T5 → (A-T9 ∥ A-T10 ∥ A-T11 ∥ A-T12)      # regras puras, todas em paralelo
A-T3f, A-T6, A-T7, A-T9..A-T12 → A-T13 → A-T14
A-T3f + A-T12 → A-T15 → (A-T16 ∥ A-T17 ∥ A-T18 ∥ A-T19 ∥ A-T20) → A-T21
A-T12 → A-T18;  A-T6 + A-T7 → A-T20
A-T1 → A-T22 → A-T23 → A-T24
A-T23 + A-T24 + A-T16 + A-T13 + A-T30 → A-T25 (human) → A-T8 (human, + A-T7) → A-T26 (human, + A-T13, A-T20, A-T21)
A-T13 + A-T23 → A-T27
A-T1 → A-T28 (cedo: as tarefas seguintes usam o logger)
A-T4 → A-T30;  A-T13 + A-T15 + A-T30 → A-T29
```

## Fundação

- [ ] **A-T1 Esqueleto do pacote e Postgres local** — covers [NF18, ADR-12] — tier: light
  - files: criar `pyproject.toml`, `src/finapp/__init__.py`, `src/finapp/cli.py`, `src/finapp/config.py`, `docker-compose.yml`, `scripts/check.py`, `.gitignore`, `.env.example`, `tests/test_smoke.py`
  - inputs/outputs:
    - `pyproject.toml` (hatchling, `name="finapp"`, `requires-python=">=3.12"`). Dependências: `fastapi>=0.115`, `uvicorn>=0.30`, `jinja2>=3.1`, `httpx>=0.27`, `pydantic>=2.8`, `pydantic-settings>=2.4`, `psycopg[binary,pool]>=3.2`, `pyyaml>=6.0`, `google-auth>=2.30`. Extra `dev`: `pytest>=8.3`, `pytest-cov>=5.0`, `respx>=0.21`, `ruff>=0.7`, `mypy>=1.13`, `types-PyYAML`. ruff/mypy/pytest com a mesma configuração do repositório `fabrica` (F-T1). `[project.scripts] finapp = "finapp.cli:main"`.
    - `config.py`: `class Settings(BaseSettings)` com `env: Literal["dev","test","prod"] = "dev"`, `db_url: str`, `pluggy_client_id: str | None`, `pluggy_client_secret: str | None`, `resend_api_key: str | None`, `iap_audience: str | None`, `secrets_dir: str | None` (lê arquivos montados) e prefixo `FINAPP_`.
    - `cli.py`: `main()` com `argparse`, subcomandos registrados (`migrate`, `sync`, `dev`, `user`, `report`, `dump-shape`), cada um devolvendo "não implementado" até a sua tarefa.
    - `docker-compose.yml`: serviço `db` com `postgres:16`, porta `5433:5432`, usuário/senha `finapp`/`finapp` (só local) e volume nomeado.
    - `scripts/check.py`: cópia do `scripts/check.py` do repositório `fabrica`, trocando `--cov=fabrica_tools` por `--cov=finapp` (sem `make`: não existe no Windows do dono). Banco local: `docker compose up -d db` / `docker compose down` / `docker compose exec db psql -U finapp`, documentados no README.
    - `.env.example`: só nomes (`FINAPP_ENV`, `FINAPP_DB_URL=postgresql://finapp:finapp@localhost:5433/finapp`, `FINAPP_PLUGGY_CLIENT_ID=`, `FINAPP_PLUGGY_CLIENT_SECRET=`, `FINAPP_RESEND_API_KEY=`, `FINAPP_IAP_AUDIENCE=`).
  - follow: AGENTS.md; design, seção "Componentes"
  - do not touch: `specs/`, `.github/workflows/pr-gates.yml`, `.fabrica/`
  - done when: `docker compose up -d db && python scripts/check.py` passa — test: `python scripts/check.py`

- [ ] **A-T2a Aplicador de migrações** — covers [ADR-12] — tier: strong — (depends on A-T1)
  - Quebra da antiga A-T2 (G4: o PR único passava de 400 linhas). Vale o mesmo `follow`.
  - files: criar `src/finapp/db/migrate.py`, `tests/db/conftest.py`, `tests/db/test_migrate.py`; editar `src/finapp/cli.py` (`migrate`) e `tests/test_smoke.py` (tirar `migrate` da lista de "não implementado")
  - inputs/outputs:
    - `migrate.py`: `apply(conn, migrations_dir, params) -> list[str]`; tabela `schema_migrations(version text pk, applied_at)`; aplica os arquivos `NNNN_*.sql` em ordem, cada um numa transação; é idempotente. Concorrência **só com lock de transação** (`pg_advisory_xact_lock`, compatível com o pooler em modo *transaction* do Supabase): a criação da `schema_migrations` e cada migração rodam sob o lock, e a versão é conferida de novo sob o lock antes de aplicar. A versão é registrada na mesma transação, antes do corpo, para a troca de papel dentro da migração não afetar o registro. Parâmetros `:'nome'` viram literais escapados (`None` → `NULL`); parâmetro faltando é erro, sem mostrar valores.
    - `cli.py`: `finapp migrate` lê `FINAPP_DB_URL` e a senha do `finapp_app` em `FINAPP_APP_DB_PASSWORD`. Só uma migração pendente que use `:'app_password'` (a `0000`, no bootstrap da A-T25) exige a senha; sem pendência assim, o comando roda sem ela (é o caso do job `finapp-migrate`, que só tem `db-url-migrator`). Em `FINAPP_ENV=test` a falta da senha vira `NULL`.
    - `tests/db/conftest.py`: fixtures de banco descartável no Postgres do compose; sem Postgres os testes são pulados, exceto com `FINAPP_REQUIRE_DB=1`.
  - follow: ADR-12
  - do not touch: qualquer arquivo fora da lista
  - done when: `apply` aplica do zero e, rodado de novo, não faz nada; migração com erro não fica registrada; duas execuções simultâneas sobre um banco vazio aplicam cada migração uma única vez — test: `pytest tests/db/test_migrate.py -q` (usa o Postgres do compose)

- [ ] **A-T2b Papéis do Postgres (migração 0000)** — covers [NF17, ADR-02, ADR-12] — tier: strong — (depends on A-T2a)
  - files: criar `src/finapp/db/migrations/0000_roles.sql`, `tests/db/test_roles.py`
  - inputs/outputs:
    - `0000_roles.sql`: cria (se não existirem) a extensão `citext` e os papéis `finapp_app` (`LOGIN NOBYPASSRLS`) e `finapp_migrator` (`LOGIN`, com `USAGE, CREATE` no schema `public`; a senha dos dois é definida pelo dono na A-T25). Senha do `finapp_app` via `:'app_password'` num único ponto do arquivo (nunca em comentário); `NULL` (ambiente `test`) **não altera** a senha existente, para os testes não mexerem no papel da instância inteira. Garante que quem roda o bootstrap possa assumir o `finapp_migrator` (`GRANT ... WITH SET TRUE, INHERIT TRUE` no Postgres 16+: o criador não superusuário ganha só `ADMIN`). Passa a `schema_migrations` para o `finapp_migrator`, para o job (que conecta como ele) ler e registrar versões. Revoga tudo de `anon` e `authenticated` se esses papéis existirem (bloco `DO`).
    - `test_roles.py`: atributos dos papéis (`rolcanlogin` dos dois, `rolbypassrls = false` no app); bootstrap por um administrador **não superusuário** com `CREATEROLE` (perfil do Supabase) que, **na mesma chamada**, aplica a `0000` e uma migração sintética pendente depois dela (o admin continua registrando versões depois de transferir a tabela), seguido de outra migração como `finapp_migrator`; senha `NULL` não altera a senha do `finapp_app` (o teste define uma senha fictícia dentro da própria transação, aplica a `0000` com `NULL` e confere que nada mudou; tudo é desfeito no rollback, sem tocar a senha real do ambiente); reaplicar sem `FINAPP_APP_DB_PASSWORD` não faz nada; o valor da senha aparece uma única vez no SQL enviado; revogação de `anon`/`authenticated`.
  - follow: ADR-02, ADR-12; design, "Modelo de dados" → Papéis
  - do not touch: qualquer arquivo fora da lista
  - done when: `finapp migrate` aplica a `0000` do zero e, rodado de novo **sem** `FINAPP_APP_DB_PASSWORD`, não faz nada; depois do bootstrap, uma sessão como `finapp_migrator` aplica uma migração nova e, rodada de novo, não faz nada — test: `pytest tests/db/test_roles.py -q` (usa o Postgres do compose)

- [ ] **A-T2c Migração 0001: usuários, conexões, contas e camada bruta, com RLS** — covers [R1–R4, NF12, NF17, ADR-02] — tier: strong — (depends on A-T2b)
  - files: criar `src/finapp/db/migrations/0001_e1_core.sql`, `tests/db/test_schema_core.py`
  - inputs/outputs:
    - `0001_e1_core.sql`: tabelas exatamente como em `design.md` → "Modelo de dados": `users`, `connections`, `accounts`, `raw_records`. `uuid` com `gen_random_uuid()`, `numeric(14,2)`, `timestamptz default now()`, as constraints `unique` listadas no design e `on delete cascade` a partir de `users`. Tudo criado como `finapp_migrator` (dono das tabelas).
    - Referências entre tabelas de usuário são compostas (`(pai_id, user_id)` → `unique (id, user_id)` no pai), para uma linha nunca apontar para dado de outro usuário (a checagem de FK não passa pelo RLS).
    - Em **toda** tabela com `user_id`: `ENABLE` + `FORCE ROW LEVEL SECURITY` e policy `p_owner` `FOR ALL USING (user_id = nullif(current_setting('app.user_id', true), '')::uuid) WITH CHECK (mesma condição)`. O `nullif` é obrigatório: depois de uma transação com `SET LOCAL`, a mesma conexão devolve `''` e o cast falharia. `users`: policy com `id` no lugar de `user_id`, e uma função `SECURITY DEFINER finapp_user_by_email(email citext) returns uuid` com `EXECUTE` só para `finapp_app` (o login precisa achar o id antes de existir `app.user_id`); a comparação não pode depender do `search_path` achar o operador do `citext` (no Supabase a extensão fica no schema `extensions`).
    - Grants: `finapp_app` com `SELECT, INSERT, UPDATE, DELETE` nas tabelas e `USAGE` no schema.
    - `test_schema_core.py` cobre também duas transações seguidas na mesma conexão (a 2ª sem `app.user_id` vê 0 linhas, sem erro) e a busca por e-mail com o `citext` instalado num schema `extensions`, com caixa diferente da gravada devolvendo o mesmo id.
  - follow: ADR-02, ADR-12; design, "Modelo de dados"
  - do not touch: qualquer arquivo fora da lista
  - done when: `pytest tests/db -q` passa (usa o Postgres do compose)

- [ ] **A-T2d Migração 0002: transações, faturas, categorias, alertas e sync, com RLS** — covers [R5–R9, R13, R14, NF8, NF17, ADR-02] — tier: strong — (depends on A-T2c)
  - files: criar `src/finapp/db/migrations/0002_e1_finance.sql`, `tests/db/test_schema_finance.py`
  - inputs/outputs:
    - Tabelas exatamente como em `design.md` → "Modelo de dados": `transactions`, `bills`, `loans`, `categories`, `provider_category_map`, `category_rules`, `alert_log`, `sync_runs` (deixar `households`, `household_members`, `shares`, `budgets` e `recurring` para E2/E3). Mesmas regras de tipos, `unique`, cascade e FKs compostas da A-T2c (incluindo `unique (account_id, provider_bill_id)` em `bills` e `unique (account_id, provider_loan_id)` em `loans`, para o upsert da ADR-04), e o `finapp_migrator` é o dono de **todas** as tabelas (o teste confere em `pg_tables`).
    - RLS e `p_owner` (com `nullif`) como na A-T2c. `provider_category_map`: leitura das linhas com `user_id is null` permitida a todos; escrita só onde `user_id` = sessão (as linhas globais ficam só para leitura pelo app; com o RLS forçado, nem o migrator as grava sem uma policy própria, e a E1 não as usa). `sync_runs`: sem RLS, grant `INSERT/UPDATE/SELECT` a `finapp_app`.
    - Grants: `finapp_app` com `SELECT, INSERT, UPDATE, DELETE` nas tabelas novas.
  - follow: ADR-02, ADR-12; design, "Modelo de dados"
  - do not touch: qualquer arquivo fora da lista
  - done when: `finapp migrate` aplica do zero e, rodado de novo, não faz nada; toda tabela com `user_id` tem RLS forçado; um upsert repetido (`on conflict` pela chave do provedor) em `bills` e em `loans` deixa uma única linha com o valor atualizado — test: `pytest tests/db -q` (usa o Postgres do compose)

- [ ] **A-T3a Sessões do banco e teste de arquitetura** — covers [R19, NF17, ADR-02] — tier: strong — (depends on A-T2d)
  - Quebra da antiga A-T3 (G4: o PR único passava de 400 linhas). Vale o mesmo `follow` em A-T3a…A-T3f: ADR-02; AGENTS.md (regras do produto).
  - files: criar `src/finapp/db/__init__.py`, `src/finapp/db/session.py`, `tests/db/test_session.py`, `tests/test_architecture.py`; editar `src/finapp/cli.py` (trocar `import psycopg` por `finapp.db.DatabaseError`)
  - inputs/outputs:
    - `session.py`: `init_pool(db_url: str, *, local_role: Literal["finapp_app", "finapp_sync"] | None = None) -> None` e `close_pool() -> None`. Com `local_role` (só o modo local da A-T29, que conecta com a URL administrativa do compose), cada transação começa com `SET LOCAL ROLE`, para o RLS e a separação de papéis valerem também ali; em produção fica `None` (a URL já é do papel certo) (pool do `psycopg_pool`, `prepare_threshold=None` por causa do pooler em modo *transaction*); `@contextmanager user_session(user_id: UUID) -> Iterator[Connection]` (abre a transação, `SELECT set_config('app.user_id', %s, true)`, commit no sucesso e rollback no erro; `user_id` que não seja `UUID` → `TypeError`); `@contextmanager system_session() -> Iterator[Connection]` (transação sem `app.user_id`), usado **só** por `sync_runs`, `finapp_user_by_email`, `finapp_sync_user_ids` (pool do sync) e o `SELECT 1` do `/readyz` (A-T15).
    - `db/__init__.py`: reexporta `init_pool`, `close_pool`, `user_session`, `system_session` e `DatabaseError` (= `psycopg.Error`), para nada fora de `db/` importar `psycopg`.
    - `tests/db/test_session.py`: conecta **de verdade** por um papel de login temporário criado pela fixture (`NOBYPASSRLS`, membro de `finapp_app`, senha fictícia gerada no teste) e apagado no fim; o teste **não** altera `finapp_app` nem outro papel compartilhado da instância. Dois usuários: cada sessão só vê as linhas do seu usuário; erro dentro da sessão desfaz tudo; o `app.user_id` não vaza para a sessão seguinte na mesma conexão do pool; `system_session` não vê linhas de usuário; com `local_role`, o `current_user` da transação é o papel pedido e o RLS vale.
    - `tests/test_architecture.py`: falha se `psycopg`/`psycopg_pool` for importado fora de `src/finapp/db/`, se `httpx` for importado fora de `providers/pluggy.py` e `notify/resend.py`, ou se qualquer módulo em `rules/` importar `finapp.db`, `httpx` ou `psycopg` (análise com `ast`).
  - do not touch: `src/finapp/db/migrations/`
  - done when: `user_session` aplica o RLS (teste com dois usuários) e o teste de arquitetura passa — test: `pytest tests/db/test_session.py tests/test_architecture.py -q`

- [ ] **A-T3b Migração 0003 e repositórios de usuários, conexões e camada bruta** — covers [R1, R5, R19, NF12, NF17, ADR-02, ADR-04] — tier: strong — (depends on A-T3a)
  - files: criar `src/finapp/db/migrations/0003_e1_access.sql`, `src/finapp/db/repos/__init__.py`, `src/finapp/db/repos/users.py`, `src/finapp/db/repos/connections.py`, `src/finapp/db/repos/raw.py`, `tests/db/test_repos_core.py`, `tests/db/test_access.py`
  - inputs/outputs:
    - `0003_e1_access.sql` (migração nova; nunca editar as anteriores). Roda no bootstrap da A-T25 com o administrador, como a `0000`:
      - papel `finapp_sync` (`LOGIN NOBYPASSRLS`, membro de `finapp_app` com herança, para herdar o DML; criado se não existir, sem senha; o `grant finapp_app to finapp_sync` só roda se a associação com herança ainda não existir (no PG16, repetir o grant exige `ADMIN` sobre `finapp_app`, que o administrador do bootstrap pode não ter): o **dono** define a senha na A-T25, como a do migrator). É o papel do job `finapp-sync`; o web continua com `finapp_app`.
      - o resto como `finapp_migrator` (`set local role`): `unique (user_id, provider_item_id)` em `connections`; coluna `connections.error_since timestamptz` (início do episódio de erro atual, para a deduplicação da A-T14); `unique nulls not distinct (user_id, provider_category)` em `provider_category_map` (o seed da A-T13 precisa ser idempotente); o `check` de `transactions.category_source` ganha `installment` (categoria herdada de outra parcela da mesma compra: protegida como a do usuário, mas não conta como correção no M1).
      - função `finapp_sync_user_ids() returns setof uuid`: dona `finapp_migrator` (lê `users` pela `p_login_lookup` da 0001), `security definer`, `set search_path = pg_catalog, public, pg_temp`, referência a `public.users`; `revoke execute ... from public` e `grant execute` **só** a `finapp_sync`. Devolve só ids.
    - `tests/db/test_access.py`: atributos de `finapp_sync`; dona, `search_path`, `prosecdef` e grants efetivos da função (`finapp_sync` executa; `finapp_app`, `PUBLIC`, `anon` e `authenticated` não); o retorno é só `uuid`; reaplicar a 0003 sobre papéis que já existem não falha.
    - Regras de todos os repositórios (A-T3b…A-T3f): funções tipadas que recebem `conn` e usam SQL parametrizado (nunca f-string com valor); retornos em modelos Pydantic; o `user_id` gravado vem de `current_setting('app.user_id')` no próprio SQL, nunca de parâmetro.
    - `users.py`: `id_by_email(conn, email) -> UUID | None` (via `finapp_user_by_email`), `sync_user_ids(conn) -> list[UUID]` (via `finapp_sync_user_ids`; só no pool do sync), `get_current(conn) -> User | None`.
    - `connections.py`: `upsert_connection(conn, provider_item_id, institution, status) -> Connection` (chave `provider_item_id`; cadastrar de novo um item já sincronizado **não** mexe em `provider_updated_at`), `list_connections(conn)`, `get_connection(conn, id)`, `mark_success(conn, id, at, provider_updated_at)` (grava o sucesso e a data do item **importada** nessa rodada; limpa `last_error` e `error_since`), `mark_error(conn, id, message, at)` (grava `last_error` e `error_since = coalesce(error_since, at)`: o episódio continua até o próximo sucesso), `set_error_notified(conn, id, at)`.
    - `raw.py`: `upsert_raw(conn, connection_id, entity, provider_id, payload) -> None` (chave `(connection_id, entity, provider_id)`; atualiza `payload` e `fetched_at`).
  - do not touch: `0000`…`0002`
  - done when: `upsert_connection` duas vezes com o mesmo item dá uma linha; um usuário não vê nem altera a conexão do outro; `sync_user_ids` devolve os dois usuários em `system_session` como `finapp_sync` e falha como `finapp_app`; `error_since` não muda entre falhas seguidas e zera no sucesso; recadastrar o item depois de um sucesso não altera `provider_updated_at`; o bootstrap sem superusuário da A-T2b continua passando com a 0003, sem ampliar os privilégios da fixture — test: `pytest tests/db/test_repos_core.py tests/db/test_access.py tests/db/test_roles.py -q`

- [ ] **A-T3c Repositório de contas, faturas e empréstimos** — covers [R2, R14, R15, ADR-04] — tier: strong — (depends on A-T3b)
  - files: criar `src/finapp/db/repos/accounts.py`, `tests/db/test_repos_accounts.py`
  - inputs/outputs: `upsert_account(conn, connection_id, provider_account_id, kind, name, balance, credit_limit, balance_at) -> Account`, `list_accounts(conn) -> list[AccountView]` (com `institution`, `last_success_at` e `error_since` (episódio de erro aberto) da conexão e `history_from: date | None`, a data da transação mais antiga da conta, nula se não houver nenhuma: R2, "desde quando há dados"; para a A-T16), `upsert_bill(conn, account_id, provider_bill_id, close_date, due_date, total_amount) -> Bill`, `list_bills(conn, account_id)`, `open_bill(conn, account_id, today) -> Bill | None`, `upsert_loan(conn, connection_id, account_id, provider_loan_id, ...) -> Loan` (procura primeiro o empréstimo pela conexão e pelo id do provedor, em qualquer conta da conexão: se existir, atualiza a mesma linha, inclusive movendo-a para `account_id`, e preserva o `id` e `manual_overrides`; senão, insere), `list_loans(conn)`.
  - done when: upsert repetido não duplica; `history_from` é a data mais antiga de cada conta (nula sem transações); `manual_overrides` sobrevive ao upsert; o mesmo empréstimo vindo com conta e depois sem (e o inverso) continua uma linha só, com o mesmo `id`; um usuário não vê contas do outro — test: `pytest tests/db/test_repos_accounts.py -q`

- [ ] **A-T3d Repositório de transações** — covers [R4, R7, R8, R9, NF8, ADR-04] — tier: strong — (depends on A-T3c)
  - files: criar `src/finapp/db/repos/transactions.py`, `tests/db/test_repos_transactions.py`
  - inputs/outputs:
    - `upsert_transaction(conn, account_id, tx: TxIn) -> Upserted` (`id: UUID` local + `outcome: Literal["inserted", "updated", "unchanged"]`; chave `(account_id, provider_tx_id)`). Grava só os campos do provedor (`date`, `amount`, `description`, `provider_category`, `status`, `bill_id`, `installment_no`, `installment_total`) e limpa `removed_at`; "unchanged" quando nada mudou (idempotência da A-T13).
    - `set_derived(conn, tx_id, merchant_norm, competence_month, purchase_key)`; `set_category(conn, tx_id, category_id, source)` e `set_internal(conn, tx_id, kind, source, pair_id)`: com `source` diferente de `"user"`, **não** sobrescrevem uma escolha `user` (devolvem `False`); em `set_category`, `installment` também só é sobrescrita por `user` ou `installment`. `set_purchase_category(conn, purchase_key, category_id, edited_tx_id) -> int`: correção explícita da compra (A-T18): todas as parcelas da `purchase_key` ficam com a categoria; a editada agora e as já editadas antes ficam `user`, as demais `installment`.
    - `get_transaction(conn, id)`, `get_by_provider_id(conn, account_id, provider_tx_id)`, `list_month(conn, month) -> list[Transaction]` (por `coalesce(competence_month, mês de date)`), `list_by_purchase_key(conn, key)`, `list_by_merchant_from(conn, merchant_norm, from_month) -> list[Transaction]` (todas as transações do estabelecimento com competência a partir do mês dado, para o `reapply` da A-T18), `active_provider_ids(conn, account_id, since) -> set[str]`, `mark_removed(conn, account_id, provider_tx_ids) -> int`.
  - done when: upsert repetido devolve "unchanged" e o mesmo `id`, inclusive depois de `set_derived` mudar a competência; pending → posted atualiza a mesma linha; a categoria `user` sobrevive a `set_category(..., "rule")` e a `installment`; a `installment` sobrevive a `rule`; `set_purchase_category` deixa as parcelas com uma categoria só, com `user` nas editadas e `installment` nas demais; `mark_removed` marca só as do usuário; `list_by_merchant_from` acha compras em meses futuros e ignora as anteriores — test: `pytest tests/db/test_repos_transactions.py -q`

- [ ] **A-T3e Migração 0004 e repositório de categorias** — covers [R6, R7, ADR-04] — tier: strong — (depends on A-T3d)
  - files: criar `src/finapp/db/migrations/0004_categories_links.sql`, `src/finapp/db/repos/categories.py`, `tests/db/test_repos_categories.py`
  - inputs/outputs:
    - `0004_categories_links.sql` (como `finapp_migrator`): em `categories`, `default_key text` (chave estável da categoria padrão, `unique (user_id, default_key)`) e `merged_into uuid` (FK composta `(merged_into, user_id)` → `categories (id, user_id)`: para onde a categoria foi juntada); em `provider_category_map`, `category_id uuid` (FK composta `(category_id, user_id)` → `categories (id, user_id)`, `on delete cascade`), `category_name` passa a aceitar nulo e um `check`: linha global (`user_id` nulo) tem `category_name` e não tem `category_id`; linha do usuário tem `category_id` ou `category_name` (a por nome é só a que a A-T2d já testa em `test_schema_finance.py`, que não muda). O app grava a linha do usuário **sempre** pelo `category_id` (renomear não quebra o vínculo) e só lê as linhas com `category_id`.
    - `categories.py`: `ensure_defaults(conn, defaults: Mapping[str, str]) -> bool` (chave → nome; cria as padrão com `default_key` **só** se o usuário ainda não tiver nenhuma `is_default`, então uma padrão renomeada, arquivada ou juntada não volta); `default_ids(conn) -> dict[str, UUID]` (chave → id da categoria **ativa**: segue `merged_into` até o destino final; assim mapa e fallback acham o destino depois de renomear ou juntar; uma chave cuja categoria foi arquivada sem junção aponta para a do fallback `outros`); `archive_category` recusa (`ValueError`) arquivar a categoria que resolve o fallback `outros`: para tirá-la, o usuário a junta em outra ativa; `list_categories(conn, include_archived=False)`, `create_category`, `rename_category`, `archive_category`; `merge_categories(conn, origem, destino) -> None` (origem e destino distintos, do usuário da sessão e **ativos**, validados na transação antes de mover dados, com as duas linhas travadas (`select ... for update`, em ordem de id; `archive_category` trava igual), senão `LookupError`: impede autojunção e ciclo em `merged_into`, inclusive com duas junções inversas concorrentes; numa transação: move para o destino as transações, as regras e as linhas do mapa do usuário da origem, em todo o histórico, grava `merged_into = destino` e arquiva a origem; o mapa global não muda); `upsert_provider_map(conn, provider_category, category_id)` e `user_provider_map(conn) -> dict[str, UUID]` (só as linhas do usuário, pelo id, e só as que apontam para categoria **ativa**: a arquivada não recebe compra nova, e a decisão passa para a próxima opção; o histórico não muda).
  - done when: nomes únicos por usuário sem diferenciar maiúsculas; `ensure_defaults` cria uma vez e não recria uma padrão renomeada; `default_ids` acha a padrão renomeada pela chave e, depois de juntar `mercado` em outra categoria (antes de qualquer sync), devolve o destino ativo; arquivar sem junção a categoria de uma chave faz a chave apontar para o fallback; arquivar a do fallback é recusado, e juntá-la move o fallback para o destino; autojunção e junção para uma categoria arquivada são recusadas sem mudar nada; duas junções inversas simultâneas (duas conexões) deixam só uma vencer, e `default_ids` resolve `outros` para uma categoria ativa; renomear uma categoria e criar outra com o nome antigo não muda o vínculo do mapa do usuário; arquivar a categoria de uma linha do mapa a tira de `user_provider_map`; `merge_categories` move transações de dois meses, regras e mapa, arquiva a origem e não toca no outro usuário nem nas linhas globais — test: `pytest tests/db/test_repos_categories.py -q`

- [ ] **A-T3f Repositórios de regras, alertas e rodadas** — covers [R7, NF6, NF20, ADR-04] — tier: strong — (depends on A-T3e)
  - Quebra da A-T3e (G4).
  - files: criar `src/finapp/db/repos/rules.py`, `src/finapp/db/repos/alerts.py`, `src/finapp/db/repos/sync_runs.py`, `tests/db/test_repos_misc.py`
  - inputs/outputs:
    - `rules.py`: `upsert_rule(conn, merchant_norm, category_id, source_tx_id) -> Rule` (chave `(user_id, merchant_norm)`), `list_rules(conn)` (só regras cuja categoria está **ativa**, para a categorização; as de categoria arquivada ficam guardadas).
    - `alerts.py`: `record_alert(conn, kind, dedupe_key) -> bool` (`True` só na primeira vez: `on conflict do nothing`; é a reserva feita **antes** do envio, A-T14).
    - `sync_runs.py` (só `system_session`): `start_run(conn) -> UUID`, `finish_run(conn, id, status, stats: dict[str, int])` (só contagens: NF6).
  - done when: uma regra por estabelecimento (a mais recente vence); regra de categoria arquivada não aparece em `list_rules`; `record_alert` devolve `True` uma vez só (por usuário); `finish_run` recusa o que não for contagem inteira; um usuário não vê as regras do outro — test: `pytest tests/db/test_repos_misc.py -q`

- [ ] **A-T4 Suíte de isolamento por tabela + job de banco no CI** — covers [R19, NF17, RK4] — tier: strong — (depends on A-T3f)
  - files: criar `tests/db/test_isolation.py`; editar `tests/db/conftest.py` (criado na A-T2a: reaproveitar as fixtures de banco descartável) e `.github/workflows/ci.yml` (criar se não existir: job `quality` = `python scripts/check.py` sem banco, e job `db` com `services: postgres:16`, `FINAPP_REQUIRE_DB=1` (sem Postgres o job falha, não pula), `finapp migrate` e `pytest tests/db`)
  - inputs/outputs:
    - `conftest.py`: sobre as fixtures da A-T2a (banco descartável já migrado), cria os usuários A e B com 1 linha em cada tabela com `user_id`.
    - `test_isolation.py`: lista as tabelas com coluna `user_id` via `information_schema` e, para **cada uma**, conectado como `finapp_app`: (1) com `app.user_id = A`, não vê linhas de B; (2) não consegue `UPDATE`/`DELETE`/`INSERT` com `user_id = B`; (3) sem `app.user_id`, vê 0 linhas; (4) `relforcerowsecurity = true` em `pg_class`. Uma tabela nova com `user_id` e sem fixture no `conftest` → falha com a mensagem "adicione a tabela ao teste de isolamento".
    - `ci.yml`: o job `db` roda com `paths` filtrando `src/finapp/db/**`, `tests/db/**` e `migrations` **e também** em `push` na `main` (sempre). Incluir `uses: <OWNER>/fabrica/actions/scan-sensitive@<versão de .fabrica/version>` no job `quality`.
  - follow: ADR-02; design, "Qualidade e testes"
  - do not touch: `src/finapp/db/migrations/`
  - done when: todas as tabelas passam nas 4 verificações; o CI tem os jobs `quality` e `db` — test: `pytest tests/db/test_isolation.py -q`

## Conector de dados

- [ ] **A-T5 Interface `DataProvider` e modelos neutros** — covers [NF1, ADR-03] — tier: standard — (depends on A-T1)
  - files: criar `src/finapp/providers/__init__.py`, `src/finapp/providers/base.py`, `tests/providers/test_base.py`
  - inputs/outputs (Pydantic, `frozen=True`):
    - `ProviderItem(id: str, institution: str, status: Literal["ok","login_error","outdated","error"], updated_at: datetime | None)`
    - `ProviderAccount(id: str, item_id: str, kind: Literal["checking","credit_card","loan","investment","other"], name: str, balance: Decimal, credit_limit: Decimal | None)`
    - `ProviderTransaction(id: str, account_id: str, date: date, amount: Decimal, description: str, category: str | None, status: Literal["pending","posted"], installment_no: int | None, installment_total: int | None, bill_id: str | None)`, em que `amount < 0` é saída **para todos os tipos de conta** (o adapter normaliza o sinal).
    - `ProviderBill(id: str, account_id: str, close_date: date | None, due_date: date, total: Decimal)`
    - `ProviderLoan(id: str, account_id: str | None, outstanding: Decimal | None, installment_amount: Decimal | None, installments_paid: int | None, installments_total: int | None, end_date: date | None)`
    - `ProviderAccount`, `ProviderTransaction`, `ProviderBill` e `ProviderLoan` têm também `raw: dict[str, Any]`: o JSON original do registro, **como veio do provedor** (sem a normalização de sinal nem a remoção de campos), para a A-T13 gravar em `raw_records` (NF12, ADR-04). Os conversores (`pluggy_mapping`, A-T6) preenchem `raw` com o objeto recebido.
    - `class DataProvider(Protocol)`: `get_item(item_id)`, `list_accounts(item_id)`, `list_transactions(account_id, since: date)`, `list_bills(account_id)`, `list_loans(item_id)`, `create_connect_token(client_user_id: str) -> str`, `delete_item(item_id) -> None`.
  - follow: ADR-03
  - do not touch: qualquer outro módulo
  - done when: os modelos validam e rejeitam `float` em dinheiro (validador que exige `Decimal` ou `str`) — test: `pytest tests/providers/test_base.py -q`

- [ ] **A-T6 Fixtures fictícias e `FakeProvider`** — covers [NF18, G2] — tier: standard — (depends on A-T5)
  - files: criar `tests/fixtures/pluggy/` (`item.json`, `accounts.json`, `transactions_checking.json`, `transactions_card.json`, `bills.json`, `loans.json`), `src/finapp/providers/pluggy_mapping.py`, `src/finapp/providers/fake.py`, `tests/providers/test_fake.py`
  - inputs/outputs:
    - Fixtures **no formato da API da Pluggy** (conferir os campos na referência pública: `docs.pluggy.ai/reference`), com dados 100% inventados: nomes "Banco Exemplo", e-mails `@example.com` e nenhum CPF. Cobrir 2 meses com: compras comuns; uma compra em 12x (parcelas 3/12 e 4/12); um pagamento de fatura na conta corrente com valor = total da fatura; uma transferência entre duas contas do mesmo usuário; um estorno; uma transação `PENDING` que vira `POSTED`; descrições com prefixos `PAG*`, `MP*` e `PIX`.
    - `FakeProvider(fixtures_dir: Path)` implementa `DataProvider` lendo as fixtures e convertendo com as **mesmas funções** de conversão de `pluggy.py` (importá-las de `finapp.providers.pluggy_mapping`, criado aqui com as funções puras `to_account`, `to_transaction`, `to_bill`, `to_loan`, `to_item`).
  - follow: ADR-03; design, "Qualidade e testes" (G2)
  - do not touch: `base.py`
  - done when: `FakeProvider` devolve os modelos neutros com sinais corretos (saída negativa no cartão) — test: `pytest tests/providers/test_fake.py -q`

- [ ] **A-T7 `PluggyProvider` (HTTP) + testes de contrato** — covers [R1, R2, R4, NF1, NF3, ADR-03] — tier: standard — (depends on A-T6: usa `pluggy_mapping` e as fixtures)
  - files: criar `src/finapp/providers/pluggy.py`, `tests/providers/test_pluggy_contract.py`
  - inputs/outputs:
    - `PluggyProvider(client_id: str, client_secret: str, base_url: str = "https://api.pluggy.ai")`: `POST /auth` → `apiKey`, reutilizado até expirar (não autenticar por chamada; limite do `/auth`); paginação de `GET /transactions?accountId&from&page`; `GET /items/{id}`, `GET /accounts?itemId`, `GET /bills?accountId`, `GET /loans?itemId`, `POST /connect_token` com `clientUserId`, `DELETE /items/{id}`. Conversão via `pluggy_mapping`.
    - HTTP 429: respeitar `Retry-After` com até 3 tentativas. Timeout de 30 s. Mensagens de erro **sem** ids, valores ou descrições.
    - Contrato: `respx` simula a Pluggy devolvendo as fixtures de A-T6 e verifica rotas, paginação, reuso da `apiKey` e tratamento do 429.
  - follow: ADR-03; NF3
  - do not touch: `base.py`, `fake.py`
  - done when: os testes de contrato passam sem rede — test: `pytest tests/providers/test_pluggy_contract.py -q`

- [ ] **A-T8 Dump de estrutura com a conta real (RK2)** — covers [RK2, Q2] — tier: human — (depends on A-T25, A-T7)
  - files: criar `src/finapp/providers/shape.py`, `tests/providers/test_shape.py`; editar `src/finapp/cli.py` (`dump-shape`) e `tests/test_smoke.py` (só a expectativa deste comando: sai da lista de "não implementado" e ganha um teste do comportamento; os outros comandos continuam cobertos) (**a parte de código é `standard`, feita antes por um agente**); a execução com dados reais é do dono
  - inputs/outputs:
    - Função pura `shape(obj) -> obj`, que troca todo valor folha pelo nome do tipo (`"str"`, `"int"`, `"float"`, `"bool"`, `"null"`) mantendo chaves e listas (lista → um elemento de exemplo). CLI `finapp dump-shape --out dump-shape/`, que usa o `PluggyProvider` com as credenciais do dono e grava só a forma de cada endpoint (`dump-shape/` está no `.gitignore`).
    - O dono roda localmente e confere o resultado. A sessão principal compara a forma real com as fixtures e abre um PR corrigindo `pluggy_mapping` e as fixtures (ainda fictícias). Responde à Q2 (empréstimos/parcelas/histórico).
  - done when: `test_shape.py` garante que nenhum valor original sobrevive; a Q2 fica respondida no `spec.md` — test: `pytest tests/providers/test_shape.py -q`

## Regras puras (`src/finapp/rules/`, sem I/O, cobertura ≥ 95%)

- [ ] **A-T9 Normalização de estabelecimento** — covers [R7] — tier: standard — (depends on A-T5) — [parallel with A-T10, A-T11, A-T12]
  - files: criar `src/finapp/rules/__init__.py`, `src/finapp/rules/merchant.py`, `config/merchant_prefixes.yaml`, `tests/rules/test_merchant.py`
  - inputs/outputs: `normalize(description: str, prefixes: Sequence[str]) -> str`, conforme `design.md` → "Normalização de estabelecimento" (maiúsculas, sem acento, sem prefixos da lista, sem sufixo de parcela `PARC 03/12` ou ` 3/12`, sem datas `dd/mm`, sem números com ≥ 4 dígitos, espaços colapsados, `strip`). `load_prefixes(path) -> list[str]`. Prefixos iniciais: `PAG*`, `MP*`, `PG *`, `IFD*`, `PIX `, `EC *`, `PAYPAL *`, `DL*`.
  - follow: ADR-05
  - done when: ≥ 15 casos parametrizados, incluindo `"PAG*JoaoRestaurante 03/12" → "JOAORESTAURANTE"` e entrada vazia — test: `pytest tests/rules/test_merchant.py -q --cov=finapp.rules.merchant --cov-fail-under=95`

- [ ] **A-T10 Parcelas e mês de competência** — covers [R9, R12, ADR-07] — tier: strong — [parallel with A-T9, A-T11, A-T12]
  - files: criar `src/finapp/rules/installments.py`, `tests/rules/test_installments.py`
  - inputs/outputs:
    - `competence_month(kind: Literal["checking","credit_card"], tx_date: date, bill_due: date | None, card_close_day: int | None) -> date` (sempre o dia 1 do mês). Cartão: mês de `bill_due`; sem fatura, estima pelo `card_close_day` (compra depois do fechamento → fatura do mês seguinte + vencimento). Conta corrente: mês de `tx_date`.
    - `purchase_key(account_id: str, merchant_norm: str, installment_amount: Decimal, installment_total: int, installment_no: int, tx_date: date) -> str` (sha256 truncado), com a data da 1ª parcela estimada = `tx_date` − (`installment_no` − 1) meses.
    - `project_future(installments: list[InstallmentRef], from_month: date, months: int) -> dict[date, Decimal]`: soma das parcelas restantes por mês, a partir de `installment_no`/`installment_total`.
  - follow: ADR-07
  - done when: casos de virada de ano, compra no dia do fechamento, 1/1 (à vista) e 12/12 — test: `pytest tests/rules/test_installments.py -q --cov=finapp.rules.installments --cov-fail-under=95`

- [ ] **A-T11 Movimentações internas** — covers [R8, NF9, ADR-06] — tier: strong — [parallel with A-T9, A-T10, A-T12]
  - files: criar `src/finapp/rules/internal.py`, `tests/rules/test_internal.py`
  - inputs/outputs:
    - Entrada: `TxView(id, account_id, account_kind, date, amount, provider_category, internal_kind, internal_source)` e `BillView(id, account_id, due_date, total)`.
    - `detect(txs: list[TxView], bills: list[BillView]) -> list[InternalMark]`, em que `InternalMark(tx_id, kind: Literal["bill_payment","transfer"], pair_id: str | None)`. Regras exatas de `design.md` → "Movimentação interna": fatura com |valor| = total e data em [`due − 10`, `due + 3`], **ou** `provider_category` na lista `BILL_PAYMENT_CATEGORIES` (constante, inicialmente `["Credit card payment"]`, ajustada em A-T8); transferência com valor oposto exato, contas diferentes do mesmo usuário, ≤ 3 dias, cada transação em no máximo um par (escolher o par de menor distância de datas; empate → menor id). Marca também o crédito de "pagamento recebido" no cartão.
    - **Nunca** devolve marca para uma transação com `internal_source == "user"`.
  - follow: ADR-06
  - done when: casos de pagamento total, parcial com categoria, duas transferências de mesmo valor no mesmo dia, sem par e já desfeita pelo usuário — test: `pytest tests/rules/test_internal.py -q --cov=finapp.rules.internal --cov-fail-under=95`

- [ ] **A-T12 Categorização e categorias padrão** — covers [R6, R7, ADR-05] — tier: standard — [parallel with A-T9, A-T10, A-T11]
  - files: criar `src/finapp/rules/categorize.py`, `config/default_categories.yaml`, `config/provider_category_map.yaml`, `tests/rules/test_categorize.py`
  - inputs/outputs:
    - `default_categories.yaml`: chave estável (slug, ex.: `mercado`, `outros`) → nome. Os nomes: Mercado, Restaurante, Delivery, Transporte, Combustível, Moradia, Contas (luz/água/internet), Saúde, Educação, Lazer, Assinaturas, Compras, Viagem, Impostos e taxas, Pets, Presentes, Investimento (aporte), Salário, Outras receitas, Outros.
    - `provider_category_map.yaml`: categoria da Pluggy → **chave** da categoria padrão. Conferir a lista de categorias na referência pública da Pluggy (`/categories`) e mapear todas; sem equivalente → `outros`.
    - `decide(current: CategoryState, merchant_norm: str, provider_category: str | None, user_rules: Mapping[str, UUID], user_map: Mapping[str, UUID], global_map: Mapping[str, UUID], fallback: UUID) -> Decision(category_id, source)`, com a ordem manual > regra > mapa do usuário > mapa global > fallback.
    - `rule_from_correction(merchant_norm: str, category_id: UUID) -> RuleUpsert` e `reapply(rule, txs) -> list[tx_id]` (só transações com origem diferente de `user` e de `installment`, do mês corrente em diante: as duas são protegidas).
  - follow: ADR-05
  - done when: cada passo da ordem testado + a reaplicação não toca edições manuais; `reapply` não lista parcela `installment` nem `user` — test: `pytest tests/rules/test_categorize.py -q --cov=finapp.rules.categorize --cov-fail-under=95`

## Sincronização e alertas

- [ ] **A-T13 Rodada de sincronização** — covers [R2, R3, R4, R5, R7, R8, R9, NF6, NF8, NF12, ADR-04] — tier: strong — (depends on A-T3f, A-T6, A-T7, A-T9, A-T10, A-T11, A-T12)
  - files: criar `src/finapp/sync/__init__.py`, `src/finapp/sync/runner.py`, `src/finapp/sync/seed.py`, `tests/sync/test_runner.py` (unitários), `tests/db/test_sync_runner.py` (os cenários com Postgres); editar `src/finapp/cli.py` (`sync [--connection ID] [--provider fake|pluggy]`) e `tests/test_smoke.py` (só a expectativa deste comando: sai da lista de "não implementado" e ganha um teste do comportamento; os outros comandos continuam cobertos)
  - inputs/outputs:
    - `run(provider: DataProvider, today: date) -> RunStats`, seguindo os passos 1–6 de `design.md` → "Rodada de sincronização". O job conecta como `finapp_sync` (`FINAPP_DB_URL` = secret `db-url-sync`): lista os usuários com `users.sync_user_ids` em `system_session` e processa cada um em `user_session`. Só pula a importação de um item (passo 1) se a conexão já tiver `last_success_at`, **não** tiver episódio de erro aberto (`error_since` nulo) **e** o `updated_at` do provedor for conhecido e igual ao `provider_updated_at` gravado por `mark_success` na última importação bem-sucedida; na dúvida, importa. Janela: 1ª vez = `today − 365 dias`; depois, `last_success_at − 10 dias`. Transação ausente no provedor dentro da janela → `removed_at`. Ignorar contas `investment`/`other`. Empréstimo sem `account_id` no provedor: cria (`upsert_account`) uma conta local `kind='loan'` com `provider_account_id = 'loan:<id do empréstimo>'`, estável entre rodadas, e grava o empréstimo nela. O `upsert_loan` acha o empréstimo pela conexão e pelo id do provedor, então mudar de conta real para a sintética (ou o inverso) move a mesma linha, sem duplicar a dívida (R14). Cada conexão num **savepoint próprio** (`conn.transaction()` aninhado) dentro de `try/except`: num erro (inclusive de SQL), o savepoint é desfeito, `mark_error` grava a mensagem genérica e as outras conexões do usuário seguem.
    - `seed.py`: na 1ª conexão de um usuário, garante as categorias padrão (`ensure_defaults`, que não recria uma já renomeada) e resolve as chaves do YAML com `default_ids` (o fallback é a chave `outros`), nunca pelo nome. O `provider_category_map.yaml` (categoria da Pluggy → chave) vira o `global_map` do `decide` via `default_ids`; o `user_map` é `user_provider_map` (pelo id). O app não grava linhas globais (A-T2d).
    - Gravar em `raw_records` (o `raw` de cada modelo, A-T5) antes de normalizar. Nunca sobrescrever `category_source='user'` nem `internal_source='user'`. A categoria só é decidida (`decide`) para transação **inserida** ou ainda sem categoria; reimportar (`updated`/`unchanged`) não muda a categoria gravada, mesmo que a regra ou o mapa de origem tenham sido arquivados (o histórico fica como está). Exceção (R9): quando uma transação ganha a `purchase_key` (por exemplo, a pendente que é efetivada com os dados da parcela) e alguma parcela dessa compra (ela mesma ou outra) tem categoria `user`, a rodada chama `set_purchase_category` com essa categoria e o id da parcela `user` (as correções explícitas deixam a compra com uma categoria só): as parcelas `user` continuam `user` e as demais viram `installment` (protegidas na sincronização, fora do M1).
  - follow: ADR-04; AGENTS.md (acesso só por `user_session`)
  - done when: com `FakeProvider` + Postgres local, (1) a 1ª rodada importa tudo, (2) a 2ª rodada não muda nada (idempotência: contagens iguais e nenhum `updated`), (3) pending → posted atualiza a mesma linha, (4) o estorno ganha `removed_at`, (5) a edição manual sobrevive, (6) a conexão com erro não bloqueia a outra; (7) um campo que só existe na fixture e o sinal original do valor aparecem em `raw_records`; (8) um erro de SQL na 1ª conexão de um usuário grava o erro e a 2ª conexão do mesmo usuário sincroniza; (9) a 1ª rodada importa mesmo com o `updated_at` do item igual ao gravado e com as duas datas nulas; (10) empréstimo sem conta entra uma vez só, em duas rodadas, e um empréstimo que passa de conta informada para nula (e o inverso) soma uma vez só no saldo devedor; (11) sucesso → falha → recuperação com a mesma data do item → nova falha: a recuperação importa e limpa o erro, e a nova falha abre outro episódio; (12) com `Mercado` e `Outros` renomeados antes da 1ª rodada, uma compra mapeada e outra sem mapa caem nas categorias originais (mesmos ids), sem criar categorias novas; com `Mercado` juntada em `Restaurante` antes da 1ª rodada, a compra mapeada para `mercado` cai em `Restaurante`; com `Outros` juntada em outra categoria, uma compra sem mapa cai no destino; com a categoria do mapa do usuário renomeada e o nome antigo reutilizado, a compra segue o id original, que vence o mapa global; depois de arquivar a categoria de uma regra e a de uma linha do mapa do usuário, compras novas desses dois casos caem na próxima opção ativa da ordem de decisão, e as compras antigas reimportadas na janela (inalteradas) mantêm a categoria; uma parcela pendente sem dados de parcelamento, depois a correção manual de outra parcela da compra e então a efetivação com a mesma `purchase_key`: a efetivada fica com a categoria manual (origem `installment`) e o mesmo id; em dois meses com a mesma categoria nas duas parcelas, só o mês da parcela editada conta uma correção; sucesso com data T1, recadastro do item e rodada com data T2 e um lançamento novo: o lançamento entra e `provider_updated_at` só passa para T2 depois do sucesso; a 1ª parcela (janeiro) automática e a 2ª corrigida pelo usuário ainda pendente: na efetivação da 2ª, janeiro vira `installment` com a categoria dela, fevereiro segue `user`, mesmos ids; com duas correções feitas por `set_purchase_category` em parcelas diferentes, a 3ª parcela importada depois fica com a última categoria (origens `user`, `user`, `installment`) — test: `pytest tests/sync/test_runner.py tests/db/test_sync_runner.py -q`

- [ ] **A-T14 E-mail e alerta de falha de conexão** — covers [R5, NF20, ADR-09] — tier: standard — (depends on A-T13)
  - files: criar `src/finapp/notify/__init__.py`, `src/finapp/notify/resend.py`, `src/finapp/notify/alerts.py`, `src/finapp/templates/email/connection_error.txt`, `tests/notify/test_alerts.py` (unitários), `tests/db/test_connection_alerts.py` (concorrência, savepoint e rollback com Postgres); editar `src/finapp/sync/runner.py` (chamar os alertas no fim da rodada)
  - inputs/outputs:
    - `resend.send(api_key: str, to: str, subject: str, text: str) -> None` (`POST https://api.resend.com/emails`). É o único módulo que envia e-mail.
    - `alerts.connection_errors(conn, user_id, sender: Callable) -> int`: para cada conexão em erro sem `alert_log` (`kind='connection_error'`, `dedupe_key=<connection_id>:<error_since em ISO 8601>`, ou seja, um por episódio de erro, que só termina num sucesso: A-T3b), **reserva** primeiro com `record_alert` e só envia se ela devolver `True`, as duas coisas num **savepoint próprio de cada alerta** (`conn.transaction()` aninhado): se o envio falhar, só aquela reserva é desfeita, a transação do usuário segue e a próxima rodada tenta de novo só esse alerta. O e-mail traz a instituição e a data. Chamado ao fim de `sync.run` (esta tarefa edita `src/finapp/sync/runner.py` só para essa chamada).
    - Em `env != "prod"`, o `sender` padrão só registra num log local (não envia).
  - follow: ADR-09
  - done when: o mesmo erro em duas rodadas gera **um** e-mail, mesmo atravessando a meia-noite; um erro novo depois do sucesso gera outro, mesmo no mesmo dia; duas rodadas concorrentes enviam um só; uma falha do remetente não grava o alerta e a rodada seguinte envia; com duas conexões do mesmo usuário em erro e falha só no segundo envio, a rodada seguinte repete só o segundo — test: `pytest tests/notify/test_alerts.py tests/db/test_connection_alerts.py -q`

## Web (E1)

- [ ] **A-T15 App web: base, autenticação IAP e health** — covers [R22, NF14, NF22, ADR-01, ADR-08] — tier: strong — (depends on A-T3f, A-T12)
  - files: criar `src/finapp/web/__init__.py`, `src/finapp/web/main.py`, `src/finapp/web/auth.py`, `src/finapp/web/deps.py`, `src/finapp/web/routes/__init__.py`, `src/finapp/web/templates/base.html`, `src/finapp/web/static/` (Pico.css, HTMX e Chart.js **baixados e versionados**, sem CDN), `tests/web/test_auth.py`, `tests/web/test_health.py`
  - inputs/outputs:
    - `auth.py`: `verify_iap(token: str, audience: str) -> str` (e-mail), usando `google.oauth2.id_token.verify_token` com os certificados do IAP (`https://www.gstatic.com/iap/verify/public_key-jwk`) e o issuer `https://cloud.google.com/iap`. Em `env == "dev"` **e só nele**, aceita o cabeçalho `X-Dev-User: <email>`. Em `test`/`prod` esse cabeçalho é ignorado (testar).
    - `deps.py`: `current_user()` → `finapp_user_by_email` → 403 se não houver usuário; `db_session()` → `user_session(user.id)` e, no primeiro acesso, `categories.ensure_defaults` com a lista de `config/default_categories.yaml` (A-T12), para um convidado sem conexão já ver as categorias (R6).
    - `main.py`: FastAPI com o Jinja2 configurado (autoescape ligado), CSP `default-src 'self'` e cabeçalhos `X-Content-Type-Options` e `Referrer-Policy`; rotas `/healthz` (processo) e `/readyz` (`SELECT 1` com `system_session`), ambas fora da autenticação; `GET /` → redireciona para `/inicio` (a tela Início é da A-T16); a navegação das telas (Início, Gastos, Conexões, Categorias) fica no `base.html`. `main.py` registra **sozinho** todo módulo de `finapp.web.routes` que exponha `router` (`pkgutil.iter_modules`), então as A-T16…A-T21 só criam o seu módulo, sem editar `main.py`; criar `src/finapp/web/routes/__init__.py`.
    - `base.html`: layout responsivo com Pico.css e menu inferior no celular.
  - follow: ADR-01, ADR-08
  - done when: token inválido/ausente → 401; e-mail não cadastrado → 403; `X-Dev-User` ignorado fora de `dev`; o primeiro acesso de um usuário sem conexões já tem as categorias padrão; um módulo de teste em `routes/` é servido por `finapp.web.main:app` sem editar `main.py` — test: `pytest tests/web -q`

- [ ] **A-T16 Tela Início: saldo líquido** — covers [R14] — tier: standard — (depends on A-T15) — [parallel with A-T17…A-T20]
  - files: criar `src/finapp/web/routes/home.py`, `src/finapp/web/templates/home.html`, `src/finapp/rules/networth.py`, `tests/rules/test_networth.py`, `tests/web/test_home.py`
  - inputs/outputs: `net_worth(accounts: list[AccountView], now: datetime) -> NetWorth(total, by_kind, stale: bool)` (`now` com fuso, vindo da rota: `rules/` não lê relógio) = Σ saldos `checking` − Σ fatura em aberto `credit_card` − Σ `outstanding` dos empréstimos. `stale` = alguma conexão com erro aberto (`error_since`) ou com `now − last_success_at > 36 h` (ou sem sucesso nenhum). A rota usa também `list_connections` (A-T3b): toda conexão com erro aberto aparece no aviso com a instituição, a data do erro e o link para reconectar (`/conexoes`), mesmo sem contas importadas (falha na 1ª sincronização); qualquer erro aberto torna o saldo `stale`. A rota é `GET /inicio`. A tela mostra o total, a lista por conta com `balance_at` e "dados desde" (`history_from`; "sem lançamentos" se nulo) e um aviso se `stale`.
  - follow: R14; design, "Front-end"
  - done when: o cálculo é testado (incluindo uma conta desatualizada: exatamente 36 h não é `stale`, 36 h e 1 s é; uma falha 5 h depois de um sucesso já é `stale`, e a recuperação limpa); com uma conexão saudável e outra que falhou na 1ª sincronização, a tela mostra o aviso da que falhou, e depois da recuperação o aviso some, a tela é testada em `finapp.web.main:app` e a tela renderiza com o seed, mostrando "dados desde" diferente para duas contas com históricos diferentes — test: `pytest tests/rules/test_networth.py tests/web/test_home.py -q`

- [ ] **A-T17 Tela Gastos por categoria** — covers [R13] — tier: standard — [parallel with A-T16, A-T18, A-T19, A-T20]
  - files: criar `src/finapp/web/routes/spending.py`, `src/finapp/web/templates/spending.html`, `src/finapp/web/templates/_tx_list.html`, `src/finapp/rules/spending.py`, `tests/rules/test_spending.py`, `tests/web/test_spending_page.py`
  - inputs/outputs: `by_category(txs, month) -> list[CategoryTotal]`, só com `amount < 0`, `internal_kind is null`, `removed_at is null` e `competence_month = month`; `compare(a, b) -> list[Delta]`. Rota `GET /gastos?mes=AAAA-MM` com gráfico de barras (Chart.js), tabela por categoria e lista de transações expansível (HTMX `hx-get` por categoria). Na mesma rota, o filtro `?revisar=internas&mes=AAAA-MM` (padrão: mês corrente) lista as transações do mês (`list_month`) com `provider_category` de pagamento/transferência e sem `internal_pair_id` (usado pela A-T18).
  - done when: o total exclui internas e estornos; o mês do cartão segue `competence_month`; `/gastos?mes=` e `/gastos?revisar=internas` respondem no mesmo app; com candidatos em dois meses e uma transferência já pareada, o filtro de um mês lista só os candidatos sem par daquele mês — test: `pytest tests/rules/test_spending.py tests/web/test_spending_page.py -q`

- [ ] **A-T18 Corrigir categoria e desfazer movimentação interna** — covers [R7, R8, R9] — tier: standard — (depends on A-T15, A-T12) — [parallel with A-T16, A-T17, A-T19, A-T20]
  - files: criar `src/finapp/web/routes/transactions.py`, `src/finapp/web/templates/_tx_row.html`, `tests/web/test_transactions.py`
  - inputs/outputs: `POST /tx/{id}/categoria` (form `category_id`) → `set_category(..., source="user")` + `rule_from_correction` + `reapply` (sobre `list_by_merchant_from` a partir do mês corrente) + `set_purchase_category` (a compra inteira fica com a última escolha: `user` nas parcelas editadas, `installment` nas demais); responde com a linha atualizada (HTMX `hx-swap="outerHTML"`). `POST /tx/{id}/interna/desfazer` → `internal_kind=null`, `internal_source="user"` (e o par também). A lista de revisão das internas é o filtro `GET /gastos?revisar=internas` da A-T17 (mesma rota); aqui só os botões das linhas.
  - done when: a correção cria a regra, propaga para as parcelas e para outra compra do mesmo estabelecimento num mês futuro (sem mudar meses anteriores nem escolhas manuais) e não altera transações de outro usuário (teste com dois usuários); duas correções em parcelas diferentes da mesma compra deixam todas com a última categoria (a herança pela importação de uma parcela nova é testada na A-T13) — test: `pytest tests/web/test_transactions.py -q`

- [ ] **A-T19 Tela Categorias (criar, renomear, arquivar, juntar)** — covers [R6] — tier: standard — [parallel with A-T16, A-T17, A-T18, A-T20]
  - files: criar `src/finapp/web/routes/categories.py`, `src/finapp/web/templates/categories.html`, `tests/web/test_categories.py`
  - inputs/outputs: CRUD; `POST /categorias/{a}/juntar` (form `destino=b`) move, numa transação, as transações, as regras e o mapa do usuário de A para B e arquiva A. Nomes únicos por usuário, sem diferenciar maiúsculas.
  - done when: juntar move tudo e A fica arquivada — test: `pytest tests/web/test_categories.py -q`

- [ ] **A-T20 Tela Conexões + fluxo do Pluggy Connect** — covers [R1, R3, R5] — tier: standard — (depends on A-T15, A-T6, A-T7) — [parallel with A-T16…A-T19]
  - files: criar `src/finapp/web/routes/connections.py`, `src/finapp/web/templates/connections.html`, `src/finapp/web/static/connect.js`, `tests/web/test_connections.py`
  - inputs/outputs: `GET /conexoes` lista as conexões (instituição, status, `last_success_at`, erro genérico). `POST /conexoes/token` → `create_connect_token(client_user_id=str(user.id))` → JSON com o token. `connect.js` abre o widget oficial `pluggy-connect` (script versionado em `static/`; conferir o nome do pacote/arquivo na doc da Pluggy) e, no `onSuccess`, faz `POST /conexoes` com o `itemId`, que grava `connections` para o usuário atual. A tela mostra "Dados atualizados 1x por dia pelo provedor" (R3).
  - done when: com o provider fake, o POST do itemId cria a conexão do usuário certo; o token não aparece em logs — test: `pytest tests/web/test_connections.py -q`

- [ ] **A-T21 Relatório do mês (M1, M2, NF10)** — covers [R7, R13, NF10, M1, M2] — tier: standard — (depends on A-T17, A-T18)
  - files: criar `src/finapp/rules/report.py`, `src/finapp/web/routes/report.py`, `src/finapp/web/templates/report.html`, `tests/rules/test_report.py`; editar `src/finapp/cli.py` (`report --month AAAA-MM --user EMAIL`); editar `tests/test_smoke.py` (só a expectativa deste comando: sai da lista de "não implementado" e ganha um teste do comportamento; os outros comandos continuam cobertos)
  - inputs/outputs: `month_report(...) -> MonthReport(total_spent, correction_rate, reconciliation: list[BillCheck(bill_id, total, sum_lines, diff)])`, em que `correction_rate` = transações do mês com `category_source='user'` ÷ total de transações não internas (a origem `installment`, herdada entre parcelas, não conta como correção). A tela `/relatorio?mes=` mostra M1 (meta ≤ 10%) e M2 (diferença por fatura = 0).
  - done when: a fixture de fatura concilia com diff 0; a taxa é calculada corretamente; com cinco transações não internas em cada um de dois meses, uma edição direta (`user`) no primeiro e só a parcela herdada (`installment`) no segundo, `correction_rate` dá 20% e 0% — test: `pytest tests/rules/test_report.py -q`

## Infra e entrega

- [ ] **A-T22 Dockerfile** — covers [NF16] — tier: light — (depends on A-T1)
  - files: criar `Dockerfile`, `.dockerignore`; editar `.github/workflows/ci.yml` (job `container`), `src/finapp/cli.py` (`serve`, com import tardio de `finapp.web.main`, que chega na A-T15) e `tests/test_smoke.py` (incluir o comando novo no conjunto de `test_cli_subcomandos_registrados`)
  - inputs/outputs: `python:3.12-slim`, instala o pacote sem o extra dev, usuário não root uid 10001, `ENTRYPOINT ["finapp"]`, `CMD ["serve"]` (adicionar `serve` ao CLI = `uvicorn finapp.web.main:app --host 0.0.0.0 --port 8080`). `.dockerignore` exclui `.env*` (exceto `.env.example`), `.data`, `dump-shape`, `tests`, `.git`. O job `container` faz o build e verifica que `/app/.env` e `/app/dump-shape` não existem na imagem. Modelo: `D:\projects\linkedin-job-agent\Dockerfile`.
  - done when: a imagem builda e `docker run --rm img --help` funciona — test: job `container` verde

- [ ] **A-T23 Terraform** — covers [ADR-01, ADR-04, ADR-10, ADR-11, NF23] — tier: strong — (depends on A-T22)
  - files: criar `infra/` (`versions.tf`, `variables.tf`, `apis.tf`, `state.tf`, `service_accounts.tf`, `iam.tf`, `wif.tf`, `registry.tf`, `secrets.tf`, `run.tf` (service `finapp-web` + jobs `finapp-sync` e `finapp-migrate`), `scheduler.tf`, `monitoring.tf`, `budget.tf`, `outputs.tf`, `terraform.tfvars.example`, `README.md`), `infra/scripts/plan_summary.py`; editar `.github/workflows/ci.yml` (job `terraform`: fmt, validate) e criar `.github/workflows/infra.yml` (plan no PR com resumo sem valores; apply na `main` com o environment `prod`)
  - inputs/outputs: seguir o padrão de `D:\projects\linkedin-job-agent\infra\` (app.tf, run.tf, scheduler.tf, wif.tf, secrets.tf) e de `D:\projects\roadmap-site\infra\` (state, plan_summary), com estas diferenças: região `us-east1`; `finapp-web` com `iap_enabled = true`, `min=0`, `max=1`, `cpu_idle=true`; jobs sem retry; Scheduler `0 6,11,16,21 * * *` em `America/Sao_Paulo` para `finapp-sync`; secrets (só containers): `pluggy-client-id`, `pluggy-client-secret`, `db-url-app`, `db-url-sync`, `db-url-migrator`, `resend-api-key`; SAs `finapp-web` (`db-url-app`) e `finapp-sync` (`db-url-sync`), cada uma com acesso só aos seus secrets e `finapp-migrate` (só `db-url-migrator`); alerta no Monitoring para falha do job ou nenhuma execução com sucesso em 26 h; `google_billing_budget` de US$ 1 (se a identidade de apply não puder, documentar no `infra/README.md`); variável `iap_members` (lista de e-mails) → `roles/iap.httpsResourceAccessor`.
  - follow: ADR-01, ADR-04, ADR-10, ADR-11
  - do not touch: `src/`
  - done when: `terraform fmt -check` e `terraform validate` passam no CI; o plan resumido no PR não mostra valores — test: job `terraform` verde

- [ ] **A-T24 Deploy com migração, canário e rollback (G5)** — covers [ADR-12, F-ADR-05] — tier: standard — (depends on A-T23)
  - files: criar `.github/workflows/deploy.yml`, `docs/deploy.md`
  - inputs/outputs: gatilho `workflow_run` do CI na `main` (sucesso) + `workflow_dispatch`; environment `prod`; WIF. Passos: build → push no Artifact Registry → `gcloud run jobs update finapp-migrate --image <digest>` + `gcloud run jobs execute finapp-migrate --wait` → `gcloud run deploy finapp-web --image <digest> --no-traffic --tag canary` → smoke test em `/healthz` e `/readyz` da URL `canary` com ID token (audience = OAuth client do IAP, secret `IAP_CLIENT_ID` do GitHub) → `gcloud run services update-traffic finapp-web --to-latest`; se o smoke falhar, sair com 1 sem mover o tráfego → `gcloud run jobs update finapp-sync --image <digest>`. Modelo: `D:\projects\linkedin-job-agent\.github\workflows\deploy.yml`. `docs/deploy.md` explica o rollback manual (`update-traffic --to-revisions=<anterior>=100`). O deploy (inclusive o `workflow_dispatch`) só segue se os jobs `quality` e `db` do CI estiverem verdes **no mesmo SHA**; senão, falha antes do build.
  - follow: ADR-12, F-ADR-05
  - done when: o workflow é válido (`actionlint`); o primeiro deploy real é verificado na A-T25 — test: `actionlint .github/workflows/deploy.yml`

- [ ] **A-T25 Bootstrap de contas e infraestrutura** — covers [ADR-01, ADR-02, ADR-09, ADR-10] — tier: human (sessão principal + dono; exceção FF2-7) — (depends on A-T23, A-T24, A-T16, A-T13, A-T30: o agendamento do sync precisa do comando pronto)
  - passos (registrar cada um em `docs/bootstrap.md`, **sem valores**):
    1. GCP: criar o projeto dedicado, vincular o billing e aplicar o bootstrap do state/WIF localmente com a conta do dono (como em `roadmap-site/docs/infra-bootstrap.md`).
    2. OAuth client do IAP criado à mão no Google Auth Platform (público External, modo teste; *test users* = dono, depois os convidados), como no job-agent (design da spec 012, "T-140 results").
    3. Supabase: projeto na região `us-east-1`; **desligar a Data API**; gerar as senhas de `finapp_app`, `finapp_migrator` e `finapp_sync` (o **dono** gera e digita; os papéis só passam a existir no bootstrap abaixo); obter as URLs do pooler em modo transaction. **Bootstrap do banco (uma vez):** só a partir de um SHA da `main` com os jobs `quality` e `db` do CI verdes (o isolamento por tabela da A-T4 inclusive); o dono roda `finapp migrate` com a URL do papel administrador (`postgres`) e `FINAPP_APP_DB_PASSWORD`. Isso aplica **todas** as migrações pendentes: a `0000` cria os papéis e passa a `schema_migrations` para o `finapp_migrator`, e as seguintes já criam as tabelas como `finapp_migrator` (`set local role`). Em seguida o dono define as senhas do migrator e do sync (`alter role finapp_migrator password ...` e `alter role finapp_sync password ...`, digitadas por ele no SQL Editor) e **valida a conexão pelo pooler** com `db-url-migrator` antes do 1º deploy. Daí em diante o job `finapp-migrate` conecta como `finapp_migrator` e aplica só as novas, sem a senha do app.
    4. Pluggy: conta no dashboard, Development Application e conector MeuPluggy adicionado; o dono conecta os próprios bancos no meu.pluggy.ai.
    5. Resend: conta e chave de API (domínio de teste no piloto).
    6. O dono grava os valores com `gcloud secrets versions add <nome> --data-file=-` **no próprio terminal**.
    7. `terraform apply` via `infra.yml` (aprovação no `prod`); 1º deploy (A-T24); `finapp user invite <e-mail do dono> --owner` (A-T30), executado como um Cloud Run Job avulso com `db-url-migrator`.
  - done when: o dono abre o app pelo celular, passa pelo IAP e vê a tela Início vazia; o job `finapp-sync` roda sem conexões e termina com sucesso — test: verificação manual + `/readyz` 200

- [ ] **A-T26 Primeiro mês real (aceite da E1)** — covers [M1, M2] — tier: human — (depends on A-T25, A-T8, A-T13, A-T20, A-T21)
  - passos: conectar os bancos pelo app (R1); esperar a 1ª rodada; usar durante o mês, corrigindo categorias; no fechamento, rodar `/relatorio` e registrar M1 (correção ≤ 10%?) e M2 (diff de fatura = 0?) no `spec.md`, seção "Questões em aberto", como resultado do piloto.
  - também medir NF7: abrir Início e Gastos no celular em 4G e anotar o tempo (meta ≤ 2 s com a instância já quente; anotar o cold start à parte).
  - done when: M1, M2 e NF7 medidos e registrados; problemas viram tarefas novas

- [ ] **A-T27 Backup semanal (RK3)** — covers [RK3] — tier: standard — (depends on A-T13, A-T23)
  - files: criar `src/finapp/backup.py`, `tests/test_backup.py` (unitários), `tests/db/test_backup_restore.py` (dump e restauração com Postgres); editar `src/finapp/cli.py` (`backup`), `Dockerfile` (`postgresql-client`), `.github/workflows/ci.yml` (no job `container`, depois do build: `docker run --rm --entrypoint pg_dump <img> --version`), `tests/test_smoke.py` (incluir o comando novo no conjunto de `test_cli_subcomandos_registrados`), `infra/run.tf` (job `finapp-backup` com o SA `finapp-migrate` + bucket `finapp-backups` com retenção de 8 versões), `infra/scheduler.tf` (domingo 03:00)
  - inputs/outputs: `finapp backup` roda `pg_dump --format=custom` com `db-url-migrator` e envia para `gs://<bucket>/AAAA-MM-DD.dump`. A imagem precisa do `postgresql-client` (editar o `Dockerfile`).
  - Atenção (A-T2b–A-T2d): com `FORCE ROW LEVEL SECURITY`, um `pg_dump` como `finapp_migrator` (dono) passa pelas policies e exporta 0 linhas. Definir nesta tarefa um papel de backup compatível com a ADR-02 (ex.: `finapp_backup` com `BYPASSRLS` e só `SELECT`, criado pelo dono no Supabase) e o secret dele, sem afrouxar o RLS do app.
  - done when: teste com o Postgres local gera um dump, restaura num banco descartável e confere as linhas fictícias de **dois** usuários, rodando com o mesmo papel do job; o job `container` roda `pg_dump --version` na imagem final (`--entrypoint pg_dump`, porque o entrypoint é `finapp`) — test: `pytest tests/test_backup.py tests/db/test_backup_restore.py -q`

- [ ] **A-T28 Logs estruturados sem dados sensíveis** — covers [NF15, design "Observabilidade"] — tier: standard — (depends on A-T1)
  - files: criar `src/finapp/logging.py`, `tests/test_logging.py`
  - inputs/outputs: `configure(env)`: logs JSON em `prod` (campos `severity`, `message`, `event`, `run_id`) e texto em `dev`. Um `logging.Filter` que **remove** (troca por `[redacted]`) valores parecidos com dinheiro (`R$`/decimais com 2 casas), e-mails, UUIDs de provedor e qualquer chave de `extra` fora da allowlist (`event`, `run_id`, `count`, `duration_ms`, `status`, `connection_ref` com hash curto). Usado por web, sync e jobs.
  - done when: teste prova que valores, e-mails e descrições logados por engano saem redigidos — test: `pytest tests/test_logging.py -q`

- [ ] **A-T29 Modo local `finapp dev`** — covers [NF18, ADR-10] — tier: standard — (depends on A-T13, A-T15, A-T30)
  - files: editar `src/finapp/cli.py` (`dev`) e `tests/test_smoke.py` (só a expectativa deste comando: sai da lista de "não implementado" e ganha um teste do comportamento; os outros comandos continuam cobertos); criar `tests/test_cli_dev.py` (unitários, como a recusa de URL remota) e `tests/db/test_cli_dev_seed.py` (banco vazio e 2ª execução)
  - inputs/outputs: `finapp dev` = valida a URL (só `localhost`/`127.0.0.1`) e só então migra o banco do compose com `finapp.db.migrate.run(url, {"app_password": None})` (sem senha: o papel `finapp_app` compartilhado da instância local não muda; não depende de `FINAPP_APP_DB_PASSWORD`) + cria o usuário `dev@example.com` (pela API administrativa da A-T30, `finapp.users`/`db.admin`, com a URL do compose) + a conexão do item da fixture (`upsert_connection` em `user_session` do usuário dev: idempotente) + `sync --provider fake`. A URL administrativa só serve ao bootstrap e ao convite; o sync usa `init_pool(url, local_role="finapp_sync")` e o web `init_pool(url, local_role="finapp_app")` + sobe o uvicorn com `FINAPP_ENV=dev` (o cabeçalho `X-Dev-User` é aceito só aqui, A-T15). Recusa rodar se `FINAPP_DB_URL` não apontar para `localhost`/`127.0.0.1`.
  - done when: em banco vazio, `finapp dev` sobe o app com 2 meses de dados fictícios; rodado de novo, não duplica usuário, conexão nem transações; recusa uma URL remota antes de tocar no banco. O teste de banco confere o papel efetivo de cada fase (sync como `finapp_sync`, web como `finapp_app`) e o isolamento entre dois usuários fictícios; roda com `FINAPP_ENV=dev`, sem `FINAPP_APP_DB_PASSWORD` e num banco descartável **sem** a fixture `migrated` — test: `pytest tests/test_cli_dev.py tests/db/test_cli_dev_seed.py -q`

- [ ] **A-T30 Gestão de usuários pelo CLI** — covers [R18 (parcial E1), R21 (base)] — tier: strong (migração 0005 mexe em policy de `users`: RK4) — (depends on A-T4: o job `db` do CI, com o isolamento por tabela, precisa existir antes da 0005 ir para produção)
  - files: editar `src/finapp/cli.py` (`user invite EMAIL [--name] [--owner]`, `user list`) e `tests/test_smoke.py` (só a expectativa deste comando: sai da lista de "não implementado" e ganha um teste do comportamento; os outros comandos continuam cobertos); criar `src/finapp/db/admin.py`, `src/finapp/db/migrations/0005_users_admin.sql`, `src/finapp/users.py`, `tests/test_users.py` (CLI), `tests/db/test_users_admin.py` (a 0005 e `db/admin.py` no banco descartável, rodado pelo job `db` do CI)
  - inputs/outputs: `invite` cria a linha em `users` (e-mail normalizado em minúsculas) e imprime o lembrete "adicione o e-mail em `iap_members` (Terraform) e como test user do OAuth". Roda como job avulso com `db-url-migrator` (exceção administrativa, design "Papéis do Postgres").
    - `db/admin.py`: `admin_session(db_url)` (conexão própria, fora do pool do app, só para o CLI), `invite_user(conn, email, display_name, role) -> User` (`on conflict` no e-mail: idempotente) e `list_users(conn) -> list[User]`. Só `users.py`/`cli.py` usam este módulo.
    - `0005_users_admin.sql`: como `finapp_migrator`, policy `p_admin_insert on users for insert to finapp_migrator with check (true)` (a `p_login_lookup` da 0001 só dá `SELECT`); sem `UPDATE`/`DELETE`.
  - done when: `invite` é idempotente; e-mails com caixa diferente não duplicam; convite e listagem funcionam como `finapp_migrator`; `finapp_app` e `finapp_sync` sem `app.user_id` não conseguem inserir nem listar usuários — test: `pytest tests/test_users.py tests/db/test_users_admin.py -q`

## Épicos E2 e E3 (detalhar depois do aceite da E1)

- [ ] **E2-1 Orçamento por categoria** — [R10] — migração `budgets`, `rules/budget.py`, tela Orçamento
- [ ] **E2-2 Alertas de orçamento por e-mail** — [R11, NF20] — limiares 80%/100% em `notify/alerts.py`
- [ ] **E2-3 Futuro: parcelas do cartão** — [R12] — tela Futuro usando `project_future`
- [ ] **E2-4 Financiamento** — [R15] — tela e edição manual de `loans` (depende da Q2)
- [ ] **E2-5 Recorrentes** — [R16] — migração `recurring`, `rules/recurring.py`, confirmar/rejeitar
- [ ] **E2-6 Previsão de saldo do mês** — [R17] — `rules/forecast.py`
- [ ] **E3-0 Resposta da Pluggy sobre terceiros (Q3/RK1)** — human — pré-requisito da E3
- [ ] **E3-1 Convite de usuários + IAP** — [R18] — `finapp user invite`, `iap_members`
- [ ] **E3-2 Grupo "casa" e compartilhamento** — [R20] — migração `households`/`shares` + policies de leitura compartilhada + testes de isolamento atualizados (strong)
- [ ] **E3-3 Consentimento, exportação e exclusão** — [R21, NF19] — termo, CSV e exclusão em cascata + `delete_item` na Pluggy

## Contagem por tier (E1)
- light: 2 (A-T1, A-T22)
- standard: 16 (A-T5, A-T6, A-T7, A-T9, A-T12, A-T14, A-T16, A-T17, A-T18, A-T19, A-T20, A-T21, A-T24, A-T27, A-T28, A-T29)
- strong: 17 (A-T2a, A-T2b, A-T2c, A-T2d, A-T3a, A-T3b, A-T3c, A-T3d, A-T3e, A-T3f, A-T4, A-T10, A-T11, A-T13, A-T15, A-T23, A-T30)
- human: 3 (A-T8 execução, A-T25, A-T26)

> Nota: A-T8 tem parte de código `standard` (função `shape`) e a execução `human`.
