-- PO-78-28 (22/12/2026, revisor C, P3-A): a confirmação da suspensão vale só para a suspensão que o robô conferiu.
-- Antes, reativar e suspender de novo entre a conferência e a gravação marcava "Suspenso" uma suspensão que ninguém
-- conferiu. suspensa_em identifica cada suspensão; o robô a lê antes de conferir e a devolve ao confirmar.
begin;

alter table public.organizacoes add column if not exists suspensa_em timestamptz;

create or replace function public.organizacoes_suspensao_recomeca()
returns trigger language plpgsql set search_path = pg_catalog, pg_temp as $$
begin
  if new.ativo then
    new.suspensao_efetiva_em := null;
    new.suspensa_em := null;
  elsif new.ativo is distinct from old.ativo then
    new.suspensao_efetiva_em := null;
    new.suspensa_em := clock_timestamp();
  end if;
  return new;
end $$;

drop function if exists public.xml_confirmar_suspensoes(uuid[]);
create or replace function public.xml_confirmar_suspensoes(p_orgs uuid[], p_suspensas_em timestamptz[])
returns integer language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
  v_n integer;
begin
  if cardinality(p_orgs) is distinct from cardinality(p_suspensas_em) then
    raise exception 'Cada escritório precisa da marca da sua suspensão.' using errcode = '22023';
  end if;
  -- "is not distinct from": escritório já suspenso antes desta migração não tem suspensa_em
  update public.organizacoes o set suspensao_efetiva_em = clock_timestamp()
    from unnest(p_orgs, p_suspensas_em) as c(id, suspensa_em)
   where o.id = c.id and not o.ativo and o.suspensao_efetiva_em is null
     and o.suspensa_em is not distinct from c.suspensa_em;
  get diagnostics v_n = row_count;
  return v_n;
end $$;
revoke all on function public.xml_confirmar_suspensoes(uuid[], timestamptz[]) from public, anon, authenticated;
grant execute on function public.xml_confirmar_suspensoes(uuid[], timestamptz[]) to service_role;

notify pgrst, 'reload schema';
commit;
