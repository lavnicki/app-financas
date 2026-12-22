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
- IAM (`iam.tf`): `tf-plan` só leitura (+ lock no state); `tf-apply` admin só dos serviços deste
  root (sem Owner/Editor); `ci-deployer` empurra a imagem, faz deploy e age como as SAs de runtime.
  Cada SA de runtime lê só os seus secrets (`secret_readers`): web `db-url-app` + Pluggy (token do
  Connect); sync `db-url-sync` + Pluggy + `resend-api-key`; migrate só `db-url-migrator`.

- Cloud Run (`run.tf`): `finapp-web` com IAP direto no serviço (sem load balancer), `min=0`,
  `max=1`, `cpu_idle`; jobs `finapp-sync` e `finapp-migrate` sem retry. Os três com
  `FINAPP_ENV=prod` explícito (#133) e os secrets como variáveis de ambiente. A imagem e o tráfego
  são do CI (A-T24); o Terraform os ignora. `iap_members` → `roles/iap.httpsResourceAccessor`; o
  `ci-deployer` também passa no IAP, só para o smoke test de `/healthz` e `/readyz`.
- Scheduler (`scheduler.tf`): `finapp-sync` às 06h, 11h, 16h e 21h (`America/Sao_Paulo`).

## Variáveis

Veja `terraform.tfvars.example`. O `terraform.tfvars` real nunca é versionado: localmente fica só na
máquina do dono; no CI os valores vêm de secrets do GitHub (`TF_VAR_*`).

## Bootstrap (A-T25, feito pelo dono)

1. Criar o projeto dedicado e vincular o billing.
2. No GitHub, criar o environment `prod` com revisor obrigatório (o dono) e *deployment branches*
   restritas a `main`. O provider do WIF também recusa tokens do `prod` com `ref` diferente de
   `refs/heads/main` (defesa em profundidade, ADR-10).
3. Primeiro apply com state local e a conta do dono: comentar o bloco `backend "gcs"`,
   `terraform init` e `terraform apply` só da base (`-target` em `google_project_service.this`,
   `google_storage_bucket.tfstate`, `google_secret_manager_secret.this`,
   `google_service_account.this` e `google_iam_workload_identity_pool_provider.github`).
   Criar o service agent do IAP: `gcloud beta services identity create --service=iap.googleapis.com`.
   O dono grava os valores dos secrets; só então o `terraform apply` completo (o Cloud Run recusa
   uma revisão cujo secret não tem versão).
4. Restaurar o bloco e migrar o state para o bucket criado:
   `terraform init -migrate-state -backend-config="bucket=<state-bucket>"`.
5. Daí em diante, plan no PR e apply na `main` pelo `infra.yml` (A-T23c).

## Verificação local (sem credenciais)

```
docker run --rm -v "$PWD/infra:/w" -w /w hashicorp/terraform:1.9.8 fmt -check -recursive
docker run --rm -v "$PWD/infra:/w" -w /w --entrypoint sh hashicorp/terraform:1.9.8 \
  -c "terraform init -backend=false -input=false >/dev/null && terraform validate"
```

O CI roda o mesmo no job `terraform`.
