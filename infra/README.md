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
  `db-url-sync`, `db-url-migrator`, `resend-api-key`. Os valores são colocados pelo dono, no
  próprio terminal (`gcloud secrets versions add <id> --data-file=-`); agentes nunca os recebem.
- Service accounts: `finapp-web`, `finapp-sync`, `finapp-migrate`, `scheduler-invoker`,
  `ci-deployer`, `tf-plan`, `tf-apply`.
- Workload Identity Federation para o GitHub Actions, presa aos ids numéricos do repositório e do
  dono. Apply e deploy só de jobs no environment `prod` (aprovação do dono); plan de qualquer job do
  repositório (PRs do próprio repositório).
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
- Scheduler (`scheduler.tf`): `finapp-sync` às 06h, 11h, 16h e 21h (`America/Sao_Paulo`).
- Monitoring (`monitoring.tf`, NF21): canal de e-mail do dono (`alert_email`) e um alerta, com uma
  condição só (o Cloud Monitoring cobra por condição; conferir a tabela de preços vigente, NF23):
  execução do `finapp-sync` com falha na última hora **ou** nenhuma com sucesso em 26 h.
- Budget (`budget.tf`, NF23): US$ 1/mês só deste projeto (a conta de faturamento precisa ser em USD),
  com e-mail em 50%, 90%, 100% e na previsão de 100%. Veja "Budget" abaixo.

## Variáveis

Veja `terraform.tfvars.example`. O `terraform.tfvars` real nunca é versionado: localmente fica só na
máquina do dono; no CI os valores vêm de variáveis e secrets do GitHub (os secrets passados como
`TF_VAR_*` só aos passos do Terraform no `infra.yml`):

| Variável do repositório (não é segredo) | Uso |
|---|---|
| `GCP_WIF_PROVIDER` | output `workload_identity_provider`; enquanto não existe, `plan` e `apply` são pulados |
| `TF_PLAN_SA`, `TF_APPLY_SA` | e-mails das SAs `tf-plan` e `tf-apply` (output `service_accounts`) |

| Secret do repositório | Uso |
|---|---|
| `GCP_PROJECT_ID`, `TF_STATE_BUCKET` | `project_id`; `state_bucket_name` e o bucket do backend |
| `TF_IAP_MEMBERS` | `iap_members` em HCL/JSON, ex.: `["dono@exemplo.test"]` |
| `TF_ALERT_EMAIL` | `alert_email` |
| `TF_BILLING_ACCOUNT_ID` | `billing_account_id` (opcional; vazio = sem budget pelo Terraform) |

Ids do GitHub vêm do contexto do Actions. Tudo no repositório, não no environment (o plan usa).

## Bootstrap (A-T25, feito pelo dono)

1. Criar o projeto dedicado e vincular o billing.
2. No GitHub, criar o environment `prod` com revisor obrigatório (o dono) e *deployment branches*
   restritas a `main`. O provider do WIF também recusa tokens do `prod` com `ref` diferente de
   `refs/heads/main` (defesa em profundidade, ADR-10).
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
6. Criar os secrets do GitHub e, por último, as variáveis (tabelas acima). Até a variável
   `GCP_WIF_PROVIDER` existir, os jobs `plan` e `apply` do `infra.yml` são pulados (não falham);
   criá-la liga o workflow: daí em diante, plan no PR e apply na `main`.

`infra.yml`: em PR do próprio repositório, plan com o `tf-plan` e comentário com o resumo de
`scripts/plan_summary.py` (endereço e ação, nunca valores; chave de `for_each` com e-mail sai como
`<redacted>`); a saída do Terraform nunca é impressa. Na `main`, o `apply` espera a aprovação do
dono no environment `prod`, refaz o plan com o `tf-apply` e o aplica.

## Budget

O budget vive na conta de faturamento, fora dos papéis de projeto: o `tf-apply` não o cria só com
o bootstrap. **Padrão:** `TF_BILLING_ACCOUNT_ID` vazio (o recurso não é criado) e o dono o cria uma
vez: `gcloud billing budgets create --billing-account=<conta> --display-name=finapp
  --budget-amount=1USD --filter-projects=projects/<projeto> --threshold-rule=percent=0.5
  --threshold-rule=percent=0.9 --threshold-rule=percent=1.0
  --threshold-rule=percent=1.0,basis=forecasted-spend`. **Pelo Terraform:** o dono concede, na
conta, `roles/billing.costsManager` ao `tf-apply` e `roles/billing.viewer` ao `tf-plan` (valem para
todos os budgets da conta, por isso não é o padrão) e preenche `TF_BILLING_ACCOUNT_ID`.

## Verificação local (sem credenciais)

```
docker run --rm -v "$PWD/infra:/w" -w /w hashicorp/terraform:1.9.8 fmt -check -recursive
docker run --rm -v "$PWD/infra:/w" -w /w --entrypoint sh hashicorp/terraform:1.9.8 \
  -c "terraform init -backend=false -input=false >/dev/null && terraform validate"
```

O CI roda o mesmo no job `terraform`.
