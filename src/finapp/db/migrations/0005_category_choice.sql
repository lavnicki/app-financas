-- 0005: a escolha direta da categoria, separada da categoria vigente (A-T3g; R7, R9).

set local role finapp_migrator;

-- `user_category_id`: a categoria que o usuário escolheu nesta transação (a vigente,
-- `category_id`, pode ter vindo de outra parcela). `user_category_seq`: ordem crescente das
-- edições diretas, estrita mesmo dentro de uma transação (onde `now()` é fixo).
create sequence transactions_user_category_seq;
grant usage on sequence transactions_user_category_seq to finapp_app;
alter table transactions
  add column user_category_id uuid,
  add column user_category_seq bigint,
  add constraint transactions_user_category_fkey foreign key (user_category_id, user_id)
    references categories (id, user_id);
