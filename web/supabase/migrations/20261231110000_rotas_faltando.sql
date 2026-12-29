-- Spec 04, item 2: trava de liberação. Na entrega antiga, a NFS-e, os documentos e os monitores vão ao Drive pela cópia automática, que não
-- confirma nada por pedido. Os monitores ainda não têm entrega confirmada em rota nenhuma: aparecem sempre, até ela existir. A V1 só pode ser liberada com esta consulta vazia: select * from xml_rotas_faltando();
begin;
set local lock_timeout = '5s';

create or replace function public.xml_rotas_faltando() returns table (org_id uuid, nome text, rota text, situacao text)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select o.id, o.nome, r.rota, coalesce(nullif(o.drive_rotas->>r.rota, ''), 'antiga')
    from public.organizacoes o cross join (values ('sefaz_pb'), ('nfse_nacional'), ('monitores')) r(rota)
         cross join lateral (select exists (select 1 from public.xml_nfe_monitor m where m.org_id = o.id and m.ativo)
           or exists (select 1 from public.xml_nfe_emit_monitor m where m.org_id = o.id and m.ativo)
           or exists (select 1 from public.xml_nfce_monitor m where m.org_id = o.id and m.ativo) as ligado) monitor
   where o.ativo and coalesce(o.drive_rotas->>r.rota, '') <> 'nova'
     and case r.rota  -- as outras dependem da do ATF
       when 'monitores' then monitor.ligado
       when 'nfse_nacional' then exists (select 1 from public.xml_nfse_empresas e where e.org_id = o.id)
       else monitor.ligado or exists (select 1 from public.xml_nfse_empresas e where e.org_id = o.id)
         or exists (select 1 from public.xml_empresas e where e.org_id = o.id) end
   order by o.nome, r.rota desc;
$$;
revoke all on function public.xml_rotas_faltando() from public, anon, authenticated, service_role;
grant execute on function public.xml_rotas_faltando() to service_role;

notify pgrst, 'reload schema';
commit;
