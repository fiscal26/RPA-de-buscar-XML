#!/usr/bin/env bash
# Guarda o banco do portal de XML antes de uma atualização e, se ela der errado, devolve-o exatamente como estava.
#   sudo bash banco.sh copiar          guarda uma cópia em /home/lotivisse/xml/banco e diz o nome dela
#   sudo bash banco.sh voltar ARQUIVO  guarda o banco de agora, apaga-o e devolve a cópia. O que foi feito depois dela se perde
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

# Só vale a cópia lida de volta até o fim: com o disco cheio, o pg_dump pode deixar um arquivo cortado e não acusar erro.
guardar() {
  mkdir -p "$PASTA"
  GUARDADA=$PASTA/$1-$(date +%Y%m%d-%H%M%S).copia
  PARTE=$GUARDADA.parte
  pg_dump --format=custom --schema=public --file="$PARTE" || falha "a cópia não foi feita. O banco não mudou."
  listar "$PARTE" && pg_restore --file=/dev/null "$PARTE" || falha "a cópia saiu incompleta (disco cheio?). O banco não mudou."
  mv -- "$PARTE" "$GUARDADA"
}
if [ "$ACAO" = copiar ]; then
  guardar antes
  echo "Cópia guardada: $GUARDADA ($(du -h "$GUARDADA" | cut -f1))"
  exit 0
fi

listar "$ARQUIVO" || falha "a cópia não abre ou não é do portal de XML. Nada foi alterado."
# O esquema em si não é apagado: parte das permissões padrão dele é do Supabase, e o dono do banco não pode recriá-la. As do dono voltam no fim.
DONO=$(consulta "select current_user")
grep -vE '^[0-9]+; [0-9]+ [0-9]+ (SCHEMA - public |ACL - SCHEMA public |COMMENT - SCHEMA public )' "$TMP/tudo" \
  | awk -v dono="$DONO" '!/^[0-9]+; [0-9]+ [0-9]+ DEFAULT ACL / || $NF == dono' > "$TMP/lista"
# função de gatilho de evento (a opção de RLS automático do Supabase) não é apagada: o gatilho iria junto, e ele não está na cópia
for f in $(consulta "select distinct proname from pg_proc where pronamespace = 'public'::regnamespace and prorettype = 'event_trigger'::regtype"); do
  awk -v f=" $f()" 'index($0, f) == 0' "$TMP/lista" > "$TMP/lista2" && mv "$TMP/lista2" "$TMP/lista"
done

if [ "$(consulta "select exists (select 1 from information_schema.columns where table_schema='public' and table_name='organizacoes' and column_name='drive_rotas')")" = t ] \
  && [ "$(consulta "select exists (select 1 from public.organizacoes where drive_rotas is not null)")" = t ]; then
  falha "há escritório na entrega nova. Se todos ainda estiverem em 'preparando', desista (Parte 2 do guia) e tente de novo. Se algum já foi ligado, não dá mais para voltar: pause-o e chame a engenharia."
fi
if grep -q ' FUNCTION public xml_monitor_na_pasta(' "$TMP/tudo"; then echo "ATENÇÃO: esta cópia já é da V1. Ela não traz a versão anterior."; fi
echo "Feito depois da cópia, que vai se perder e precisa ser refeito:"
CORTE=$(sed -n 's/^; Archive created at //p' "$TMP/tudo")
[ -n "$CORTE" ] || falha "a cópia não informa a data."
consulta "select '  ' || o.nome || ' | ' || x.que from public.organizacoes o join (
            select org_id, 'pedido ' || origem || ' ' || to_char(competencia, 'MM/YYYY') as que, criado_em from public.xml_agendamentos
            union all select org_id, 'empresa ' || nome, criado_em from public.xml_empresas
            union all select org_id, 'empresa da NFS-e ' || nome, criado_em from public.xml_nfse_empresas
            union all select org_id, 'login do ATF ' || login, criado_em from public.xml_acessos
            union all select org_id, 'certificado', criado_em from public.xml_nfse_certificados
            union all select id, 'o próprio escritório', criado_em from public.organizacoes) x on x.org_id = o.id
          where x.criado_em >= '$CORTE' order by 1"
if [ -z "${BANCO_CONFIRMADO:-}" ]; then
  printf 'O robô e o envio precisam estar parados. Para devolver a cópia, digite VOLTAR: '; read -r OK </dev/tty
  [ "$OK" = VOLTAR ] || falha "nada foi alterado."
fi
for parte in pre-data data post-data; do
  pg_restore --use-list="$TMP/lista" --section=$parte --file="$TMP/$parte.sql" "$ARQUIVO" || falha "a cópia está danificada, ou falta espaço em $TMP. Nada foi alterado."
done
guardar antes-da-volta
echo "O banco de agora ficou guardado em $GUARDADA"
{
  echo '\o /dev/null'
  echo "set lock_timeout = '${BANCO_ESPERA:-30s}';"
  cat <<'SQL'
set client_min_messages = warning;
create temp table orgs_v1 as select id, nome, ativo from public.organizacoes;
create temp table perfis_v1 as select id, email, papel::text as papel, ativo from public.perfis;
create temp table contas_v1 as
  select c.conrelid::regclass::text as tabela, a.attname as coluna, c.confdeltype = 'c' as apaga, c.confrelid::regclass::text as de
    from pg_constraint c join pg_attribute a on a.attrelid = c.conrelid and a.attnum = c.conkey[1]
   where c.contype = 'f' and c.connamespace = 'public'::regnamespace and c.confrelid in ('auth.users'::regclass, 'public.perfis'::regclass);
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
  for r in select p.oid::regprocedure as nome from pg_proc p where p.pronamespace = 'public'::regnamespace and p.prorettype <> 'event_trigger'::regtype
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
  cat "$TMP/pre-data.sql" "$TMP/data.sql"
  cat <<'SQL'
-- Conta apagada depois da cópia: o mesmo que apagá-la faria. Sem isto, as chaves não fecham e a volta nunca passaria.
do $$
declare r record; v_ref text;
begin
  for r in select t.* from pg_temp.contas_v1 t join pg_attribute a on a.attrelid = to_regclass('public.' || replace(t.tabela, 'public.', '')) and a.attname = t.coluna
            order by t.apaga desc loop
    v_ref := case when r.de = 'auth.users' then r.de else 'public.' || replace(r.de, 'public.', '') end;
    execute format(case when r.apaga then 'delete from public.%1$s x where x.%2$I is not null and not exists (select 1 from %3$s u where u.id = x.%2$I)'
                        else 'update public.%1$s x set %2$I = null where x.%2$I is not null and not exists (select 1 from %3$s u where u.id = x.%2$I)' end,
                   replace(r.tabela, 'public.', ''), r.coluna, v_ref);
  end loop;
end $$;
SQL
  cat "$TMP/post-data.sql"
  cat <<'SQL'
\o
select '  escritório ' || o.nome || case when v.ativo then ': reative' else ': SUSPENDA de novo' end
  from public.organizacoes o join pg_temp.orgs_v1 v using (id) where v.ativo <> o.ativo
union all
select '  usuário ' || p.email || case when v.ativo <> p.ativo and v.ativo then ': reative' when v.ativo <> p.ativo then ': DESATIVE de novo'
                                       else ': volte o papel para ' || v.papel end
  from public.perfis p join pg_temp.perfis_v1 v using (id) where v.ativo <> p.ativo or v.papel <> p.papel::text
union all
select '  usuário ' || v.email || ': criado depois da cópia. Apague a conta em Supabase > Authentication e cadastre de novo'
  from pg_temp.perfis_v1 v join auth.users u using (id) where not exists (select 1 from public.perfis p where p.id = v.id)
order by 1;
\o /dev/null
SQL
  echo "notify pgrst, 'reload schema';"
} > "$TMP/volta.sql"
psql -X -q -At -v ON_ERROR_STOP=1 --single-transaction -f "$TMP/volta.sql" > "$TMP/refazer" || falha "a volta não foi feita, e o banco continua como estava. Chame a engenharia."
echo "O banco voltou ao que era em $CORTE."
if [ -s "$TMP/refazer" ]; then echo "ANTES de religar o robô, refaça no portal:"; cat "$TMP/refazer"; fi
