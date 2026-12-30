-- Spec 03, 7c-e: abre a rota dos monitores. Não liga nenhuma: cada escritório continua sendo ligado um a um.
-- Só depois do robô que conhece as três rotas e do portal com as telas (ver web/IMPLANTACAO.md).
begin;

do $$ begin
  if to_regprocedure('public.xml_monitor_entrega(uuid,text,text)') is null then
    raise exception 'Rode antes a migração 20261231160000_monitores_portal.sql.';
  end if;
end $$;

create or replace function public.xml_monitor_na_pasta() returns boolean language sql immutable set search_path = pg_catalog, pg_temp as $$ select true $$;
revoke all on function public.xml_monitor_na_pasta() from public, anon, authenticated, service_role;

-- A linha única "monitores" vira uma por monitor ativo.
create or replace function public.xml_rotas_faltando() returns table (org_id uuid, nome text, rota text, situacao text)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with ligados as (
    select m.org_id, 'nfe_recebidas' as rota from public.xml_nfe_monitor m where m.ativo
    union select m.org_id, 'nfe_emitidas' from public.xml_nfe_emit_monitor m where m.ativo
    union select m.org_id, 'nfce_monitor' from public.xml_nfce_monitor m where m.ativo
    union select e.org_id, 'nfse_nacional' from public.xml_nfse_empresas e),
  precisa as (  -- as outras dependem da do ATF
    select l.org_id, l.rota from ligados l union select l.org_id, 'sefaz_pb' from ligados l union select e.org_id, 'sefaz_pb' from public.xml_empresas e)
  select o.id, o.nome, p.rota, coalesce(nullif(o.drive_rotas->>p.rota, ''), 'antiga')
    from public.organizacoes o join precisa p on p.org_id = o.id
   where o.ativo and coalesce(o.drive_rotas->>p.rota, '') <> 'nova'
   order by o.nome, o.id, array_position(array['sefaz_pb', 'nfse_nacional', 'nfe_recebidas', 'nfe_emitidas', 'nfce_monitor'], p.rota);
$$;
revoke all on function public.xml_rotas_faltando() from public, anon, authenticated, service_role;
grant execute on function public.xml_rotas_faltando() to service_role;

notify pgrst, 'reload schema';
commit;
