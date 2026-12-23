# infra

Terraform do lado Google Cloud do finapp (ADR-01, ADR-04, ADR-10, ADR-11). Região `us-east1`.

A A-T23 foi dividida em três PRs para caber no limite de 400 linhas (G4):

| Parte | Arquivos |
|---|---|
| A-T23a | `versions`, `variables`, `apis`, `state`, `registry`, `secrets`, `service_accounts`, `wif`, `terraform.tfvars.example`, este README, job `terraform` do CI |
| A-T23b | `iam` (WIF → SAs, papéis do `tf-plan`/`tf-apply`, cada SA só com os seus secrets), `run` (`finapp-web` com IAP, jobs `finapp-sync` e `finapp-migrate`), `scheduler`, `outputs` |
| A-T23c | `monitoring`, `budget`, `scripts/plan_summary.py`, `.github/workflows/infra.yml` |

## O que este root cria

- APIs do projeto (nunca desligadas ao sair da lista).
- Bucket do state (`prevent_destroy`, versionado, a versão ativa e mais 10 arquivadas).
- Artifact Registry `finapp` (uma imagem para o web e os jobs).
- Secrets, **só os containers**: `pluggy-client-id`, `pluggy-client-secret`, `db-url-app`,
  `db-url-sync`, `db-url-migrator`, `db-url-backup`, `resend-api-key`. Os valores são colocados
  pelo dono, no próprio terminal (`gcloud secrets versions add <id> --data-file=-`); agentes nunca os recebem.
- Service accounts: `finapp-web`, `finapp-sync`, `finapp-migrate`, `finapp-backup`,
  `scheduler-invoker`, `ci-deployer`, `tf-plan`, `tf-apply`.
- Workload Identity Federation para o GitHub Actions, presa aos ids numéricos do repositório e do
  dono. Apply e deploy só de jobs no environment `prod`, plan só no environment `plan` (os dois com
  aprovação do dono).
- IAM (`iam.tf`): `tf-plan` lê o state e só grava/apaga o `.tflock`; `ci-deployer` empurra a
  imagem, faz deploy e age como as SAs de runtime; papel `finappSecretsAdmin` (secrets e o IAM
  deles, sem ler valores). Os papéis de projeto do `tf-plan`/`tf-apply` vêm do bootstrap (passo 4).
  Cada SA de runtime lê só os seus secrets (`secret_readers`): web `db-url-app` + Pluggy (token do
  Connect); sync `db-url-sync` + Pluggy + `resend-api-key`; migrate só `db-url-migrator`.
- Cloud Run (`run.tf`): `finapp-web` com IAP direto no serviço (sem load balancer), `min=0`,
  `max=1` (também no serviço, com canário), `cpu_idle`; jobs `finapp-sync` e `finapp-migrate` sem retry. Os três com
  `FINAPP_ENV=prod` explícito (#133) e os secrets como variáveis de ambiente. A imagem e o tráfego
  são do CI (A-T24); o Terraform os ignora. `iap_members` → `roles/iap.httpsResourceAccessor`; o
  `ci-deployer` também passa no IAP, só para o smoke test de `/healthz` e `/readyz`.
- Scheduler (`scheduler.tf`): `finapp-sync` às 06h, 11h, 16h e 21h e `finapp-backup` aos domingos
  às 03h (`America/Sao_Paulo`).
- Backup (RK3, `backups.tf` + job `finapp-backup`): `finapp backup` roda `pg_dump --format=custom`
  (schema `public`) e grava `AAAA-MM-DD.dump` no bucket `<projeto>-finapp-backups` (privado; a SA
  `finapp-backup` só cria objetos; dumps com mais de 57 dias são apagados: ficam 8 semanais, até 9 por um dia).
  A SA lê só `db-url-backup`. A imagem do job é atualizada pelo `deploy.yml` como as demais.
  Sem permissão de sobrescrever (proteção contra adulteração), uma segunda execução manual no mesmo
  dia falha com 403: apague o dump do dia antes, com a conta do dono. Nenhum alerta do Monitoring
  cobre o backup (NF23: custo por condição); confira as execuções do job no console.
- Monitoring (NF21): e-mail ao dono se o `finapp-sync` falhar ou não tiver sucesso em 26 h (uma
  condição só: o Monitoring cobra por condição, conferir os preços, NF23). Budget: veja abaixo.

## Variáveis

Veja `terraform.tfvars.example`. O `terraform.tfvars` real nunca é versionado: localmente fica só na
máquina do dono; no CI vêm de variáveis e secrets do GitHub (secrets como `TF_VAR_*`, só no plan):

| Variável do repositório (não é segredo) | Uso |
|---|---|
| `GCP_WIF_PROVIDER` | output `workload_identity_provider`; enquanto não existe, `plan` e `apply` são pulados |
| `TF_PLAN_SA`, `TF_APPLY_SA` | e-mails das SAs `tf-plan` e `tf-apply` (output `service_accounts`) |

| Secret (nos environments `plan` e `prod`) | Uso |
|---|---|
| `GCP_PROJECT_ID`, `TF_STATE_BUCKET` | `project_id`; `state_bucket_name` e o bucket do backend |
| `TF_IAP_MEMBERS` | `iap_members` em HCL/JSON, ex.: `["dono@exemplo.test"]` |
| `TF_ALERT_EMAIL` | `alert_email` |
| `TF_BILLING_ACCOUNT_ID` | `billing_account_id` (opcional; vazio = sem budget pelo Terraform) |

## Bootstrap (A-T25, feito pelo dono)

1. Criar o projeto dedicado e vincular o billing.
2. No GitHub, criar o environment `prod` com revisor obrigatório (o dono) e *deployment branches*
   restritas a `main`. O provider do WIF também recusa tokens do `prod` com `ref` diferente de
   `refs/heads/main` (defesa em profundidade, ADR-10). Criar também o environment `plan` com
   revisor obrigatório: o plan do PR roda a versão do PR com acesso ao state, só após aprovação.
3. Primeiro apply com state local e a conta do dono: comentar o bloco `backend "gcs"`,
   `terraform init` e `terraform apply` só da base (`-target` em `google_project_service.this`,
   `google_storage_bucket.tfstate`, `google_secret_manager_secret.this`,
   `google_service_account.this`, `google_project_iam_custom_role.secrets_admin` e
   `google_iam_workload_identity_pool_provider.github`). Criar o service agent do IAP:
   `gcloud beta services identity create --service=iap.googleapis.com`. Gravar os valores dos
   secrets; só então o `terraform apply` completo (o Cloud Run recusa secret sem versão).
4. Papéis de projeto, só pelo dono (`tf-apply` sem `projectIamAdmin` não concede papel de projeto,
   nem a si): `gcloud projects add-iam-policy-binding <projeto> --member=serviceAccount:<sa> --role=…`
   - `tf-plan`: `roles/viewer`, `roles/iam.securityReviewer`.
   - `tf-apply`: `roles/iam.serviceAccountAdmin`, `roles/iam.serviceAccountUser`,
     `roles/iam.workloadIdentityPoolAdmin`, `roles/iam.roleViewer`, `roles/browser`,
     `roles/serviceusage.serviceUsageAdmin`, `roles/storage.admin`,
     `roles/artifactregistry.admin`, `roles/run.admin`, `roles/cloudscheduler.admin`,
     `roles/iap.admin`, `roles/monitoring.alertPolicyEditor`,
     `roles/monitoring.notificationChannelEditor` e `projects/$P/roles/finappSecretsAdmin`. Sem Owner, Editor nem
     `roles/secretmanager.admin`. Mudar a lista ou o papel customizado é tarefa local do dono.
5. Restaurar o bloco e migrar o state para o bucket criado:
   `terraform init -migrate-state -backend-config="bucket=<state-bucket>"`.
6. Criar os secrets (o `db-url-backup` só depois do papel da seção abaixo) e, por último, as variáveis (tabelas acima): sem `GCP_WIF_PROVIDER`, `plan` e
   `apply` do `infra.yml` são pulados; criá-la liga o workflow (plan no PR, apply na `main`).

## Papel de backup (RK3, depois do bootstrap do banco)

Só depois da A-T25 (a `0000` cria `finapp_migrator` e as migrações criam as tabelas: o
`alter default privileges ... for role finapp_migrator` e os `grant select` precisam delas) e antes
de gravar o valor de `db-url-backup`. Pelo dono, no Supabase (a `finapp_migrator` não serve: com RLS
forçado o dono das tabelas também passa pelas policies e o dump sairia com 0 linhas). A senha nunca
vai no SQL editor (fica no histórico): crie o papel sem senha e defina-a com `\password
finapp_backup` no `psql`, como nos outros papéis.

```sql
create role finapp_backup login bypassrls;
grant usage on schema public to finapp_backup;
grant select on all tables in schema public to finapp_backup;
grant select on all sequences in schema public to finapp_backup;
alter default privileges for role finapp_migrator in schema public grant select on tables to finapp_backup;
alter default privileges for role finapp_migrator in schema public grant select on sequences to finapp_backup;
```

O papel só lê; o RLS do app não muda. O secret `db-url-backup` leva a URL desse papel pelo **session
pooler** do Supabase (porta 5432 do pooler): a conexão direta do plano free é só IPv6 e o Cloud Run
sai por IPv4; o transaction pooler (6543) não serve para o `pg_dump`. Para restaurar ou conferir um
dump, siga o `docs/backup.md` (migrate num banco vazio e depois só os dados), num banco descartável,
nunca no de produção.

## Budget

R$ 6/mês, cerca de US$ 1 (a conta de faturamento é em BRL; o budget usa a moeda da conta), e-mail em 50/90/100% e na previsão de 100%. Vive na conta de faturamento,
fora dos papéis do `tf-apply`. **Padrão:** `TF_BILLING_ACCOUNT_ID` vazio e o dono cria uma vez com
`gcloud billing budgets create --billing-project=<projeto>` (mesmos limiares, `--filter-projects=projects/<projeto>`). **Pelo
Terraform:** `roles/billing.costsManager` (`tf-apply`) e `roles/billing.viewer` (`tf-plan`) na conta.

## Verificação local (sem credenciais)

```
docker run --rm -v "$PWD/infra:/w" -w /w hashicorp/terraform:1.9.8 fmt -check -recursive
docker run --rm -v "$PWD/infra:/w" -w /w --entrypoint sh hashicorp/terraform:1.9.8 \
  -c "terraform init -backend=false -input=false >/dev/null && terraform validate"
```

O CI roda o mesmo no job `terraform`.
