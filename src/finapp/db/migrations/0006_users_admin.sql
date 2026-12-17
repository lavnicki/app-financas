-- 0006: convite de usuários pelo CLI (A-T30; design "Papéis do Postgres").
--
-- O `finapp user invite` roda como `finapp_migrator` (exceção administrativa, job avulso), sem
-- `app.user_id`: a `p_owner` barraria o INSERT. A `p_login_lookup` (0001) já dá o SELECT; aqui
-- entra só o INSERT, sem UPDATE nem DELETE. `finapp_app`/`finapp_sync` seguem na `p_owner`.

set local role finapp_migrator;

create policy p_admin_insert on users for insert to finapp_migrator
  with check (true);
