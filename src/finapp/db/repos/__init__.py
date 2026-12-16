"""Repositórios por agregado (ADR-02).

Regras de todos: recebem a `conn` de `user_session`/`system_session`, usam SQL parametrizado
(nunca valor em f-string) e devolvem modelos Pydantic. O `user_id` gravado vem de
`current_setting('app.user_id')` no próprio SQL, nunca de parâmetro: não dá para gravar em
nome de outro usuário nem por engano.
"""
