# Deploy (ADR-12, F-ADR-05)

O workflow `.github/workflows/deploy.yml` roda depois do `ci` verde na `main` (`workflow_run`) ou
por `workflow_dispatch`, no environment `prod` (aprovação do dono). Sem
`vars.GCP_WIF_PROVIDER` ele é pulado, mas não remova a variável para suspender um deploy: o `infra.yml`
depende dela e também deixaria de rodar o plan e o apply. Para suspender, rejeite a execução no `prod`.

Cada merge na `main` abre um deploy à espera de aprovação, inclusive o que só muda documentação. O deploy
publica o SHA inteiro, então só rejeite se a diferença entre o SHA **em produção** e o candidato for só
documentação; um deploy anterior pode ter falhado ou sido cancelado, e a correção dele ainda não saiu.

## Passos

1. **Gate:** os jobs `quality` e `db` do CI precisam estar verdes **no mesmo SHA**; senão falha antes do build.
2. Build e push da imagem no Artifact Registry; a partir daqui tudo usa o **digest**.
3. `finapp-migrate` aponta para o digest e executa com `--wait`; falha = nada é implantado.
4. `finapp-web` é implantado com `--no-traffic --tag canary`.
5. Smoke test de `/health` e `/ready` na URL `canary`, com ID token da `ci-deployer`
   (audience = OAuth client do IAP, secret `IAP_CLIENT_ID`). Se falhar, o job sai com 1 e o tráfego
   **não** se move (a revisão canário fica sem tráfego).
6. `update-traffic --to-latest` leva 100% para a nova revisão.
7. `finapp-sync` e `finapp-backup` apontam para o mesmo digest.

## Configuração

| Onde | Nome | Uso |
|---|---|---|
| variável do repositório | `GCP_WIF_PROVIDER`, `CI_DEPLOYER_SA` | WIF e e-mail da SA `ci-deployer` (outputs do Terraform) |
| secret do environment `prod` | `GCP_PROJECT_ID`, `IAP_CLIENT_ID` | projeto; OAuth client do IAP |

## Rollback manual

As migrações são aditivas (a revisão anterior precisa continuar funcionando com o schema novo).
Para voltar o tráfego à revisão anterior:

```
gcloud run revisions list --service finapp-web --region us-east1
REVISAO_ANTERIOR=finapp-web-00001-abc  # troque pelo nome da revisão anterior, da lista acima
gcloud run services update-traffic finapp-web --region us-east1 --to-revisions="${REVISAO_ANTERIOR}=100"
```

Depois, corrija e faça um novo deploy (a próxima rodada com `--to-latest` volta ao fluxo normal). Se o
`finapp-sync` ou o `finapp-backup` também precisarem voltar: `gcloud run jobs update <job> --region us-east1 --image "${DIGEST_ANTERIOR}"`.
