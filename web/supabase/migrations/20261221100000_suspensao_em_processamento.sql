-- PO-78-28 (21/12/2026): "Suspensão em processamento". Suspender o escritório (ativo = false) bloqueia na hora o
-- acesso e todo efeito de tarefa no banco; a parte do Drive (cópia periódica na VPS) só fica completa quando o robô
-- confirma que nenhuma cópia está em curso e que a próxima já exclui o escritório. Até lá o portal mostra
-- "Suspensão em processamento"; depois, "Suspenso". Reativar ou suspender de novo recomeça a confirmação.
begin;

alter table public.organizacoes add column if not exists suspensao_efetiva_em timestamptz;

create or replace function public.organizacoes_suspensao_recomeca()
returns trigger language plpgsql set search_path = pg_catalog, pg_temp as $$
begin
  if new.ativo or new.ativo is distinct from old.ativo then
    new.suspensao_efetiva_em := null;
  end if;
  return new;
end $$;

drop trigger if exists organizacoes_suspensao_recomeca on public.organizacoes;
create trigger organizacoes_suspensao_recomeca before update on public.organizacoes
  for each row execute function public.organizacoes_suspensao_recomeca();

create or replace function public.xml_confirmar_suspensoes(p_orgs uuid[])
returns integer language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
  v_n integer;
begin
  update public.organizacoes o set suspensao_efetiva_em = clock_timestamp()
   where o.id = any(coalesce(p_orgs, '{}'::uuid[])) and not o.ativo and o.suspensao_efetiva_em is null;
  get diagnostics v_n = row_count;
  return v_n;
end $$;
revoke all on function public.xml_confirmar_suspensoes(uuid[]) from public, anon, authenticated;
grant execute on function public.xml_confirmar_suspensoes(uuid[]) to service_role;

notify pgrst, 'reload schema';
commit;
