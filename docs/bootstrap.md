# Bootstrap (A-T25)

Roteiro único do bootstrap, na ordem em que os passos dependem uns dos outros. Ele junta o
`infra/README.md` (Terraform), o `docs/deploy.md` (A-T24) e o `docs/backup.md` (A-T27). Este
arquivo **não guarda valores**: ids de projeto, e-mails, senhas, URLs e chaves ficam só na máquina e
no terminal do dono, no Secret Manager e nos secrets do GitHub. Marque cada passo ao concluir.

**Situação em 2026-12-24:** ambiente criado e app no ar desde 2026-12-23. Do 9.4, o dump foi gerado; falta
validar a restauração (#258). Para recriar o ambiente do zero, siga a lista inteira de novo.

Senhas e chaves são geradas e digitadas **pelo dono**, nunca por um agente (NF18). Elas nunca vão
para o SQL Editor do Supabase (que guarda o histórico), para o chat nem para arquivos versionados.

Pré-requisitos na máquina do dono: `gcloud` logado com a conta do dono, Terraform 1.9.8 (ou
`docker run hashicorp/terraform:1.9.8`), `psql` 17 e o venv do projeto (`pip install -e .`).

## 1. Google Cloud

- [x] 1.1 Criar o projeto dedicado e vincular o billing (`gcloud projects create`,
      `gcloud billing projects link`).
- [x] 1.2 Budget de R$ 6 (cerca de US$ 1, na moeda da conta): pelo padrão, `gcloud billing budgets create` com 50/90/100% e a
      previsão de 100% (`infra/README.md`, "Budget").
- [x] 1.3 OAuth client do IAP à mão no Google Auth Platform: público External, modo teste,
      *test users* = o dono (os convidados entram depois). Guardar o client id para o passo 6.

## 2. GitHub: environments

- [x] 2.1 Environment `prod`: revisor obrigatório (o dono) e *deployment branches* só `main`.
- [x] 2.2 Environment `plan`: revisor obrigatório (o dono). O plan de um PR roda a versão do PR
      com acesso ao state; só roda depois da sua aprovação.

## 3. Terraform: base com state local

Seguir o `infra/README.md`, "Bootstrap", passos 3 a 5:

- [x] 3.1 `terraform.tfvars` local (a partir do `terraform.tfvars.example`; nunca versionado).
- [x] 3.2 Comentar o `backend "gcs"`, `terraform init` e `terraform apply` só da base (os `-target`
      listados no README).
- [x] 3.3 Service agent do IAP: `gcloud beta services identity create --service=iap.googleapis.com`.
- [x] 3.4 Papéis de projeto do `tf-plan` e do `tf-apply`, pelo dono (lista no README, passo 4).
- [x] 3.5 Restaurar o `backend "gcs"` e `terraform init -migrate-state -backend-config="bucket=..."`.

## 4. Supabase e banco

- [x] 4.1 Projeto na região `us-east-1`. **Desligar a Data API.** Anotar o major do Postgres:
      se não for 17, ajustar o `PG_MAJOR` (`docs/backup.md`, "Versão do pg_dump").
- [x] 4.2 Conferir que o SHA da `main` a usar tem os jobs `quality` e `db` do CI verdes.
- [x] 4.3 No próprio terminal, com a URL do administrador (`postgres`) pelo **session pooler**
      (porta 5432 do pooler; a conexão direta do plano free é só IPv6) em `FINAPP_DB_URL` e a senha
      escolhida para o app em `FINAPP_APP_DB_PASSWORD`: `finapp migrate`. Isso cria os papéis
      (`finapp_app`, `finapp_migrator`, `finapp_sync`), as tabelas e o RLS.
- [x] 4.4 Senhas do `finapp_migrator` e do `finapp_sync` com `\password <papel>` no `psql`.
- [x] 4.5 Papel de backup: o SQL do `infra/README.md`, "Papel de backup", e `\password finapp_backup`.
- [x] 4.6 Montar as URLs pelo pooler: `db-url-app`, `db-url-sync` e `db-url-migrator` no modo
      transaction (6543); `db-url-backup` no session pooler (5432). Validar a conexão com a
      `db-url-migrator` antes do 1º deploy.

## 5. Pluggy e Resend

- [x] 5.1 Pluggy: conta, Development Application e conector MeuPluggy. O dono conecta os próprios
      bancos no meu.pluggy.ai (o app só lê pela Pluggy).
- [x] 5.2 Resend: conta e chave de API (domínio de teste no piloto).

## 6. Valores dos secrets

- [x] 6.1 No próprio terminal, um por vez: `gcloud secrets versions add <nome> --data-file=-`
      para `pluggy-client-id`, `pluggy-client-secret`, `db-url-app`, `db-url-sync`,
      `db-url-migrator`, `db-url-backup` e `resend-api-key`.
- [x] 6.2 `terraform apply` completo, ainda local (o Cloud Run recusa secret sem versão).

- [x] 6.3 Ligar o client OAuth (1.3) ao IAP do `finapp-web`. Sem isso o app responde 502 "Empty Google
      Account OAuth client ID(s)/secret(s)". O client precisa da redirect URI
      `https://iap.googleapis.com/v1/oauth/clientIds/<client id>:handleRedirect`. O dono envia
      `accessSettings.oauthSettings` (`clientId`, `clientSecret`) com `gcloud iap settings set
      <arquivo> --project=<projeto> --resource-type=cloud-run --region=us-east1
      --service=finapp-web` e apaga o arquivo. Conferir: abrir a URL redireciona ao login do Google.

## 7. GitHub: variáveis e secrets

Criar por último: a variável `GCP_WIF_PROVIDER` liga o `infra.yml` e o `deploy.yml`.

- [x] 7.1 Secrets nos environments `plan` e `prod`: `GCP_PROJECT_ID`, `TF_STATE_BUCKET`,
      `TF_IAP_MEMBERS` e `TF_ALERT_EMAIL`. `TF_BILLING_ACCOUNT_ID` só se o budget for pelo
      Terraform: no padrão, não criar (o GitHub não aceita secret vazio; ausente já vale vazio).
- [x] 7.2 Secret `IAP_CLIENT_ID` no environment `prod` (o client do passo 1.3).
- [x] 7.3 Variáveis do repositório: `TF_PLAN_SA`, `TF_APPLY_SA`, `CI_DEPLOYER_SA` (outputs
      `service_accounts`) e, por fim, `GCP_WIF_PROVIDER` (output `workload_identity_provider`).
- [x] 7.4 Rodar o `infra` por `workflow_dispatch` na `main` e aprovar no `prod`: o apply pelo
      GitHub deve terminar sem mudanças (confirma o WIF e os papéis do `tf-apply`).

## 8. Primeiro deploy e o dono como usuário

- [x] 8.1 Rodar o `deploy` por `workflow_dispatch` na `main` e aprovar no environment `prod`
      (migração, canário, smoke em `/health` e `/ready`, tráfego e jobs).
- [x] 8.2 O dono como usuário (A-T30), numa execução avulsa do job `finapp-migrate`, que já roda
      com a `db-url-migrator` (o entrypoint da imagem é `finapp`; `--args` troca o `migrate`
      só nesta execução): `gcloud run jobs execute finapp-migrate --region us-east1 --wait
      --args=user,invite,<e-mail do dono>,--owner`. Depois, o e-mail entra em `iap_members`
      (`TF_IAP_MEMBERS`) e nos *test users* do OAuth, como o comando lembra.

## 9. Verificação (critério de pronto da A-T25)

- [x] 9.1 Pelo celular, abrir o app, passar pelo IAP e ver a tela Início vazia.
- [x] 9.2 `/ready` responde 200: o smoke do `deploy` (8.1) já confere `/health` e `/ready` na
      revisão nova; para conferir depois, `curl` com o token de
      `gcloud auth print-identity-token --audiences=<client id do IAP>` (sem token, o IAP devolve
      302 ou 401).
- [x] 9.3 Executar o job `finapp-sync` uma vez: termina com sucesso, sem conexões.
- [ ] 9.4 Executar o job `finapp-backup` uma vez e conferir o dump no bucket. Validar a
      restauração no Supabase num projeto descartável (`docs/backup.md`, issue #258).
