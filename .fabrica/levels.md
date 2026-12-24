<!-- fabrica: v0.2.2 -->
# Nível de autonomia deste produto

Nível atual: 2

## Histórico

| Data | De | Para | Motivo |
|---|---|---|---|
| 2026-12-14 | 0 | 1 | O dono passou a lançar o Codex como revisor (PRs #5 e #6) |
| 2026-12-15 | 1 | 1 | Dono delegado (FR12) ligado por decisão do dono ("quero que você faça tudo, usando a fábrica de software, não quero ficar aprovando coisas"); política em `.fabrica/policy.toml` (G1 = `quality`, `db`; G2 = `sensitive`; G3 = `review`; G4 = `size`) |
| 2026-12-16 | 1 | 2 | Decisão do dono, com 25 concordâncias seguidas (critério: 10). O dono delegado (FR12) continua ligado: o merge segue pelo `fabrica merge-check`, que no nível 2 exige o label `level-2` no PR. Sem auto-merge do GitHub (repositório privado no plano Free, FQ7) |

## Concordâncias seguidas

Concordâncias seguidas: 101

Contadas até 2026-12-14: #5, #6, #8, #9, #16, #13, #20, #14 e #15. Nenhum apontamento do revisor foi recusado; o #13 chegou ao 4º ciclo (`needs-human`) e o dono delegou a correção à sessão principal, sem discordar do revisor.

Contadas até 2026-12-15: #21 (divisão da A-T3).

Contadas em 2026-12-16, todas por merge delegado (FR12) depois de o coordenador seguir o revisor (o #53 foi mergeado em 2026-12-15 e entrou na contagem em 2026-12-16): #53, #34, #55, #35, #58, #36, #37, #62, #64, #38, #67, #39, #70, #40 e #73. Nenhum apontamento foi recusado. Minors e o major do #36 viraram issues de follow-up (#54, #59, #60, #61, #65, #66, #68, #69, #72, #74). Os 4º ciclos (#35, #38) e a reespecificação do #64 foram decisões delegadas registradas nos PRs.

Contadas em 2026-12-24, de uma vez, pelo registro dos PRs. O contador zerou no #94 (2026-12-16): o coordenador recusou o blocker do ciclo 1, que contava as fixtures no G4, e registrou a discordância com o revisor. Depois dele, até o #303, são 101 PRs mergeados com o comentário "Decisão delegada: merge" e último parecer `REVIEW: APPROVED`. Ficaram de fora o #100 e o #126, reespecificados no #103 e no #127 depois do 3º ciclo; o GitHub os mostra como mergeados porque os PRs novos partiram dos branches deles. Achado adiado para follow-up sem contestar o mérito (como um blocker do #215, que foi para o #113) não contou como discordância. Os comentários marcam os lotes de auditoria, mas nenhum resultado de auditoria do dono foi registrado.

Conta os PRs seguidos em que o dono concordou com o revisor. Zera a cada discordância. Chegando a 10, o dono pode decidir subir ao nível 2. Regressão em produção vinda de PR auto-aprovado desce um nível, com uma linha no histórico.

O `.fabrica/policy.toml` é a parte que a máquina lê: nível, dono delegado (FR12 da fábrica) e os checks que provam G1–G4. Ele muda junto com este arquivo, por decisão do dono. Com `delegated_owner = true`, um PR mergeado por delegação em que o coordenador seguiu o revisor soma 1 em `Concordâncias seguidas`; se o dono discordar na auditoria (1 em 5 PRs), o contador volta a 0 e a delegação é desligada.
