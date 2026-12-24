# App de finanças pessoais — Spec

> Fase 2 (Requisitos) do SDD. Documento agnóstico de tecnologia: descreve **o quê** e **por quê**.
> Origem: brainstorm de 13/12/2026 (fases 0 e 1), decisões D1–D8.
> Requisitos da fábrica de software ficam no repositório `fabrica` (`specs/fabrica/spec.md`).

## Problema

Hoje não há controle das finanças pessoais: só se olha fatura e extrato. Faltam três coisas:

1. **Para onde vai o dinheiro**: gastos categorizados.
2. **Planejamento e orçamento**: metas mensais, parcelas e compromissos futuros.
3. **Visão consolidada**: contas, cartões e financiamento num lugar só.

## Objetivo e métrica de sucesso

**Objetivo**: um app web responsivo (PC e celular) que resolva as três dores com entrada de dados **automática**, primeiro para o dono do projeto e depois para um pequeno grupo (noiva e mais alguns usuários).

**Métricas de sucesso do piloto** (lado do app):

- **M1**: fechar **1 mês real** no app. O mês importado mostra o gasto por categoria, e **≤ 10% das transações** precisam de correção manual de categoria.
- **M2**: o gasto do mês no app, por competência (o total do relatório, que pode diferir do da tela de Gastos), **bate com a soma de fatura + débitos da conta**, sem contagem dupla de pagamento de fatura nem de transferências internas (diferença tolerada: R$ 0,00 depois da conciliação).
- **M3**: **custo ≈ zero** além das assinaturas já existentes: só free tiers, com alerta de orçamento em R$ 6/mês (cerca de US$ 1) na nuvem.

> A métrica "≥ 70% das tarefas viraram PR feito por agente" é da fábrica e está no repositório `fabrica` (`specs/fabrica/spec.md`).

## Entregas (ordem de construção)

| Etapa | Conteúdo | Usuários | Requisitos |
|---|---|---|---|
| **E1 — Núcleo** | Conexão e sincronização, transações, categorização com aprendizado, movimentações internas, parcelas, visão consolidada | Só o dono | R1–R9, R13, R14, R22 |
| **E2 — Planejamento** | Orçamento por categoria, alertas por e-mail, visões de futuro | Só o dono | R10–R12, R15–R17 |
| **E3 — Usuários** | Contas de usuário para a noiva e outros (5–10), grupo "casa", privacidade/LGPD | 5–10 | R18–R21 |

**Situação em 2026-12-24:** a E1 está no ar, com o R12 antecipado da E2; falta medir M1 e M2 num mês inteiro (A-T26).

O critério M1 depende só da **E1**. E2 e E3 fazem parte do MVP, mas só começam depois de M1 atingido.

## Fora de escopo (piloto)

- **Investimentos** (CDB, fundos, Tesouro etc.): ficam para depois do MVP.
- Venda do app, planos pagos, cobrança e cadastro público aberto.
- Mais de 10 usuários e provedores pagos de Open Finance.
- Importação manual OFX/CSV como fluxo principal (pode existir como contingência, não é requisito).
- App nativo de loja (iOS/Android). O app é web responsivo (D4).
- Notificação push e mensageria (Telegram etc.). O canal de alerta é e-mail.
- Pagamentos ou qualquer ação que **movimente** dinheiro: o app é somente leitura.

## Personas e stakeholders

| Persona | Descrição |
|---|---|
| **Dono** | Usuário principal e dono do projeto. Define o que construir, aprova specs e guarda os segredos de produção |
| **Parceira (noiva)** | Usuária com dados próprios. Compartilha com o dono parte das contas/orçamentos num grupo "casa" |
| **Convidado** | Até ~8 outras pessoas convidadas pelo dono, cada uma com dados totalmente isolados |
| **Fábrica (bots/agentes)** | Constrói e mantém o app. **Nunca** acessa dados financeiros reais nem segredos (D6) |

## Glossário

- **Conexão**: vínculo do usuário com uma instituição financeira através do provedor de dados (Meu Pluggy, atrás de um conector trocável, D5).
- **Movimentação interna**: dinheiro que só muda de lugar entre contas do mesmo usuário (pagamento de fatura, transferência entre contas próprias). Não é gasto nem receita.
- **Mês de competência da parcela**: o mês da fatura em que a parcela é cobrada.
- **Saldo líquido**: saldo das contas correntes − faturas em aberto − saldo devedor de financiamentos/empréstimos.
- **Grupo "casa"**: dois usuários que escolhem compartilhar contas e orçamentos específicos.

## Requisitos funcionais

### Conexão e sincronização (E1)

**R1 — Conectar contas**
Como dono, quero conectar minha conta corrente, meus cartões de crédito e meu financiamento/empréstimo para que as transações entrem sozinhas.
- **Dado** que tenho uma conta no provedor de dados com instituições vinculadas, **quando** eu informo minha credencial do provedor no app, **então** o app lista as conexões disponíveis e importa as contas dos tipos *conta corrente*, *cartão de crédito* e *financiamento/empréstimo*.
- **Dado** que uma conexão traz uma conta de investimento, **quando** ela é importada, **então** o app a ignora no piloto, sem quebrar a importação.
- **Dado** que informei uma credencial inválida, **quando** o app tenta usá-la, **então** mostra um erro claro e não guarda a credencial.

**R2 — Importar histórico inicial**
Como dono, quero que a primeira sincronização traga os **últimos 12 meses** para comparar meses e ver gastos sazonais.
- **Dado** uma conta recém-conectada, **quando** ocorre a primeira sincronização, **então** o app importa as transações dos últimos 12 meses ou o máximo que o provedor disponibilizar, se for menos.
- **Dado** que o provedor entregou menos de 12 meses, **quando** vejo a conta, **então** o app mostra a partir de qual data há dados.

**R3 — Sincronização automática**
Como dono, quero que os dados se atualizem sozinhos todo dia para que alertas e saldos fiquem próximos do real.
- **Dado** conexões ativas, **quando** o provedor publica a atualização diária dos dados (Meu Pluggy: 1x/dia), **então** o app a incorpora em até ~6 horas, sem ação minha.
- Não há botão "atualizar agora": o provedor não aceita atualização manual das conexões do Meu Pluggy (revisado na Fase 3).
- **Dado** qualquer conta, **quando** a vejo, **então** o app mostra a data/hora da última sincronização bem-sucedida.

**R4 — Sem duplicatas**
Como dono, quero que a mesma transação nunca apareça duas vezes, mesmo sincronizando várias vezes ao dia.
- **Dado** uma transação já importada, **quando** ela vem de novo numa sincronização, **então** o app atualiza o registro existente (ex.: pendente → efetivada, valor ajustado) e não cria outro.
- **Dado** que o provedor remove ou estorna uma transação, **quando** sincronizo, **então** o app reflete o estorno sem deixar o gasto original contando em dobro.

**R5 — Falha de sincronização**
Como dono, quero saber quando uma conexão parou de atualizar para não decidir com dado velho.
- **Dado** que a sincronização de uma conexão falhou (ex.: consentimento expirado), **quando** abro o app, **então** vejo "dados desatualizados desde <data>" na conta afetada e um caminho para reconectar.
- **Dado** a mesma falha, **quando** ela persiste depois das novas tentativas automáticas, **então** recebo **um** e-mail avisando qual conexão precisa de ação (sem repetir o e-mail a cada tentativa).

### Transações e categorização (E1)

**R6 — Categorias padrão e editáveis**
Como dono, quero começar com uma lista pronta de categorias e poder ajustá-la ao meu jeito.
- **Dado** um usuário novo, **quando** ele entra pela primeira vez, **então** existe uma lista padrão de categorias (ex.: Mercado, Restaurante, Transporte, Moradia, Saúde, Lazer, Assinaturas, Educação, Pix e transferências, Boletos, Financiamentos, Serviços, Outros).
- **Dado** que o app ganha uma categoria padrão nova, **quando** a próxima sincronização roda, **então** ela aparece para quem já usa o app, e as transações já importadas que o app tinha posto em Outros e que o banco classifica nela mudam para ela, em qualquer mês. O que eu corrigi à mão não muda.
- **Dado** a lista de categorias, **quando** crio, renomeio ou excluo uma categoria, **então** a mudança vale para todas as minhas telas e relatórios.
- **Dado** que junto a categoria A na categoria B, **quando** confirmo, **então** todas as transações e regras de A passam para B.

**R7 — Categorização automática com aprendizado**
Como dono, quero que as transações já cheguem categorizadas e que o app aprenda com minhas correções.
- **Dado** uma transação nova, **quando** ela é importada, **então** o app atribui uma categoria automaticamente e marca se foi automática ou definida por mim.
- **Dado** que corrijo a categoria de uma transação (ex.: "PAG*JOAO" de Outros para Restaurante), **quando** salvo, **então** essa transação muda **e** as futuras transações parecidas passam a receber a nova categoria.
- **Dado** que eu corrigi a categoria de uma transação manualmente, **quando** ocorrem novas sincronizações, **então** o app nunca sobrescreve essa escolha.
- **Dado** um mês fechado, **quando** meço as correções, **então** a fração de transações corrigidas manualmente é visível (para medir M1).

**R8 — Movimentações internas**
Como dono, quero que pagamento de fatura e transferências entre minhas contas não contem como gasto, para não contar o mesmo dinheiro duas vezes.
- **Dado** um débito na conta corrente que corresponde ao pagamento de uma fatura de cartão meu, **quando** ele é importado, **então** o app o marca como *movimentação interna* e o tira dos totais de gasto e receita.
- **Dado** uma saída numa conta minha e uma entrada de mesmo valor em outra conta minha em datas próximas, **quando** ambas são importadas, **então** o app as marca como transferência interna.
- **Dado** uma transação de conta corrente que o banco classifica como transferência para mim mesmo, **quando** ela é importada, **então** o app a marca como transferência interna, mesmo que a outra conta não esteja conectada (decisão do dono, 2026-12-23). Vale também para as já importadas, em qualquer mês, e mesmo que eu tenha corrigido a categoria: a categoria corrigida fica, mas a transação sai dos totais até eu desfazer a marca.
- **Dado** uma marcação automática errada, **quando** eu a desfaço, **então** a transação volta a contar como gasto/receita e o app não a remarca nas sincronizações seguintes.

**R9 — Compras parceladas, parcela por parcela**
Como dono, quero que compras parceladas contem como gasto parcela por parcela, e não o valor inteiro no mês da compra. Nas telas, a parcela conta no mês da data do lançamento dela (decisão do dono, 2026-12-23); no relatório, no mês da fatura.
- **Dado** uma compra de R$ 1.200 em 12x, **quando** vejo os gastos, **então** cada mês mostra R$ 100 nessa categoria, pela data de cada parcela (no relatório, pelo mês da fatura em que ela é cobrada).
- **Dado** uma parcela, **quando** a vejo, **então** o app mostra "n de N" e a descrição da compra original.
- **Dado** que categorizo uma parcela, **quando** salvo, **então** a mesma categoria vale para as demais parcelas da mesma compra.

### Gastos e visão consolidada (E1)

**R13 — Gastos por categoria**
Como dono, quero ver quanto gastei por categoria em cada mês para entender para onde vai o dinheiro.
- **Dado** um mês, **quando** abro a tela de gastos, **então** vejo o total gasto, a quebra por categoria e a lista de transações de cada categoria, já sem as movimentações internas (R8) e com as parcelas tratadas como em R9. O mês é o da **data do lançamento** (a da compra; numa parcela, a da própria parcela, não a da compra original), em conta corrente e em cartão (decisão do dono, 2026-12-23).
- **Dado** dois meses, **quando** os comparo, **então** vejo a variação por categoria.
- **Dado** o mês fechado, **quando** comparo, no relatório do mês, o total do app por competência com fatura + débitos da conta, **então** os valores batem (M2).

**R14 — Visão consolidada**
Como dono, quero um número que diga "quanto eu tenho de verdade" e o detalhe por conta.
- **Dado** minhas contas sincronizadas, **quando** abro a tela principal, **então** vejo cada conta corrente, cartão e financiamento com seu valor e a data da última atualização.
- **Dado** que devo no cartão, **quando** abro a tela principal, **então** o destaque é **quanto sobra depois da próxima fatura** (contas − próxima fatura de cada cartão); o que fica para as faturas seguintes, os financiamentos e o **saldo líquido** (contas − toda a dívida dos cartões − saldo devedor de financiamentos) aparecem abaixo dele, separados (decisão do dono, 2026-12-23). Quando o valor da próxima fatura ainda não veio do banco, ele é estimado e a tela diz isso.
- **Dado** que não devo nada em cartão, **quando** abro a tela principal, **então** o destaque é quanto tenho nas contas, e o saldo líquido só aparece à parte se houver financiamento.
- **Dado** uma conta desatualizada (R5), **quando** vejo o saldo líquido, **então** há um aviso de que ele inclui dado desatualizado.

> Nota: R14 faz parte da E1 (núcleo), apesar da numeração.

### Planejamento (E2)

**R10 — Orçamento por categoria**
Como dono, quero definir um teto mensal por categoria e ver quanto falta.
- **Dado** que defini Mercado = R$ 1.500 para o mês, **quando** abro o orçamento, **então** vejo gasto, restante e % usado de cada categoria com teto.
- **Dado** um orçamento do mês anterior, **quando** começa um novo mês, **então** os tetos são copiados como ponto de partida, e posso editá-los.
- **Dado** uma categoria sem teto, **quando** vejo o orçamento, **então** o gasto dela aparece num bloco "sem orçamento".

**R11 — Alertas de orçamento por e-mail**
Como dono, quero ser avisado por e-mail quando uma categoria chegar perto do teto ou passar dele.
- **Dado** uma categoria com teto, **quando** o gasto chega a **80%** e depois a **100%** do teto, **então** recebo um e-mail por limiar por categoria por mês (sem repetir).
- **Dado** que não quero alertas de uma categoria, **quando** os desligo, **então** não recebo e-mails dela.

**R12 — Parcelas futuras do cartão**
Como dono, quero saber quanto já está comprometido nas próximas faturas.
- **Dado** compras parceladas em andamento, **quando** abro "Parcelas", **então** vejo, para cada um dos próximos meses, o total de parcelas já comprometido por cartão.
- **Dado** as mesmas compras, **quando** abro "Parcelas", **então** vejo, por compra, a loja, em que parcela está (3 de 10), o valor da parcela, quanto falta pagar e o mês em que termina.

> Nota: R12 foi antecipado para antes da E2 (decisão do dono, 2026-12-23): sem ele, o saldo líquido parecia uma dívida só deste mês.

**R15 — Financiamento**
Como dono, quero acompanhar meu financiamento/empréstimo.
- **Dado** um financiamento conectado, **quando** o abro, **então** vejo o saldo devedor, o valor da parcela, as parcelas pagas e as restantes e a data prevista de término (até onde o provedor fornecer; o que faltar aparece como "não informado" e pode ser preenchido à mão).

**R16 — Gastos recorrentes**
Como dono, quero ver assinaturas e contas fixas previstas para o mês.
- **Dado** o histórico, **quando** uma transação se repete com estabelecimento e valor parecidos em meses seguidos, **então** o app a sugere como recorrente.
- **Dado** uma sugestão, **quando** confirmo ou rejeito, **então** o app passa a considerá-la (ou não) nas previsões.

**R17 — Previsão de saldo do mês**
Como dono, quero estimar como minha conta corrente termina o mês.
- **Dado** o saldo atual, os recorrentes confirmados (R16), a fatura a vencer e as parcelas do financiamento, **quando** abro a previsão, **então** vejo o saldo estimado no fim do mês e quais itens compõem a estimativa.

### Usuários e compartilhamento (E3)

**R18 — Contas de usuário**
Como dono, quero convidar até ~10 pessoas (a começar pela minha noiva) para usarem o app com os próprios dados.
- **Dado** que sou o dono, **quando** convido alguém, **então** a pessoa cria acesso próprio com segundo fator (R22). Não existe cadastro público.
- **Dado** um usuário, **quando** ele conecta os bancos, **então** usa a **própria** conta no provedor de dados e a própria credencial (cada pessoa com seu limite de conexões).

**R19 — Isolamento**
Como usuário, quero que ninguém (nem o dono) veja meus dados sem eu compartilhar.
- **Dado** dois usuários sem grupo, **quando** qualquer um deles navega no app ou chama qualquer funcionalidade, **então** nunca vê dados do outro.
- **Dado** o dono do projeto, **quando** usa o app, **então** não tem tela de "administrador" que exponha transações de outros usuários.

**R20 — Grupo "casa"**
Como dono e como parceira, queremos compartilhar algumas contas e orçamentos para ver a vida financeira do casal.
- **Dado** dois usuários, **quando** um convida o outro para um grupo e o outro aceita, **então** forma-se um grupo de 2 pessoas.
- **Dado** um grupo, **quando** cada pessoa escolhe quais contas e quais orçamentos compartilhar, **então** o outro vê **só** o que foi compartilhado, somado numa visão "casa".
- **Dado** que alguém deixa o grupo ou deixa de compartilhar algo, **quando** confirma, **então** o outro perde o acesso imediatamente.

**R21 — Privacidade e LGPD**
Como usuário, quero saber o que é guardado e poder apagar tudo.
- **Dado** um convite, **quando** o usuário cria o acesso, **então** aceita um termo simples dizendo quais dados são coletados, para quê e onde ficam guardados.
- **Dado** um usuário, **quando** pede para excluir a conta, **então** todos os seus dados e credenciais são apagados de forma definitiva, e ele recebe uma confirmação.
- **Dado** um usuário, **quando** pede, **então** consegue exportar as próprias transações.

## Requisitos não funcionais

### Fonte de dados
- **NF1**: a fonte é o Meu Pluggy, acessado **somente** através de um conector com interface própria do app (D5). Trocar de provedor não pode exigir mudanças fora do conector.
- **NF2**: somente leitura. O app nunca inicia pagamentos nem movimenta dinheiro.
- **NF3**: respeitar limites e termos do provedor. A frequência de sincronização (R3) se ajusta ao que o provedor permitir.

### Volume
- **NF4**: ordem de grandeza: até 10 usuários × até 5 conexões × ~300–500 transações/mês por usuário. Menos de 100 mil transações em 1 ano. O volume não é fator de risco.

### Frequência e latência
- **NF5**: o provedor atualiza 1x/dia. O app consulta o provedor algumas vezes ao dia e incorpora a atualização em até ~6 h. Sem sincronização manual.
- **NF6**: uma transação nova deve estar categorizada e refletida em gastos, orçamento e alertas **na mesma rodada de sincronização** em que chegou.
- **NF7**: telas principais carregam em ≤ 2 s numa conexão 4G comum.

### Qualidade de dados
- **NF8 (unicidade)**: zero transações duplicadas (R4). Cada transação tem identificador estável vindo do provedor.
- **NF9 (consistência)**: movimentações internas nunca entram em gastos/receitas (R8). A soma das parcelas de uma compra é igual ao valor total da compra.
- **NF10 (conciliação)**: para cada fatura fechada, a soma dos lançamentos no app é igual ao total da fatura informado pelo provedor; divergência gera aviso.
- **NF11 (completude)**: toda transação tem conta, data, valor, descrição e categoria (nem que seja "Outros").
- **NF12 (rastreabilidade)**: o app guarda o dado original recebido do provedor, separado das correções do usuário, para reprocessar sem perder edições.

### Histórico e retenção
- **NF13**: histórico inicial de 12 meses (R2). Os dados ficam guardados enquanto o usuário mantiver a conta. Exclusão definitiva a pedido (R21).

### Segurança e privacidade
- **NF14 / R22**: acesso só para contas convidadas, com login Google e segundo fator da conta Google (exigido do dono; recomendado aos convidados). O app não guarda senhas. Sessões expiram.
- **NF15**: credenciais do provedor e dados sensíveis são guardados **criptografados**. Credenciais nunca aparecem em logs, telas ou mensagens de erro.
- **NF16**: dados hospedados em nuvem (free tier), acessível sem o PC do dono ligado. Isolamento entre usuários garantido no banco.
- **NF17**: isolamento entre usuários garantido no nível dos dados, não só nas telas (R19).
- **NF18**: a fábrica (bots/agentes) **nunca** lê dados financeiros reais nem segredos. Desenvolvimento e testes usam somente dados fictícios (D6).
- **NF19**: LGPD mínima para 5–10 usuários convidados: termo de consentimento, exportação e exclusão (R21).

### Notificações
- **NF20**: canal único = e-mail (alertas de orçamento e de falha de conexão). Sem repetição para o mesmo evento.

### Disponibilidade
- **NF21**: sem SLA formal. Falhas de sincronização precisam ficar visíveis (R5), nunca silenciosas.

### Plataforma
- **NF22**: web responsivo, utilizável em celular e desktop (D4).

### Custo
- **NF23**: custo mensal de infraestrutura ≈ **R$ 0** (free tiers), com alerta de orçamento em R$ 6/mês (cerca de US$ 1). Se algum requisito exigir custo, ele volta para decisão do dono antes de ser construído.

## Rastreabilidade das dores

| Dor | Requisitos |
|---|---|
| 1. Para onde vai o dinheiro | R1–R9, R13 |
| 2. Planejamento e orçamento | R10–R12, R15–R17 |
| 3. Visão consolidada | R14, R15, R20 |
| Transversal (usuários, segurança) | R18–R22, NF1–NF23 |

## Premissas

- P1: o Meu Pluggy fornece transações, saldos, faturas e parcelas dos bancos/cartões do dono, com identificador estável por transação.
- P2: o Meu Pluggy fornece dados de financiamento/empréstimo (saldo devedor e parcelas). Se não fornecer, R15 aceita entrada manual.
- P3: cada usuário convidado aceita criar a própria conta no Meu Pluggy.
- P4: existem free tiers suficientes para hospedar app, banco, sincronização agendada e e-mail para ≤ 10 usuários.
- P5: os termos do Meu Pluggy permitem que o app use credenciais de outras pessoas, fornecidas por elas mesmas, para uso pessoal.

## Questões em aberto

| # | Questão | Dono / próximo passo |
|---|---|---|
| Q1 | ~~O Meu Pluggy permite sincronizar a cada 4–6 h?~~ **Respondida**: não. Atualiza 1x/dia e a conexão proxy não aceita atualização manual. R3/NF5 revisados | Fechada |
| Q2 | O Meu Pluggy traz dados de financiamento/empréstimo dos seus bancos (P2)? A doc lista *Loan* como produto; falta confirmar com os seus bancos, e também parcelas e tamanho do histórico | Dono: testar com a conta real (não pelos bots) |
| Q3 | Outras pessoas podem autorizar o próprio Meu Pluggy no app de desenvolvedor do dono (P5)? A doc não responde | Dono: perguntar no Discord/suporte da Pluggy antes da E3 |
| Q4 | ~~Estratégia de categorização~~ **Respondida**: categoria da Pluggy mapeada + regras aprendidas por estabelecimento normalizado (design, ADR-05) | Fechada |
| Q5 | ~~Stack~~ **Respondida**: Python/FastAPI no Cloud Run + IAP, Supabase Postgres com RLS, Resend (design, ADR-01..04, ADR-09) | Fechada |
| Q6 | ~~Lista final de categorias padrão (R6)~~ **Respondida**: `config/default_categories.yaml`, com as quatro categorias acrescentadas na A-T33 (2026-12-23) | Fechada |
| Q7 | ~~Critério de transferência interna~~ **Respondida**: valor exato, até 3 dias (design, ADR-06) | Fechada |
| Q8 | Investimentos: quando entram e se o Meu Pluggy os cobre | Pós-MVP |
| Q9 | Modelo de negócio se for vender (custo de Open Finance por usuário, LGPD completa) | Fora do piloto |

## Decisões tomadas na Fase 2

| # | Decisão |
|---|---|
| F2-1 | Piloto cobre conta corrente, cartão de crédito e financiamento/empréstimo. Investimentos ficam fora |
| F2-2 | Categorias: lista padrão + editável (criar, renomear, juntar) |
| F2-3 | Correção de categoria aprende e aplica às futuras parecidas, e nunca sobrescreve escolha manual |
| F2-4 | Pagamento de fatura e transferências entre contas próprias são detectados e excluídos do gasto, com desfazer |
| F2-5 | ~~Parcelas contam no mês da fatura (regime de caixa)~~ → revisada em 2026-12-23: nas telas, contam na data do lançamento; no relatório, no mês da fatura (R9, R13) |
| F2-6 | Histórico inicial: 12 meses (ou o máximo disponível) |
| F2-7 | Orçamento por teto mensal por categoria |
| F2-8 | Visões de futuro: parcelas do cartão, financiamento, recorrentes e previsão de saldo |
| F2-9 | Alertas por e-mail em 80% e 100% do teto, mais aviso de falha de conexão |
| F2-10 | ~~Tela principal: saldo líquido + detalhe por conta~~ → revisada em 2026-12-23: o destaque é quanto sobra depois da próxima fatura; o saldo líquido fica abaixo (R14) |
| F2-11 | ~~Sincronização a cada 4–6 h~~ → revisada na Fase 3: 1x/dia (limite do Meu Pluggy), sem botão de atualizar |
| F2-12 | Acesso com login Google + 2º fator (via IAP). Dados em nuvem free tier, com criptografia e isolamento no banco |
| F2-13 | 5–10 usuários convidados, dados individuais + grupo "casa" opcional com compartilhamento seletivo |
| F2-14 | Cada usuário usa a própria conta Meu Pluggy |
| F2-15 | Ordem: E1 núcleo (dono) → E2 planejamento → E3 usuários |
| F2-16 | Requisitos da fábrica em spec separada, no repositório `fabrica` |
