# Handoff — onde paramos

Atualizado em 2026-12-24. A próxima sessão (humana ou agente) lê este arquivo primeiro.

## Estado

- **App no ar** desde 2026-12-23, só para o dono, com o primeiro banco conectado. Versão em produção: `2ad44bc` (#300).
- **E1 (núcleo):** mergeada, de A-T0 a A-T34c, menos a A-T8 (o `finapp dump-shape` está pronto; falta rodar com a conta real). Faltam também a A-T26 e a validação da restauração do backup, última pendência da A-T25.
- **Fábrica:** tag `v0.2.2` (`.fabrica/version`), nível 2 com dono delegado (`.fabrica/levels.md`).
- **Repositórios** `app-financas` e `fabrica` públicos desde 2026-12-18. Nada real entra em código, issue, PR ou log (#177).

## Próximos passos

| # | O quê | Quem | Onde |
|---|---|---|---|
| 1 | Conferir na tela as categorias novas (em "Outros" fica o que não tem regra do usuário nem mapeamento, mais o que foi escolhido à mão), a aba Parcelas e a sobra depois da fatura | Dono | A-T33, A-T34 |
| 2 | A-T8: o dono roda `finapp dump-shape --item <id>` na própria máquina e exporta só a estrutura da conta real, para conferir fuso, lista de categorias, parcelas e financiamento | Dono, depois sessão principal | A-T8, #96, #98, Q2 do `spec.md` |
| 3 | Validar a restauração do backup num projeto Supabase descartável | Dono + sessão principal | #258, `docs/backup.md` |
| 4 | Corrigir a competência da compra no cartão ainda sem fatura, que afeta o `/relatorio`; antes de medir M1 e M2 | Fábrica | #293 |
| 5 | A-T26: usar um mês inteiro e registrar M1, M2 e NF7, só em percentuais e diferenças | Dono | `tasks.md` |
| 6 | Achados menores do bootstrap e das telas | Fábrica | #282 |

A E2 (orçamento, alertas, recorrentes, previsão) só é detalhada depois do aceite da E1.

## A confirmar

- **Pluggy:** o período de teste termina por volta de 2027-01-07. Falta confirmar se o conector Meu Pluggy continua grátis depois disso.
- **E3:** falta a resposta da Pluggy sobre terceiros autorizarem o próprio Meu Pluggy (Q3, RK1).

## Decisões do dono que mudaram a spec em 2026-12-23

- O mês, em Início e Gastos, é o da **data da compra**; só o relatório segue a competência (R13, A-T32f).
- O destaque do Início é **quanto sobra depois da próxima fatura**, não o saldo líquido (R14, A-T34c).
- A tela Parcelas (R12) foi antecipada da E2.
- "Same person transfer" conta como movimentação interna, mesmo sem a outra conta conectada (R8, A-T33).

## Preparar uma máquina nova

1. `gh auth login` e clonar `fabrica` e `app-financas` lado a lado. A `fabrica` fica na tag de `.fabrica/version`.
2. Em cada repositório, usar o e-mail noreply do GitHub em `git config user.email` (o GitHub recusa push com o e-mail privado).
3. Criar o venv de cada um com `pip install -e ".[dev]"`; na `fabrica`, também `pre-commit install`.
4. Orca: registrar este repositório e marcá-lo como confiável no Codex ("Antes de tudo" no `runbook-orca.md`). O Codex não pode abrir em "YOLO mode" (passo C2).
5. Testes de banco: Docker. `psql` e Terraform podem rodar por contêiner (`postgres:17`, `hashicorp/terraform:1.9.8`).

## Como o revisor trabalha

- Roda numa sessão nova, com modelo diferente do construtor, e grava o parecer em `.review/pr-<n>.md` (fora do git).
- Quem o lançou publica com `gh pr review <n> --comment --body-file .review/pr-<n>.md`, **antes** de enviar o commit do ciclo seguinte: um `CHANGES_REQUESTED` publicado sobre o commit novo reprova o `review` dele e trava o `merge-check`.
- O G3 só aceita parecer feito no commit atual do PR.
- PRs paralelos que tocam o mesmo diretório: atualizar com a `main` e revisar de novo antes do merge. Em 2026-12-18, #199 e #200 passaram cada um sobre uma base antiga e quebraram a `main` juntos.
