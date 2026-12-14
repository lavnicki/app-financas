# Handoff — onde paramos

Atualizado em 2026-12-13. A próxima sessão (humana ou agente) lê este arquivo primeiro.

## Estado

- **Fábrica** (`lavnicki/fabrica`, tag `v0.1.3`): F-T1 a F-T11 concluídas (`specs/fabrica/tasks.md` lá).
- **Este app**: só a F-T10 (adoção da fábrica) entrou, no PR #2. Nenhuma tarefa A-T* começou.
- Os dois repositórios são **privados** e devem continuar assim.

## Próximo passo

A-T1 "Esqueleto do pacote e Postgres local" (`specs/app-financas/tasks.md`, tier light), seguindo o `runbook-orca.md` da fábrica.
Depois dela, A-T2, A-T5, A-T22 e A-T28 ficam liberadas.

## Pendências do dono (antes da A-T1)

1. **Bloqueante — permissão dos agentes no Orca.** A configuração `agentPermissionDefault = "full-access"` faz o Codex abrir em "YOLO mode" (sem sandbox), por cima do `.codex/config.toml` deste repositório. Trocar nas Configurações do Orca, pelo menos para `codex` e `claude`, e conferir que o terminal do Codex não mostra mais "YOLO mode" (runbook, passo C2).
2. **Teste manual da F-T3:** confirmar que o Claude Code se recusa a ler um `.env`.
3. **Nível de autonomia:** decidir se o app sobe ao nível 1 e se o PR #2 conta como 1ª concordância em `.fabrica/levels.md`.
4. **FQ7 (antes do nível 2):** GitHub Free em repositório privado não tem branch protection nem auto-merge. Hoje os gates só ficam vermelhos no PR e o dono só faz merge com tudo verde. Decidir entre GitHub Pro ou merge feito por um workflow que confira todos os gates. Tornar o repositório público está fora, porque os dois ficam privados.

## Preparar uma máquina nova

1. `gh auth login` e clonar `lavnicki/fabrica` e `lavnicki/app-financas` em `D:\projects\` (outro caminho exige ajustar os comandos do runbook).
2. Em cada repositório: `git config user.email "54651169+lavnicki@users.noreply.github.com"` (o GitHub recusa push com o e-mail privado).
3. Na `fabrica`: criar o venv, `pip install -e ".[dev]"` e `pre-commit install`.
4. Orca: `orca repo add` neste repositório e marcar o caminho dele como confiável no `config.toml` do Codex gerenciado pelo Orca (`%APPDATA%\orca\codex-accounts\<id>\home`). Ver "Antes de tudo" no runbook.
5. Fazer a pendência 1 acima também nessa máquina.

## Como o revisor (Codex) trabalha

- Roda sem rede e grava o parecer em `.review/pr-<n>.md` (pasta fora do git).
- Quem o lançou publica: `gh pr review <n> --comment --body-file .review/pr-<n>.md`.
- Prompts longos vão em `.review/prompt-*.md`, e o Orca recebe só uma instrução curta apontando para o arquivo.
- O gate G3 só aceita review feito no commit atual do PR (`commit_id == head.sha`), por outra identidade.

## Bugs já encontrados

Ver `LEARNINGS.md` da fábrica: YAML inválido na action `pr-size` (v0.1.1), G3 comparando datas em vez de commit (v0.1.2) e parecer com CRLF não reconhecido (v0.1.3).
