-- Spec 04: e-mail à LotiVisse na primeira falha de entrega (REQ-ENTREGA-008). Um por falha: enquanto ela não se resolve, não sai outro;
-- resolvida e repetida, sai de novo. Falha de um escritório tem uma linha por escritório; a da instalação inteira, uma só.
-- Rodar depois da 20261230100000. Sem o portal novo, nada é enviado.
begin;
set local lock_timeout = '5s';

create table if not exists public.xml_entrega_emails (
  id uuid primary key default gen_random_uuid(),
  codigo text not null,
  org_id uuid references public.organizacoes(id) on delete cascade, -- nulo: a falha é da instalação inteira
  desde timestamptz not null,
  reservado_em timestamptz, -- alguém está enviando; vence em 15 minutos
  enviado_em timestamptz,
  encerrado_em timestamptz  -- a falha acabou
);
create unique index if not exists xml_entrega_emails_aberto_idx on public.xml_entrega_emails
  (codigo, coalesce(org_id, '00000000-0000-0000-0000-000000000000'::uuid)) where encerrado_em is null;
alter table public.xml_entrega_emails enable row level security;
revoke all on public.xml_entrega_emails from public, anon, authenticated;

-- As falhas que pedem aviso agora: as das tarefas e a da cópia automática, que o robô informa no sinal de vida. Os prazos são os do sino (web/lib/entrega-parada.ts). Pasta sem nome e código da NFS-e têm aviso próprio.
create or replace function public.xml_entrega_falhas_abertas() returns table (codigo text, org_id uuid, desde timestamptz, empresas integer)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select f.codigo, f.dono, min(f.desde), count(distinct (f.org_id, f.ie)) filter (where f.org_id is not null)::integer
    from (select coalesce(t.entrega_falha, 'sem_noticia') as codigo, t.org_id, t.ie,
                 case when t.entrega_falha in ('conflito', 'arquivo_perdido') then t.org_id end as dono,
                 case when t.entrega_falha is null then t.entrega_vista_em else t.entrega_falha_desde end as desde
            from public.xml_tarefas t join public.organizacoes o on o.id = t.org_id and o.ativo
           where t.status = 'entregando' and coalesce(t.entrega_falha, '') not in ('sem_pasta', 'codigo_nfse')
          union all
          select r.info->'copia_drive'->>'codigo', null, null, null, (r.info->'copia_drive'->>'desde')::timestamptz
            from public.xml_robos r where r.info->'copia_drive'->>'codigo' <> '') f
   where f.desde <= clock_timestamp() - case f.codigo when 'sem_noticia' then interval '24 hours' when 'drive_fora' then interval '30 minutes'
                                                      when 'inesperada' then interval '30 minutes' when 'copia_parada' then interval '30 minutes'
         when 'danfe_pendente' then interval '30 minutes' else interval '0' end
   group by f.codigo, f.dono
$$;

-- Encerra as que acabaram e entrega a quem chamou as que faltam avisar. Duas chamadas ao mesmo tempo nunca levam a mesma.
create or replace function public.xml_entrega_emails_reservar() returns table (id uuid, codigo text, desde timestamptz, empresas integer)
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
#variable_conflict use_column
begin
  perform pg_advisory_xact_lock(hashtext('lotivisse_entrega_emails'));
  update public.xml_entrega_emails e set encerrado_em = clock_timestamp()
   where e.encerrado_em is null
     and not exists (select 1 from public.xml_entrega_falhas_abertas() f where f.codigo = e.codigo and f.org_id is not distinct from e.org_id);
  insert into public.xml_entrega_emails (codigo, org_id, desde)
  select f.codigo, f.org_id, f.desde from public.xml_entrega_falhas_abertas() f
   where not exists (select 1 from public.xml_entrega_emails e where e.encerrado_em is null and e.codigo = f.codigo and e.org_id is not distinct from f.org_id);
  return query
    with minhas as (
      update public.xml_entrega_emails e set reservado_em = clock_timestamp()
       where e.encerrado_em is null and e.enviado_em is null and coalesce(e.reservado_em, '-infinity') < clock_timestamp() - interval '15 minutes'
      returning e.id, e.codigo, e.org_id, e.desde)
    select m.id, m.codigo, m.desde, f.empresas from minhas m
      join public.xml_entrega_falhas_abertas() f on f.codigo = m.codigo and f.org_id is not distinct from m.org_id;
end $$;

-- Só o envio aceito encerra a reserva. Recusado, a próxima chamada tenta de novo.
create or replace function public.xml_entrega_emails_concluir(p_id uuid, p_enviado boolean) returns void
language sql security definer set search_path = pg_catalog, pg_temp as $$
  update public.xml_entrega_emails e set enviado_em = case when p_enviado then clock_timestamp() end, reservado_em = case when p_enviado then e.reservado_em end
   where e.id = p_id and e.enviado_em is null
$$;

revoke all on function public.xml_entrega_falhas_abertas(), public.xml_entrega_emails_reservar(), public.xml_entrega_emails_concluir(uuid, boolean)
  from public, anon, authenticated, service_role;
grant execute on function public.xml_entrega_emails_reservar(), public.xml_entrega_emails_concluir(uuid, boolean) to service_role;

notify pgrst, 'reload schema';
commit;
