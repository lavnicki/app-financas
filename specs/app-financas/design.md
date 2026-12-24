# App de finanças pessoais — Design

> Fase 3 do SDD: **como** atender `spec.md`.
> Reaproveita padrões já provados em `linkedin-job-agent` (Cloud Run + IAP, Cloud Run Job + Scheduler, Terraform com WIF sem chave, gates de CI) e `roadmap-site` (Jinja2, pipeline *fail-closed*).
> ADRs do job-agent citados como `JA-ADR-NNNN`.

## Visão geral

```mermaid
flowchart LR
    subgraph User["Usuários (celular / PC)"]
        B[Navegador]
    end
    subgraph GCP["GCP — projeto dedicado finapp"]
        IAP[IAP<br/>login Google + 2FA]
        APP[Cloud Run service<br/>finapp-web<br/>FastAPI + Jinja2 + HTMX]
        SCH[Cloud Scheduler<br/>4x/dia]
        JOB[Cloud Run Job<br/>finapp-sync]
        MIG[Cloud Run Job<br/>finapp-migrate]
        SM[(Secret Manager<br/>Pluggy, DB, Resend)]
        BKP[Cloud Run Job<br/>finapp-backup<br/>semanal]
        GCS[(Cloud Storage<br/>dumps)]
        BUD[Budget alert<br/>R$ 6]
    end
    subgraph SB["Supabase (free)"]
        PG[(Postgres<br/>RLS por app.user_id<br/>Data API desligada)]
    end
    PL[Meu Pluggy / Pluggy API<br/>atualiza 1x/dia]
    RS[Resend<br/>e-mail]
    GH[GitHub Actions<br/>CI + deploy via WIF]

    B --> IAP --> APP
    APP -- SET LOCAL app.user_id --> PG
    APP -- connect token / widget --> PL
    SCH --> JOB
    JOB -- por usuário --> PL
    JOB -- upsert + categorizar + alertas --> PG
    JOB --> RS
    GH -- build, migrate, deploy --> MIG & APP & JOB & BKP
    MIG --> PG
    SCH --> BKP
    PG -- pg_dump --> BKP --> GCS
    SM -. montado em runtime .-> APP & JOB & MIG & BKP
```

**Ideia central:** um único pacote Python (`finapp`) com quatro pontos de entrada: o app web e os jobs de sincronização, migração e backup. Toda regra de negócio (categorização, movimentação interna, parcelas, orçamento, alertas) é **pura** (sem I/O) e testada à parte. Cada destino externo tem um módulo só: `providers/pluggy.py` (Pluggy), `notify/resend.py` (e-mail), `web/auth.py` (certificados do IAP) e `backup.py` (token da service account e Cloud Storage). O acesso ao banco passa por `db/`; a exceção é o `backup.py`, que chama o `pg_dump` com o papel `finapp_backup`, só de leitura.

## Componentes

| Caminho (`src/finapp/`) | Responsabilidade | Requisitos |
|---|---|---|
| `web/` | FastAPI: rotas, templates Jinja2, HTMX. Valida o JWT do IAP, resolve o usuário e abre a transação com `app.user_id` | R6–R22 |
| `web/csrf.py` | Recusa método que muda estado vindo de outro site | R19 |
| `web/auth.py` | Verifica `x-goog-iap-jwt-assertion` (audiência = backend do IAP), mapeia e-mail → `users.id`. E-mail fora da tabela → 403 | R18, R22, NF14 |
| `db/` | **Único** acesso ao banco: pool `psycopg`, `user_session(user_id)` (transação + `SET LOCAL`), repositórios por agregado | NF17, R19 |
| `db/migrations/*.sql` | Schema versionado em SQL puro, numerado, com RLS em todas as tabelas | NF17 |
| `providers/base.py` | Interface `DataProvider` (Protocol) e modelos Pydantic neutros (`ProviderAccount`, `ProviderTransaction`, `ProviderBill`, `ProviderLoan`) | NF1 |
| `providers/pluggy.py` | **Único** módulo que fala com a Pluggy (httpx). Converte JSON da Pluggy → modelos neutros | R1–R4, NF1 |
| `providers/shape.py` | Forma dos dados do provedor, sem valores (A-T8) | RK2 |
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
| `logging.py` | Logs estruturados. O filtro confere os caracteres da mensagem e as chaves e os valores de `extra` (tipo e formato); usar mensagem fixa, sem dado, é obrigação de quem chama | NF15 |
| `cli.py` | `finapp sync`, `migrate`, `serve`, `dev` (modo local com provider fake), `user invite/list`, `report`, `dump-shape`, `backup` | R18, R21 |
| `infra/` (raiz) | Terraform: projeto, APIs, SAs, WIF, Cloud Run service + jobs, Scheduler, secrets (só containers), IAP, budget | ADR-01, ADR-10 |

## Modelo de dados (Postgres)

Todas as tabelas de usuário têm `user_id uuid not null`, **RLS habilitado e forçado** (`FORCE ROW LEVEL SECURITY`), e a policy base é esta:

```sql
using (user_id = nullif(current_setting('app.user_id', true), '')::uuid)
```

As tabelas compartilháveis (`accounts`, `transactions`, `bills`, `budgets`) também têm uma policy de leitura via `shares` (grupo "casa", R20). Valores em `numeric(14,2)`, datas em `date`, instantes em `timestamptz`.

| Tabela | Colunas principais | Notas |
|---|---|---|
| `users` | `id uuid pk`, `email citext unique`, `display_name`, `role` (`owner`/`member`), `consent_at`, `created_at` | Sem RLS por `user_id`: o app só lê a própria linha via função `current_user_row()` |
| `households` | `id`, `created_at` | Grupo "casa" (máx. 2 membros, por constraint/trigger) |
| `household_members` | `household_id`, `user_id`, `joined_at` | pk composta |
| `shares` | `id`, `user_id` (dono), `household_id`, `resource_type` (`account`/`budget`), `resource_id` | Compartilhamento seletivo (R20) |
| `connections` | `id`, `user_id`, `provider` (`pluggy`), `provider_item_id`, `institution`, `status`, `provider_updated_at` (data do item na última importação com sucesso), `last_success_at`, `last_error`, `error_since` (início do episódio de erro, 0003), `error_notified_at` | unique (`user_id`, `provider_item_id`) (0003). `provider_item_id` é sensível: nunca vai para logs |
| `accounts` | `id`, `user_id`, `connection_id`, `provider_account_id`, `kind` (`checking`/`credit_card`/`loan`), `name`, `balance`, `credit_limit`, `balance_at`, `missing_since` (0003: a conta não veio na última listagem completa da conexão; a rodada marca depois de listar e o próximo upsert da conta limpa) | unique (`connection_id`, `provider_account_id`) |
| `raw_records` | `id`, `user_id`, `connection_id`, `entity` (`transaction`/`bill`/`loan`/`account`), `provider_id`, `payload jsonb`, `fetched_at` | Camada bruta (NF12). unique (`connection_id`, `entity`, `provider_id`), upsert |
| `transactions` | `id`, `user_id`, `account_id`, `provider_tx_id`, `date`, `amount` (negativo = saída), `description`, `merchant_norm`, `provider_category`, `status` (`pending`/`posted`), `bill_id`, `competence_month date`, `installment_no`, `installment_total`, `purchase_key`, `category_id`, `category_source` (`map`/`rule`/`user`/`default`/`installment`: herdada de outra parcela da compra, protegida como `user` mas fora do numerador do M1; 0003), `user_category_id` e `user_category_seq` (a escolha direta do usuário nesta transação, guardada separada da vigente, e a ordem crescente das edições diretas, por sequência; só a edição direta avança; 0005), `internal_kind` (null/`bill_payment`/`transfer`), `internal_source` (`auto`/`user`), `internal_pair_id`, `removed_at` | unique (`account_id`, `provider_tx_id`) → R4/NF8 |
| `bills` | `id`, `user_id`, `account_id`, `provider_bill_id`, `close_date`, `due_date`, `total_amount` | Conciliação NF10. unique (`account_id`, `provider_bill_id`) |
| `loans` | `id`, `user_id`, `account_id`, `provider_loan_id`, `outstanding`, `installment_amount`, `installments_paid`, `installments_total`, `end_date`, `manual_overrides jsonb`, `missing_since` (0003, como em `accounts`) | R15 (campos faltantes editáveis). unique (`account_id`, `provider_loan_id`) |
| `categories` | `id`, `user_id`, `name`, `is_default`, `default_key`, `merged_into`, `archived_at` | unique (`user_id`, lower(`name`)); unique (`user_id`, `default_key`): a chave da padrão sobrevive a renomear; `merged_into` aponta o destino de uma junção (0004) |
| `provider_category_map` | `provider_category`, `category_name`, `category_id`, `user_id` (null = padrão global) | Mapa Pluggy → categorias do app. Linha do usuário aponta pelo `category_id` (0004); linha global, pelo nome. Na E1 o mapa global vem do YAML com chaves (A-T12) |
| `category_rules` | `id`, `user_id`, `merchant_norm`, `category_id`, `source_tx_id`, `created_at` | unique (`user_id`, `merchant_norm`) |
| `budgets` | `id`, `user_id`, `month date`, `category_id`, `amount`, `alerts_enabled` | unique (`user_id`, `month`, `category_id`) |
| `recurring` | `id`, `user_id`, `merchant_norm`, `typical_amount`, `day_of_month`, `status` (`suggested`/`confirmed`/`rejected`) | R16 |
| `alert_log` | `id`, `user_id`, `kind` (`budget_80`/`budget_100`/`connection_error`), `dedupe_key`, `sent_at` | unique (`user_id`, `kind`, `dedupe_key`) → NF20 |
| `sync_runs` | `id`, `started_at`, `finished_at`, `status`, `stats jsonb` | Sem dado financeiro; só contagens |

**Papéis do Postgres:**
- `finapp_app` (LOGIN, `NOBYPASSRLS`, não é dono das tabelas): usado pelo web, com DML só nas tabelas do app.
- `finapp_sync` (LOGIN, `NOBYPASSRLS`, membro de `finapp_app`; 0003): usado só pelo job `finapp-sync`. Além do DML herdado, é o único que executa `finapp_sync_user_ids`.
- `finapp_migrator` (LOGIN, com `USAGE, CREATE` em `public`; dono das tabelas do app e da `schema_migrations`, não do schema `public`): usado pelo job `finapp-migrate` e, por exceção administrativa, pelo `finapp user invite` (A-T30, job avulso). Com o RLS forçado, o dono das tabelas também passa pelas policies, então o backup (A-T27a/A-T27b) não usa este papel: usa o `finapp_backup` (abaixo). O bootstrap (A-T25) roda uma vez com o administrador do Supabase.
- `finapp_backup` (LOGIN, `BYPASSRLS`, só `SELECT` nas tabelas e sequências de `public`; criado pelo dono depois do bootstrap do banco, A-T27b): usado só pelo job `finapp-backup`, com a SA dedicada `finapp-backup`, que lê só o secret `db-url-backup` e só cria objetos no bucket de backups (retenção de 57 dias). Não escreve nada e não afrouxa o RLS do app.
- Os papéis `anon` e `authenticated` do Supabase ficam **sem nenhum grant**, e a Data API fica desligada no painel (ADR-02).
- Funções `security definer` (as únicas leituras fora do `app.user_id`; donas `finapp_migrator`, `search_path` fixo, sem `EXECUTE` para `PUBLIC`): `finapp_user_by_email` (login, 0001; `finapp_app`) e `finapp_sync_user_ids` (ids para a rodada de sincronização, 0003; só `finapp_sync`, para uma sessão web não enumerar usuários). Ambas devolvem só ids.
- Migração que cria papel (0000, 0003) roda com o administrador no bootstrap (A-T25); o job `finapp-migrate` (`finapp_migrator`, sem `CREATEROLE`) só aplica as que não criam papel.

## Fluxos

### Conectar banco (R1, R18)
1. O usuário clica em "Conectar". O backend cria um *connect token* na Pluggy e abre o widget Pluggy Connect com o conector **Meu Pluggy** (OAuth, uma vez por banco).
2. O widget devolve o `itemId`, e o backend grava `connections` para aquele `user_id`.
3. Contas de investimento são ignoradas (R1). A primeira sincronização daquela conexão roda no próximo ciclo do job, ou na hora via `finapp sync --connection <id>` disparado pelo app como execução do Cloud Run Job.

### Rodada de sincronização (`finapp-sync`, Scheduler 4x/dia: 06h, 11h, 16h, 21h, America/Sao_Paulo)
Para cada usuário, em transação própria com `app.user_id`, e para cada conexão:
1. `GET item`. Se o status for de erro de login/consentimento → R5 (marca, avisa uma vez). Pula (barato) só se já houve sucesso, não há episódio de erro aberto e a data do item é conhecida e igual à `provider_updated_at` gravada no último sucesso; na dúvida, importa.
2. Busca contas, transações (primeira vez: 12 meses; depois: desde `last_success_at − 10 dias` de sobreposição), faturas e empréstimos.
3. Upsert em `raw_records` e normalização → upsert em `accounts`/`transactions`/`bills`/`loans` (chave = id do provedor). Transações que sumiram do provedor ganham `removed_at` (estorno, R4).
4. Regras puras em ordem: `merchant` → `installments` (competência) → `internal` (pares) → `categorize` → `recurring` (sugestões).
5. `notify/alerts`: limiares de orçamento do mês corrente e erros de conexão → e-mails não repetidos.
6. Atualiza `last_success_at`. Uma falha numa conexão **não** interrompe as demais (log + `last_error`).

Depois das conexões, uma vez por usuário: (a) cria as categorias padrão que faltam e tira de `Outros` o que agora tem categoria própria (A-T33), num savepoint: uma falha aqui é registrada como evento, sem dados, e não interrompe a rodada; (b) refaz as marcas internas (A-T13i), se alguma conexão foi importada ou se (a) moveu algo.

A rodada é **idempotente**: repetir não muda o resultado. A categorização de um usuário (rodada, correção manual com reaplicação e junção) é serializada por uma trava transacional por usuário (`categories.lock_categorization`; a junção de categorias também a toma), tomada antes de qualquer leitura de regras, mapas ou chaves de compra. Edições do usuário (`category_source='user'` ou `'installment'`, `internal_source='user'`) nunca são sobrescritas por uma decisão automática da rodada. Única exceção (R9): sempre que uma transação entra, sai ou troca de compra parcelada (inclusive a efetivação que perde ou muda a chave, a que muda só o número da parcela dentro da mesma chave, a remoção e a reativação: qualquer mudança de `purchase_key`, `installment_no` ou `removed_at`), a rodada chama, se ela saiu de uma chave, `purchases.detach_from_purchase` (uma `user` volta à própria escolha guardada; uma `installment` fica sem categoria) e, só depois de gravar o lote inteiro da conta (a ordem do lote não muda o resultado), `purchases.reconcile_purchase` uma vez para cada chave afetada (nova e anterior), sobre o grupo final, sem consultar antes as origens; só parcelas **ativas** participam; se houver parcela `user`, ele aplica a todas as parcelas a última edição direta do usuário (maior `user_category_seq`), com as parcelas travadas antes da leitura: as `user` continuam `user` (contam no M1 só as editadas diretamente) e as demais ficam `installment` (fora do M1). Se a chave for ambígua (duas compras distintas com a mesma chave estimada: duas linhas, ativas ou estornadas, com a mesma chave e o mesmo número de parcela) ou não restar parcela `user` ativa, nada se propaga: cada `user` volta à sua escolha guardada e as herdadas voltam à categoria e à origem automáticas anteriores à herança (guardadas na 0005) ou, sem elas, ficam sem categoria e são decididas de novo na mesma rodada; as liberadas com competência no mês corrente ou depois recebem a regra vigente (o intervalo do `reapply`), e as de meses fechados mantêm a classificação restaurada.

### Requisição web
IAP → `auth.py` valida o JWT → `users` por e-mail → `with db.user_session(user.id)` (`BEGIN; SET LOCAL app.user_id = …`) → repositório → template.

## Regras de negócio (puras)

### Normalização de estabelecimento (`merchant_norm`)
Maiúsculas, sem acento, remove prefixos de adquirente/carteira (`PAG*`, `MP*`, `PG *`, `IFD*`, `PIX `, `EC *`…, lista em `config/merchant_prefixes.yaml`), remove sufixo de parcela (`PARC 03/12`, `3/12`), datas, números com ≥ 4 dígitos e espaços repetidos. Exemplo: `"PAG*JoaoRestaurante 03/12"` → `"JOAORESTAURANTE"`.

### Categoria (ADR-05)
Ordem: (1) `category_source` `user` (manual) ou `installment` (herdada de outra parcela) → mantém; (2) regra do usuário por `merchant_norm` exato; (3) `provider_category_map` do usuário, depois o global; (4) `Outros`. Corrigir uma transação cria/atualiza a regra (`merchant_norm` → categoria) e reaplica a regra às transações **futuras e às não editadas do mês corrente**. Parcelas da mesma compra (`purchase_key`) recebem a mesma categoria (R9).
- `Outros` fica para o que o banco não classificou e para as poucas categorias sem equivalente (A-T33). Pix, TED, DOC e as demais transferências vão para "Pix e transferências"; boleto, para "Boletos"; empréstimo e financiamento sem destino mais específico, para "Financiamentos"; serviços em geral e seguros sem destino mais específico, para "Serviços".
- Categoria padrão nova: `ensure_defaults` cria, para quem já tem as padrão, só as **chaves** que faltam (a renomeada, arquivada ou juntada tem a sua chave e não volta). A rodada então move, em qualquer mês, as transações com origem `map` que estão na própria categoria da chave `outros` e cuja categoria do provedor aponta agora para uma das chaves novas. É a única exceção a "a categoria de mês fechado não muda": corrige uma classificação do app, não uma escolha do usuário. Origens `user`, `installment`, `rule` e `default`, e a categoria do provedor que está no mapa do usuário, ficam como estão.

### Movimentação interna (ADR-06)
- **Pagamento de fatura:** saída da conta corrente do mesmo usuário com |valor| = `total_amount` de uma fatura de cartão do usuário (tolerância R$ 0,00) e data entre `due_date − 10` e `due_date + 3` dias; **ou** categoria do provedor do tipo "pagamento de cartão". Pagamento parcial: casa com a fatura pelo intervalo de datas + categoria do provedor.
- **Transferência:** saída numa conta do usuário e entrada de mesmo |valor| noutra conta do **mesmo** usuário, em até 3 dias, ainda sem par → `internal_pair_id`.
- **Transferência para si mesmo:** transação de conta corrente, saída ou entrada, com categoria do provedor "Same person transfer" (e as variantes Cash, PIX e TED) → `transfer`, com `internal_pair_id` nulo se a outra ponta não foi achada (A-T33). O pagamento de fatura e o par vêm antes. Como as demais marcas automáticas, vale para todo o histórico e independe da categoria, mesmo a corrigida à mão.
- O lado do cartão (crédito de "pagamento recebido") também é marcado como interno.
- Desfazer (`internal_source='user'`, `internal_kind=null`) nunca é remarcado.

### Parcelas e competência (ADR-07)
- Cartão: `competence_month` = mês da fatura (`bill_id` → `due_date`). Se a fatura ainda não existir, usa a data de fechamento prevista do cartão.
- Conta corrente: mês da `date`.
- A competência serve à conciliação (relatório, M2, NF10) e às parcelas. As telas Início e Gastos usam a `date` do lançamento (a da compra; numa parcela, a da própria parcela; decisão do dono, 2026-12-23): pela competência, o mês corrente somava a fatura que vence nele com as compras ainda sem fatura. Risco: se o banco mandar em `date` a data original em todas as parcelas, elas se juntam no mês da compra; a A-T8 confere e, nesse caso, a tela passa a estimar a data da parcela.
- A reaplicação de uma correção (R7) continua a cortar por competência, do mês corrente em diante. Assim, corrigir em dezembro também muda, na tela de novembro, a compra do mesmo estabelecimento que está na fatura de dezembro; as compras de faturas já vencidas não mudam.
- `purchase_key` = hash(`account_id`, `merchant_norm`, valor da parcela, `installment_total`, data da 1ª parcela estimada com o dia limitado a 28), para agrupar as parcelas de uma compra mesmo quando o lançamento cai no fim de um mês curto. Sem identificador do provedor, o histórico pode ser indistinguível: parcelas com a mesma chave e números diferentes são tratadas como uma compra só; com o mesmo número, a chave é ambígua (ver "Rodada de sincronização"). A A-T8 confere se a Pluggy traz a data original da compra em cada parcela, o que tornaria a estimativa desnecessária.
- Parcelas futuras (R12): o provedor costuma trazer só as parcelas já lançadas. As futuras são **projetadas** a partir de `installment_no`/`installment_total` e não são gravadas como transações.

### Parcelas a pagar e próxima fatura (A-T34; R12, R14)
Pelo Open Finance, o `balance` do cartão é o **limite usado** (docs da Pluggy, "Accounts"), que inclui parcelas ainda não faturadas; e as parcelas futuras podem vir como lançamentos `PENDING` ("Transactions"). Por isso as regras valem com ou sem elas na lista.
- **Faturas usáveis:** o calendário só usa faturas com `due_date`; o valor exige também `total_amount`. A provisória (sem `due_date`) conta como se o lançamento não tivesse fatura; a que tem vencimento e não tem total entra no calendário e tem o valor estimado.
- **Fatura paga:** o crédito não diz de qual fatura é, então a regra é conservadora: na dúvida, a fatura continua em aberto. A fila é a última fatura já vencida e as que vencem em ou depois de hoje, em ordem de vencimento. Os créditos `bill_payment` do cartão ativos e efetivados (`posted`), com data desde o fechamento da primeira da fila (sem a data, 10 dias antes do vencimento dela) até hoje, abatem a fila nessa ordem; assim, o pagamento atrasado da anterior não quita a próxima. Uma fatura sem `total_amount` fica em aberto e encerra o abatimento: o crédito que sobrar não passa para as seguintes. Paga é a que fica sem resto. Só vale o crédito no cartão: enquanto só o débito da conta corrente apareceu, o `balance` do cartão também não o reflete, e o saldo líquido já conta os dois (risco aceito, dura até a próxima atualização do banco).
- **Mês da próxima fatura** (`proxima`): o da primeira fatura listada com `due_date >= hoje` que não está paga. Se todas estão pagas, o mês seguinte ao da última delas. Sem nenhuma, repete o dia de vencimento da última fatura listada (o próximo em ou depois de hoje); sem fatura alguma, o mês seguinte ao de hoje.
- **Mês de um lançamento sem fatura** (`aberta`): o mês seguinte ao da última fatura listada que vence em ou depois de hoje; sem ela, `proxima`.
- **Agrupar em compras:** só para esta conta, a `purchase_key` não basta: ela muda se o banco repete a data da compra em todas as parcelas ou põe a diferença do arredondamento numa parcela só. São da mesma compra os lançamentos do mesmo cartão, `merchant_norm` e total de parcelas, com números de parcela diferentes, valores que diferem em até 1 centavo por parcela e, além disso, a mesma data **ou** o mesmo mês estimado da 1ª parcela (`date` − (número − 1) meses). Número repetido é outra compra, então duas compras iguais contam duas vezes. Risco aceito: duas compras iguais feitas em meses diferentes e lançadas com a mesma data viram uma.
- **Calendário da compra:** cada compra tem uma âncora: a parcela de maior número já em fatura (mês do vencimento) ou, sem nenhuma, a de menor número sem fatura (mês `aberta`). O valor projetado de toda parcela é o da âncora, então não depende de as outras estarem na lista (a diferença de centavos é aceita). A parcela `k` cai em âncora + (`k` − número da âncora) meses. A `date` do lançamento não entra na conta, porque há bancos que repetem a data da compra em todas as parcelas.
- **A pagar:** as parcelas com mês >= `proxima`. Uma compra já faturada cuja âncora cai antes do mês anterior a `proxima` é ignorada, haja ou não parcelas futuras na lista: a seguinte já deveria estar numa fatura (cancelada, antecipada ou incompleta).
- **Valor da próxima fatura**, com `dívida` = `max(balance, 0)`: (a) se a fatura `proxima` está listada com total, `min(resto dela, dívida)`; (b) senão, a estimativa `dívida` − parcelas a pagar com mês depois de `proxima`, marcada como estimada; se essas parcelas passam da dívida, o banco não as inclui no `balance`, e a fatura é a dívida inteira.
- **Sobra depois da fatura** = contas correntes + saldos credores de cartão (`max(−balance, 0)`) − próximas faturas. **Faturas seguintes** = soma, por cartão, de `dívida` − próxima fatura; inclui compras à vista da fatura aberta, então não é só parcela. Sobra − faturas seguintes − financiamentos = saldo líquido (R14), sempre.

### Orçamento e alertas
Gasto do mês por categoria = soma de `amount < 0` com `internal_kind is null`, `removed_at is null`, data da compra no mês (como em Gastos, R13). Os alertas usam `dedupe_key = '<categoria>:<AAAA-MM>'` para 80% e 100%.

### Previsão do mês (R17)
Saldo atual das contas correntes − recorrentes confirmados ainda não ocorridos no mês − faturas com vencimento até o fim do mês ainda não pagas − parcela do financiamento se vencer no mês. O resultado mostra os itens que compõem a conta.

## Front-end (ADR-08)
Jinja2 + HTMX, com CSS *classless* responsivo (Pico.css, servido localmente, sem CDN). Os gráficos são SVG gerado no servidor, sem JS. Sem `innerHTML` com dado do usuário: o escape do Jinja fica ligado e a CSP é estrita. Telas: **Início** (o que sobra depois da fatura, saldo líquido e contas), **Gastos** (mês, categorias, transações, corrigir), **Parcelas** (por mês e por compra), **Conexões**, **Categorias** e o relatório do mês (`/relatorio`). Previstas: **Orçamento** e **Futuro** (financiamento, recorrentes, previsão), na E2; **Casa** e **Conta** (exportar/excluir), na E3.

### Visual (escolhido pelo dono em 2026-12-23, opção D)
Azul quase preto com ciano, da mesma família do site de roadmap do dono, sem copiá-lo. Números em fonte monoespaçada do sistema (sem fonte baixada). As cores ficam em variáveis no `app.css`, que redefine as do Pico; nenhuma cor fixa nos templates. Dívida e erro em coral, sempre com sinal ou texto junto (nunca só a cor).

- **Temas:** escuro (padrão) e claro. O botão do cabeçalho troca e guarda a escolha em `localStorage` (`tema`), só no aparelho. O `tema.js` roda antes da pintura, para a página não piscar. Sem JS, vale o escuro e o botão não aparece.
- **Botões:** do tamanho do texto e arredondados, nunca blocos da largura da tela.
- **CSP:** sem `style=` nem `<style>`: larguras de barra vêm de `<progress>` ou de atributos do SVG.

## Qualidade e testes (gates)
| Gate | Como |
|---|---|
| Lint/format/tipos | `ruff check`, `ruff format --check`, `mypy --strict` (como no job-agent) |
| Unitários | `pytest` com cobertura **≥ 95% em `rules/`** (pura) e ≥ 80% no total |
| Isolamento (R19/NF17) | Testes de integração contra **Postgres 16 em container no CI** com as migrações aplicadas: dois usuários + grupo; para **cada tabela**, verificar que `finapp_app` com `app.user_id = A` não lê/escreve linhas de B e que, sem `app.user_id`, não lê nada. Uma tabela nova sem teste faz o CI falhar (o teste lista as tabelas do schema) |
| Contrato do provider (G2) | Fixtures JSON fictícias no formato da Pluggy → `providers/pluggy.py` converte → modelos neutros. Nunca com dados reais |
| Conciliação (NF10) | Teste com fixture de fatura: soma dos lançamentos = `total_amount` |
| Sem dados pessoais | Mesmo passo do job-agent (`git ls-files` + regex), mais a proibição de `*.json` fora de `tests/fixtures/` e `config/` |
| Dependências | `pip-audit` |
| Terraform | `fmt -check`, `validate`, plan em PR (resumo sem valores, como no roadmap-site) |

## Observabilidade
- Logs estruturados JSON no Cloud Logging, **sem** valores, descrições de transação, e-mails ou ids do provedor (regra de quem chama: mensagem fixa, sem dado; o filtro de log, com teste, confere os caracteres da mensagem e as chaves e os valores de `extra`, mas não reconhece um dado escrito na mensagem, então não garante isso sozinho).
- `sync_runs` com contagens. A tela **Conexões** mostra a última sincronização por conexão (R3/R5).
- Alerta do Cloud Monitoring (grátis) para falha do job `finapp-sync` ou nenhuma execução com sucesso em 26 h → e-mail ao dono.

## Segurança e governança
- **Projeto GCP dedicado** `finapp-*` (ADR-01), com budget de R$ 6 por mês (cerca de US$ 1; a conta de faturamento é em BRL) e alerta.
- **Acesso:** IAP com OAuth client próprio (criado à mão, como em JA-ADR-0022), público *External* em modo de teste com os convidados como *test users*, e `roles/iap.httpsResourceAccessor` por e-mail convidado. O app também valida o JWT e confere `users`.
- **Segredos** no Secret Manager, montados em runtime: `pluggy-client-id`, `pluggy-client-secret`, `db-url-app`, `db-url-sync`, `db-url-migrator`, `db-url-backup`, `resend-api-key`. O Terraform cria só os containers; os valores são colocados pelo dono à mão (JA-ADR-0017). **Agentes nunca recebem esses valores.**
- **CI/CD sem chave:** WIF preso ao repositório e à `main` (deploy/apply). Os PRs só rodam testes, com Postgres local e dados fictícios.
- **Banco:** TLS obrigatório, RLS forçado, `finapp_app` sem BYPASSRLS, Data API do Supabase desligada, `anon`/`authenticated` sem grants.
- **LGPD mínima (R21; E3, ainda não existe):** termo de consentimento na primeira entrada (versão gravada em `users.consent_at`). `finapp user export` e uma tela de exportação (CSV). A exclusão apaga as linhas do usuário em cascata e revoga as conexões na Pluggy (`DELETE item`).

## Estimativa de custo (30 dias, até 10 usuários)
| Item | Uso | Custo |
|---|---|---|
| Cloud Run service | Algumas centenas de requisições/dia, escala a zero | Free tier |
| Cloud Run Jobs | 4 execuções/dia × ~1 min + migrações + backup semanal | Free tier |
| Cloud Scheduler | 2 jobs (sync e backup) | Free (3 jobs grátis) |
| Secret Manager | 7 segredos, poucos acessos | ~US$ 0 |
| Artifact Registry | 1 imagem (< 0,5 GB) | Free tier |
| Supabase | < 50 MB de dados | Free (projeto mantido ativo pelo job diário) |
| Resend | < 100 e-mails/mês | Free |
| **Total** | | **≈ US$ 0**, com alerta em R$ 6 (cerca de US$ 1) |

## ADRs

### ADR-01: Hospedagem em Cloud Run atrás do IAP, num projeto GCP dedicado
- **Contexto:** o app é web responsivo, com 5–10 usuários, 2FA e custo ≈ 0. O dono já opera esse padrão no job-agent (JA-ADR-0022).
- **Opções:** Vercel + Supabase Auth; Cloud Run + IAP; Cloud Run + login próprio.
- **Decisão:** Cloud Run (`min=0`, `max=1`, billing por requisição, `us-east1`) atrás do IAP, sem load balancer, num **projeto GCP novo** só para o app.
- **Consequências:** não há senhas no app e o 2FA é o do Google (exigido do dono, recomendado aos convidados). Todo convidado precisa de conta Google e de cadastro manual como *test user* no IAP e na tabela `users`. Há cold start de alguns segundos e um bootstrap manual (OAuth client) por projeto.

### ADR-02: Supabase Postgres com RLS via `app.user_id`
- **Contexto:** dados financeiros de várias pessoas, com isolamento exigido no nível dos dados (NF17). O login é do IAP, não do Supabase Auth.
- **Opções:** SQLite no GCS (JA-ADR-0023), com isolamento só no código; Supabase com RLS por `auth.uid()`; Supabase com RLS por variável de sessão.
- **Decisão:** Supabase Postgres (free tier, região `us-east-1`). O app conecta pelo pooler em modo *transaction*, com o papel `finapp_app` (`NOBYPASSRLS`). Toda transação faz `SET LOCAL app.user_id`. RLS é habilitado **e forçado** em todas as tabelas de usuário. A Data API fica desligada e `anon`/`authenticated` ficam sem grants.
- **Consequências:** isolamento garantido pelo banco, mesmo com bug no código. Um teste de isolamento por tabela vira gate. Um fornecedor a mais (credencial no Secret Manager). Risco de pausa por inatividade, mitigado pelo job 4x/dia. `SET LOCAL` exige que todo acesso passe por `db.user_session()`, e um teste de arquitetura proíbe conexão crua fora de `db/`.

### ADR-03: Conector de dados atrás de `DataProvider`; Meu Pluggy com cadência diária
- **Contexto:** D5 (provedor trocável). O Meu Pluggy atualiza 1x/dia e o item proxy não aceita atualização manual.
- **Decisão:** a interface `DataProvider` usa modelos neutros. `PluggyProvider` é o único a usar HTTP com a Pluggy e `FakeProvider` usa fixtures. O app não tem "atualizar agora" (R3 revisado).
- **Consequências:** trocar de provedor = novo adapter + testes de contrato. Os alertas chegam no dia seguinte ao gasto.

### ADR-04: Sincronização por Cloud Run Job + Scheduler, idempotente, em camadas raw → normalizada
- **Contexto:** a sincronização precisa rodar sem o PC ligado e sem sobrescrever edições.
- **Opções:** GitHub Actions cron; Cloud Run Job + Scheduler (JA-ADR-0016); endpoint chamado por cron.
- **Decisão:** um Cloud Run Job `finapp-sync`, disparado 4x/dia pelo Scheduler, sem retry da plataforma (a próxima rodada é o retry). Grava o JSON bruto em `raw_records` e normaliza com upsert por id do provedor. As edições do usuário ficam em colunas próprias (`*_source='user'`).
- **Consequências:** reprocessar = rodar de novo. Uma conexão com falha não bloqueia as outras. A imagem é a mesma do web (CI faz o deploy, o Terraform ignora a imagem, como em JA-ADR-0016).

### ADR-05: Categorização = mapa da categoria Pluggy + regras aprendidas por estabelecimento
- **Contexto:** a meta é ≤ 10% de correção manual (M1), sem custo de LLM e com comportamento testável.
- **Opções:** só regras próprias; mapa Pluggy + regras; adicionar um LLM gratuito como reserva.
- **Decisão:** prioridade manual > regra por `merchant_norm` > mapa Pluggy (usuário > global) > `Outros`. Cada correção vira regra.
- **Consequências:** é determinístico e grátis. A qualidade depende da normalização. Se M1 falhar depois de 2 meses, reavaliar com um LLM (nova ADR).

### ADR-06: Movimentações internas por casamento de valor e data
- **Decisão:** as regras estão descritas em "Regras de negócio": fatura por valor exato e janela do vencimento (ou categoria do provedor); transferência com valor exato, contas do mesmo usuário e até 3 dias, ou categoria do provedor "Same person transfer*", mesmo sem a outra conta conectada (decisão do dono, 2026-12-23). Desfazer é definitivo.
- **Consequências:** pagamento de fatura com valor diferente do total (parcial ou rotativo) depende da categoria do provedor. Se o banco errar e chamar de "Same person" um envio a outra pessoa, o gasto some do total até o usuário o desfazer em "Revisar internas". Os casos sem par aparecem num filtro "possível movimentação interna" para revisão.

### ADR-07: Competência = mês da fatura; parcelas futuras projetadas, não gravadas
- **Consequências:** o relatório do mês bate com a fatura (M2); a tela de gastos usa a data do lançamento (R13). As parcelas futuras são uma projeção e mudam se a compra for estornada.

### ADR-08: Front com Jinja2 + HTMX, sem SPA
- **Contexto:** uma linguagem só, um deploy só, e o padrão do roadmap-site.
- **Consequências:** UI menos rica que um SPA. JS mínimo, servido localmente, com CSP estrita.

### ADR-09: E-mail via Resend, sem repetição
- **Decisão:** um único módulo de envio. `alert_log` com chave única impede a repetição. O remetente usa um domínio verificado ou o domínio de teste do Resend no piloto.
- **Consequências:** é mais uma conta externa (chave no Secret Manager). O limite de 100/dia é folgado.

### ADR-10: Sem chaves e sem segredos ao alcance dos agentes
- **Decisão:** WIF para CI (deploy/apply só da `main`, com aprovação do dono no environment `prod`), Secret Manager para valores, e o Terraform só cria containers de segredo. Desenvolvimento e testes usam `FakeProvider` + Postgres local.
- **Consequências:** a fábrica consegue construir e testar tudo sem nenhum segredo. O bootstrap é feito pela sessão principal com o dono aprovando cada comando (exceção FF2-7 da fábrica); os valores dos segredos são digitados pelo dono no próprio terminal.

### ADR-11: Região `us-east1` (GCP) + `us-east-1` (Supabase)
- **Contexto:** o app e o banco precisam ficar perto um do outro, e as tarifas da região precisam ser as de free tier mais baratas.
- **Consequências:** cada requisição do Brasil leva ~120–150 ms a mais, aceitável. Os dados ficam nos EUA, o que vai declarado no termo de consentimento (R21).

### ADR-12: Migrações em SQL puro, aplicadas por um Cloud Run Job no deploy
- **Decisão:** os arquivos `db/migrations/NNNN_*.sql` são aplicados em ordem por `finapp migrate` (tabela `schema_migrations`). O `deploy.yml` executa o job `finapp-migrate` antes de atualizar web e sync. No CI, o mesmo comando roda contra o Postgres do container.
- **Consequências:** sem ORM de migração e com schema legível para revisão. Uma migração destrutiva exige uma tarefa `strong` e aprovação do dono.

## Riscos

| # | Risco | Mitigação | Dono |
|---|---|---|---|
| RK1 | A Pluggy não permite que terceiros autorizem o próprio Meu Pluggy no app do dono (Q3) | Perguntar antes da E3. Plano B: E3 com import OFX/CSV para convidados | Dono |
| RK2 | Formato real da Pluggy diferente das fixtures (parcelas, `billId`, sinais de valor) | O dono roda `finapp dump-shape --item <id>` localmente, que exporta **só a estrutura** (chaves e tipos, sem valores) e alimenta as fixtures | Dono + tarefa T de contrato |
| RK3 | O free tier do Supabase muda ou pausa o projeto | Job 4x/dia, backup semanal (`pg_dump` pelo job para um bucket GCS) | Fábrica (tarefa) |
| RK4 | Bug de RLS expõe dados entre usuários | RLS forçado + teste por tabela como gate + revisão `strong` de toda migração | Fábrica + dono |
| RK5 | Convidados sem 2FA na conta Google | Pedir 2FA no convite. O dono é obrigado a ter | Dono |
| RK6 | Detecção de movimentação interna falha (pagamento parcial, Pix para si mesmo noutro banco não conectado) | Filtro de revisão + desfazer. Medir no fechamento do mês (M2) | Fábrica |
| RK7 | IAP em modo de teste exige reconsentimento periódico dos convidados | Aceitável para ≤ 10 usuários. Reavaliar se incomodar | Dono |
| RK8 | Custo inesperado no GCP | Budget com alerta em R$ 6 (cerca de US$ 1), `max_instance_count=1` | Dono |
