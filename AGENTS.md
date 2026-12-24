<!-- fabrica: v0.1.4 -->
# Regras comuns a todo produto da fábrica

## Regras que você NUNCA quebra

1. Nunca ler, criar, imprimir ou pedir segredos, `.env` real, credenciais ou dados reais de usuários.
2. Não desligar nem afrouxar gates, testes de segurança/isolamento ou permissões.
3. Não alterar testes de aceitação para passar: mude a spec antes.
4. Logs nunca contêm dados pessoais nem financeiros.
5. Só altere os arquivos listados na tarefa. Se precisar de outro, pare e pergunte.
6. Uma tarefa por PR, com `Task:`, `Builder:` e `Cycle:` preenchidos.

## Fluxo SDD

- As specs ficam em `specs/<feature>/` (`spec.md`, `design.md`, `tasks.md`).
- Os commits e o PR referenciam `T-xx` (tarefa) e `R*` (requisito).

## Regras do produto

1. Todo acesso ao banco passa por `finapp.db` e `user_session(user_id)` (ADR-02). Nenhum outro módulo abre conexão.
2. Nunca desligar RLS nem os testes de isolamento entre usuários.
3. Só `providers/pluggy.py` fala com a Pluggy e só `notify/resend.py` envia e-mail.
4. `rules/` é pura: sem I/O, sem banco, sem rede, sem relógio implícito (a data entra como parâmetro).

## Mapa de código

| Caminho (`src/finapp/`) | Responsabilidade | Requisitos |
|---|---|---|
| `web/` | FastAPI: rotas, templates Jinja2, HTMX. Valida o JWT do IAP, resolve o usuário e abre a transação com `app.user_id` | R6–R22 |
| `web/csrf.py` | Recusa método que muda estado vindo de outro site | R19 |
| `web/auth.py` | Verifica `x-goog-iap-jwt-assertion` (audiência = backend do IAP), mapeia e-mail → `users.id`. E-mail fora da tabela → 403 | R18, R22, NF14 |
| `db/` | **Único** acesso ao banco: pool `psycopg`, `user_session(user_id)` (transação + `SET LOCAL`), repositórios por agregado | NF17, R19 |
| `db/migrations/*.sql` | Schema versionado em SQL puro, numerado, com RLS em todas as tabelas | NF17 |
| `providers/base.py` | Interface `DataProvider` (Protocol) e modelos Pydantic neutros (`ProviderAccount`, `ProviderTransaction`, `ProviderBill`, `ProviderLoan`) | NF1 |
| `providers/pluggy.py` | **Único** módulo que fala com a Pluggy (httpx). Converte JSON da Pluggy → modelos neutros | R1–R4, NF1 |
| `providers/fake.py` | Provider fictício com fixtures JSON (`tests/fixtures/pluggy/`). Usado em testes e no modo local | G2, NF18 |
| `sync/runner.py` | Orquestra uma rodada: usuários → conexões → buscar → gravar raw → normalizar → regras → alertas | R2–R5, NF6 |
| `sync/accounts.py`, `derive.py`, `internal.py`, `purchases.py`, `seed.py` | Etapas da rodada: faturas e empréstimos; derivados e categoria; movimentações internas; compras parceladas; categorias padrão | R2, R4, R6–R9, R14 |
| `rules/merchant.py` | Normalização de descrição → `merchant_norm` (pura) | R7 |
| `rules/categorize.py` | Ordem de decisão da categoria (pura) | R6, R7 |
| `rules/internal.py` | Detecção de pagamento de fatura e transferência entre contas próprias (pura) | R8, NF9 |
| `rules/installments.py` | Mês de competência e agrupamento de parcelas (pura) | R9, R12 |
| `rules/spending.py` | Gastos por categoria e por dia (pura) | R13 |
| `rules/networth.py` | Saldo líquido (pura) | R14 |
| `rules/commitments.py` | Parcelas a pagar e próxima fatura (pura) | R12, R14 |
| `rules/report.py` | Relatório do mês: M1, M2 e conciliação (pura) | R7, R13, NF10 |
| `rules/budget.py` | **E2, ainda não existe.** Gasto × teto, limiares de alerta (pura) | R10, R11 |
| `rules/recurring.py` | **E2, ainda não existe.** Sugestão de recorrentes (pura) | R16 |
| `rules/forecast.py` | **E2, ainda não existe.** Previsão de saldo do mês (pura) | R17 |
| `notify/resend.py` | **Único** módulo que envia e-mail | R5, R11 |
| `notify/alerts.py` | Decide o que enviar e grava em `alert_log` (sem repetir) | R5, R11, NF20 |
| `users.py`, `db/admin.py` | Gestão de usuários pelo CLI: convite e listagem (exclusão e exportação são da E3) | R18, R21 |
| `backup.py` | `pg_dump` semanal para o bucket de backups | RK3 |
| `logging.py` | Logs estruturados. O filtro só confere os caracteres da mensagem e as chaves de `extra`; usar mensagem fixa, sem dado, é obrigação de quem chama | NF15 |
| `cli.py` | `finapp sync`, `migrate`, `serve`, `dev` (modo local com provider fake), `user invite/list`, `report`, `dump-shape`, `backup` | R18, R21 |
| `infra/` (raiz) | Terraform: projeto, APIs, SAs, WIF, Cloud Run service + jobs, Scheduler, secrets (só containers), IAP, budget | ADR-01, ADR-10 |

## Comandos

- `python scripts/check.py`: ruff, mypy e pytest (o mesmo que o CI roda).
- `finapp migrate`: aplica as migrações em `src/finapp/db/migrations/`.
- `finapp dev`: sobe o app local com o provider fictício (sem Pluggy real).
