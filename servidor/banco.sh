#!/usr/bin/env bash
# Guarda o banco do portal de XML antes de uma atualização e, se ela der errado, devolve-o exatamente como estava.
#   sudo bash banco.sh copiar          guarda uma cópia em /home/lotivisse/xml/banco e diz o nome dela
#   sudo bash banco.sh voltar ARQUIVO  apaga o que está no banco do portal e devolve a cópia. O que foi feito depois dela se perde
# Usa a senha do banco (Supabase > Connect > Session pooler), digitada aqui e nunca gravada. Só mexe no esquema public:
# as contas de acesso (auth) ficam. A volta é uma operação só: se algo falhar no meio, o banco continua como está.
set -euo pipefail
umask 077

PASTA=${BANCO_PASTA:-/home/lotivisse/xml/banco}
falha() { printf 'ERRO: %s\n' "$*" >&2; exit 1; }
ACAO=${1:-}; ARQUIVO=${2:-}
[ "$ACAO" = copiar ] || { [ "$ACAO" = voltar ] && [ -n "$ARQUIVO" ]; } || falha "use: banco.sh copiar   ou   banco.sh voltar ARQUIVO"
[ "$ACAO" = copiar ] || [ -s "$ARQUIVO" ] || falha "não achei a cópia $ARQUIVO."
for p in psql pg_dump pg_restore; do command -v "$p" >/dev/null || falha "falta o cliente do PostgreSQL ($p). Veja docs/ATIVACAO-V1.md."; done

if [ -z "${PGHOST:-}" ]; then
  echo "Em Supabase > Connect > Session pooler, copie host, porta e usuário."
  printf 'Host: '; read -r PGHOST </dev/tty
  printf 'Porta [5432]: '; read -r PGPORT </dev/tty; PGPORT=${PGPORT:-5432}
  printf 'Usuário: '; read -r PGUSER </dev/tty
  printf 'Senha do banco (não aparece): '; read -rs PGPASSWORD </dev/tty; echo
  PGDATABASE=postgres PGSSLMODE=require
  export PGHOST PGPORT PGUSER PGPASSWORD PGDATABASE PGSSLMODE
fi
TMP=$(mktemp -d); trap 'rm -rf -- "$TMP" ${PARTE:+"$PARTE"}' EXIT
# a lista vai para um arquivo: com "| grep -q", o pg_restore morre com o cano fechado, e uma cópia boa pareceria ruim
listar() { pg_restore --list "$1" > "$TMP/tudo" 2>/dev/null && grep -q 'TABLE DATA public xml_tarefas ' "$TMP/tudo"; }
consulta() { psql -X -q -At -v ON_ERROR_STOP=1 -c "$1"; }
[ "$(consulta "select to_regclass('public.xml_tarefas') is not null")" = t ] || falha "este não é o banco do portal de XML."
# cópia feita por programa de outra versão pode não abrir, ou falhar só na hora de voltar
BANCO=$(consulta "select current_setting('server_version_num')::int / 10000"); CLIENTE=$(pg_dump --version | grep -oE '[0-9]+' | sed -n 1p)
[ "$BANCO" = "$CLIENTE" ] || falha "o banco é PostgreSQL $BANCO, e o programa de cópia é o $CLIENTE. Instale o postgresql-client-$BANCO."

if [ "$ACAO" = copiar ]; then
  mkdir -p "$PASTA"
  ARQUIVO=$PASTA/antes-$(date +%Y%m%d-%H%M%S).copia
  PARTE=$ARQUIVO.parte
  pg_dump --format=custom --schema=public --file="$PARTE" || falha "a cópia não foi feita."
  listar "$PARTE" || falha "a cópia saiu incompleta."
  mv -- "$PARTE" "$ARQUIVO"
  echo "Cópia guardada: $ARQUIVO ($(du -h "$ARQUIVO" | cut -f1))"
  exit 0
fi

listar "$ARQUIVO" || falha "a cópia não abre ou não é do portal de XML. Nada foi alterado."
# O esquema em si não é apagado: parte das permissões padrão dele é do Supabase, e o dono do banco não pode recriá-la. As do dono voltam no fim.
DONO=$(consulta "select current_user")
grep -vE '^[0-9]+; [0-9]+ [0-9]+ (SCHEMA - public |ACL - SCHEMA public |COMMENT - SCHEMA public )' "$TMP/tudo" \
  | awk -v dono="$DONO" '!/^[0-9]+; [0-9]+ [0-9]+ DEFAULT ACL / || $NF == dono' > "$TMP/lista"

if [ "$(consulta "select exists (select 1 from information_schema.columns where table_schema='public' and table_name='organizacoes' and column_name='drive_rotas')")" = t ] \
  && [ "$(consulta "select exists (select 1 from public.organizacoes where drive_rotas is not null)")" = t ]; then
  falha "já há escritório na entrega nova. Não dá mais para voltar: pause o escritório e chame a engenharia."
fi
echo "Pedidos feitos depois da cópia, que vão se perder e precisam ser refeitos:"
CORTE=$(sed -n 's/^; Archive created at //p' "$TMP/tudo")
[ -n "$CORTE" ] || falha "a cópia não informa a data."
consulta "select '  ' || o.nome || ' | ' || a.origem || ' | ' || to_char(a.competencia, 'MM/YYYY') from public.xml_agendamentos a join public.organizacoes o on o.id = a.org_id
          where a.criado_em >= '$CORTE' order by 1"
if [ -z "${BANCO_CONFIRMADO:-}" ]; then
  printf 'O robô e o envio precisam estar parados. Para devolver a cópia, digite VOLTAR: '; read -r OK </dev/tty
  [ "$OK" = VOLTAR ] || falha "nada foi alterado."
fi
pg_restore --use-list="$TMP/lista" --file="$TMP/copia.sql" "$ARQUIVO" || falha "a cópia está danificada. Nada foi alterado."
{
  echo "set lock_timeout = '${BANCO_ESPERA:-30s}';"
  cat <<'SQL'
set client_min_messages = warning;
do $$
declare r record;
begin
  -- Sem as permissões automáticas enquanto recria: a cópia só lista as que cada objeto tem, e não retira as que o Supabase daria a mais.
  -- Sem isto, funções internas voltariam abertas para quem não está logado.
  for r in select case d.defaclobjtype when 'r' then 'tables' when 'S' then 'sequences' when 'f' then 'functions' when 'T' then 'types' end as tipo,
                  case a.grantee when 0 then 'public' else a.grantee::regrole::text end as papel
             from pg_default_acl d cross join lateral aclexplode(d.defaclacl) a
            where d.defaclnamespace = 'public'::regnamespace and d.defaclrole = current_user::regrole and a.grantee <> d.defaclrole group by 1, 2 loop
    execute format('alter default privileges in schema public revoke all on %s from %s', r.tipo, r.papel);
  end loop;
  for r in select c.oid::regclass as nome, c.relkind from pg_class c where c.relnamespace = 'public'::regnamespace and c.relkind in ('r', 'p', 'v', 'm')
              and not exists (select 1 from pg_depend d where d.classid = 'pg_class'::regclass and d.objid = c.oid and d.deptype = 'e') loop
    if to_regclass(r.nome::text) is not null then
      execute format('drop %s %s cascade', case r.relkind when 'v' then 'view' when 'm' then 'materialized view' else 'table' end, r.nome);
    end if;
  end loop;
  for r in select p.oid::regprocedure as nome from pg_proc p where p.pronamespace = 'public'::regnamespace
              and not exists (select 1 from pg_depend d where d.classid = 'pg_proc'::regclass and d.objid = p.oid and d.deptype = 'e') loop
    execute format('drop routine if exists %s cascade', r.nome);
  end loop;
  for r in select c.oid::regclass as nome from pg_class c where c.relnamespace = 'public'::regnamespace and c.relkind = 'S' loop
    execute format('drop sequence if exists %s cascade', r.nome);
  end loop;
  for r in select t.oid::regtype as nome from pg_type t where t.typnamespace = 'public'::regnamespace and t.typtype in ('e', 'd')
              and not exists (select 1 from pg_depend d where d.classid = 'pg_type'::regclass and d.objid = t.oid and d.deptype = 'e') loop
    execute format('drop type if exists %s cascade', r.nome);
  end loop;
end $$;
SQL
  cat "$TMP/copia.sql"
  echo "notify pgrst, 'reload schema';"
} > "$TMP/volta.sql"
psql -X -q -v ON_ERROR_STOP=1 --single-transaction -f "$TMP/volta.sql" >/dev/null || falha "a volta não foi feita, e o banco continua como estava. Chame a engenharia."
echo "O banco voltou ao que era em $CORTE."
