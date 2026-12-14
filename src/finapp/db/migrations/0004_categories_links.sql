-- 0004: vínculos estáveis das categorias (A-T3e; R6, R7). Renomear ou juntar não quebra o
-- mapa do provedor nem as categorias padrão.

set local role finapp_migrator;

-- `default_key`: chave estável da categoria padrão (o YAML da A-T12 usa chaves, não nomes).
-- `merged_into`: destino de uma junção; `default_ids` segue o caminho até a categoria ativa.
alter table categories
  add column default_key text,
  add column merged_into uuid,
  add constraint categories_user_default_key unique (user_id, default_key),
  add constraint categories_merged_into_fkey foreign key (merged_into, user_id)
    references categories (id, user_id);

-- O app grava a linha do usuário pelo `category_id`; a global continua pelo nome.
alter table provider_category_map
  add column category_id uuid,
  alter column category_name drop not null,
  add constraint provider_category_map_category_fkey foreign key (category_id, user_id)
    references categories (id, user_id) on delete cascade,
  add constraint provider_category_map_alvo check (
    case when user_id is null then category_name is not null and category_id is null
    else category_id is not null or category_name is not null end
  );
