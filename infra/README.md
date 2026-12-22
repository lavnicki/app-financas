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
- Bucket do state (`prevent_destroy`, versionado, 10 versões antigas).
- Artifact Registry `finapp` (uma imagem para o web e os jobs).
- Secrets, **só os containers**: `pluggy-client-id`, `pluggy-client-secret`, `db-url-app`,
  `db-url-sync`, `db-url-migrator`, `resend-api-key`. Os valores são colocados pelo dono, no
  próprio terminal (`gcloud secrets versions add <id> --data-file=-`); agentes nunca os recebem.
- Service accounts: `finapp-web`, `finapp-sync`, `finapp-migrate`, `scheduler-invoker`,
  `ci-deployer`, `tf-plan`, `tf-apply`. Os grants chegam na A-T23b.
- Workload Identity Federation para o GitHub Actions, presa aos ids numéricos do repositório e do
  dono. Apply e deploy só de jobs no environment `prod` (aprovação do dono); plan de qualquer job do
  repositório (PRs do próprio repositório).

## Variáveis

Veja `terraform.tfvars.example`. O `terraform.tfvars` real nunca é versionado: localmente fica só na
máquina do dono; no CI os valores vêm de secrets do GitHub (`TF_VAR_*`).

## Bootstrap (A-T25, feito pelo dono)

1. Criar o projeto dedicado e vincular o billing.
2. No GitHub, criar o environment `prod` com revisor obrigatório (o dono) e *deployment branches*
   restritas a `main`. O provider do WIF também recusa tokens do `prod` com `ref` diferente de
   `refs/heads/main` (defesa em profundidade, ADR-10).
3. Primeiro apply com state local e a conta do dono: comentar o bloco `backend "gcs"`,
   `terraform init`, `terraform apply`.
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
