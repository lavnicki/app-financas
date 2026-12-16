-- 0005: a escolha direta da categoria, separada da vigente (A-T3g; R7, R9).

set local role finapp_migrator;

-- `user_category_id`/`_seq`: escolha do usuário nesta transação e ordem estrita das edições;
-- `inherited_over_*`: categoria e origem automáticas de antes de a parcela herdar uma escolha.
create sequence transactions_user_category_seq;
grant usage on sequence transactions_user_category_seq to finapp_app;
alter table transactions
  add column user_category_id uuid,
  add column user_category_seq bigint,
  add column inherited_over_category_id uuid,
  add column inherited_over_source text,
  add constraint transactions_user_category_fkey foreign key (user_category_id, user_id)
    references categories (id, user_id),
  add constraint transactions_inherited_over_fkey foreign key (inherited_over_category_id, user_id)
    references categories (id, user_id);
