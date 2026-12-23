-- PO-78-37: número pulado em um salto da numeração (NFC-e e NF-e emitidas) é consultado uma vez só. O portal avisa, e um
-- usuário do escritório confirma que está ciente do salto. A confirmação fica guardada com o nome e a hora.
create table if not exists public.xml_saltos_ciencia (
  id          uuid primary key default gen_random_uuid(),
  org_id      uuid not null references public.organizacoes(id) on delete cascade,
  modelo      text not null check (modelo in ('55', '65')),
  cnpj        text not null check (cnpj ~ '^[0-9]{14}$'),
  serie       text not null check (serie ~ '^[0-9]{3}$'),
  de          integer not null,
  ate         integer not null,
  ciente_por  uuid references auth.users(id) on delete set null,
  ciente_nome text not null,                             -- o nome na hora da confirmação: continua se o usuário for removido
  ciente_em   timestamptz not null default now(),
  check (de between 1 and ate),
  unique (org_id, modelo, cnpj, serie, de, ate)
);
alter table public.xml_saltos_ciencia enable row level security;
drop policy if exists xml_saltos_ciencia_ler on public.xml_saltos_ciencia;
create policy xml_saltos_ciencia_ler on public.xml_saltos_ciencia for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));
-- Só a função xml_salto_ciente escreve
revoke all on public.xml_saltos_ciencia from public, anon, authenticated, service_role;
grant select on public.xml_saltos_ciencia to authenticated, service_role;

-- Saltos de cada série e quem já confirmou a ciência, sob as regras de acesso de quem consulta. O robô marca o número com
-- "salto" depois da consulta; com algum número do trecho ainda por consultar ("novo"), o salto não aparece. A ciência de um
-- trecho vale para os menores dentro dele (nota encontrada depois no meio); se o salto crescer, é pedida de novo.
create or replace function public.xml_saltos_numeracao(p_monitor uuid default null)
returns table (modelo text, monitor_id uuid, org_id uuid, cnpj text, nome text, serie text, de integer, ate integer,
               ciente_nome text, ciente_em timestamptz, pode_confirmar boolean)
language sql stable security invoker set search_path = '' as $$
  with series as materialized (
    select '65'::text as modelo, m.id as monitor_id, m.org_id, m.cnpj, m.nome, s.serie, s.vagos, s.vagos_estado
      from public.xml_nfce_series s join public.xml_nfce_monitor m on m.id = s.monitor_id
     where (m.id = p_monitor or (p_monitor is null and m.ativo)) and s.vagos_estado::text like '%"salto"%'
    union all
    select '55', m.id, m.org_id, m.cnpj, m.nome, s.serie, s.vagos, s.vagos_estado
      from public.xml_nfe_emit_series s join public.xml_nfe_emit_monitor m on m.id = s.monitor_id
     where (m.id = p_monitor or (p_monitor is null and m.ativo)) and s.vagos_estado::text like '%"salto"%'
  ), numeros as (
    select v.modelo, v.monitor_id, v.serie, v.n,
           v.n - row_number() over (partition by v.modelo, v.monitor_id, v.serie order by v.n) as trecho
      from (select distinct s.modelo, s.monitor_id, s.serie, unnest(s.vagos) as n from series s) v
  ), marcas as (
    select s.modelo, s.monitor_id, s.serie, e.key, coalesce(e.value->>'salto', '') = 'true' as salto,
           coalesce(e.value->>'novo', '') = 'true' as novo
      from series s cross join lateral jsonb_each(s.vagos_estado) e
  ), saltos as (
    select n.modelo, n.monitor_id, n.serie, min(n.n) as de, max(n.n) as ate
      from numeros n left join marcas k
        on k.modelo = n.modelo and k.monitor_id = n.monitor_id and k.serie = n.serie and k.key = n.n::text
     group by n.modelo, n.monitor_id, n.serie, n.trecho
    having bool_or(coalesce(k.salto, false)) and not bool_or(coalesce(k.novo, false))
  )
  select s.modelo, s.monitor_id, s.org_id, s.cnpj, s.nome, s.serie, x.de, x.ate, c.ciente_nome, c.ciente_em,
         coalesce(s.org_id = (select public.minha_org()) and not (select public.sou_admin()), false)
    from saltos x join series s on s.modelo = x.modelo and s.monitor_id = x.monitor_id and s.serie = x.serie
    left join lateral (
      select k.ciente_nome, k.ciente_em from public.xml_saltos_ciencia k
       where k.org_id = s.org_id and k.modelo = s.modelo and k.cnpj = s.cnpj and k.serie = s.serie and k.de <= x.de and k.ate >= x.ate
       order by k.ciente_em limit 1) c on true
   order by s.nome, s.modelo, s.serie, x.de
$$;
revoke all on function public.xml_saltos_numeracao(uuid) from public, anon;
grant execute on function public.xml_saltos_numeracao(uuid) to authenticated;

-- A ciência é do escritório: a LotiVisse vê, mas não confirma por ele. Só vale para um salto que existe agora, e a primeira
-- confirmação é a que fica.
create or replace function public.xml_salto_ciente(p_monitor uuid, p_serie text, p_de integer, p_ate integer)
returns boolean language plpgsql security definer set search_path = '' as $$
declare v record;
begin
  if p_monitor is null then return false; end if;
  select x.* into v from public.xml_saltos_numeracao(p_monitor) x
   where x.serie = p_serie and x.de = p_de and x.ate = p_ate and x.pode_confirmar;
  if not found then return false; end if;
  if v.ciente_em is null then
    insert into public.xml_saltos_ciencia (org_id, modelo, cnpj, serie, de, ate, ciente_por, ciente_nome)
    select v.org_id, v.modelo, v.cnpj, v.serie, v.de, v.ate, p.id, coalesce(nullif(p.nome, ''), p.email, 'Usuário do escritório')
      from public.perfis p where p.id = (select auth.uid())
    on conflict (org_id, modelo, cnpj, serie, de, ate) do nothing;
  end if;
  return true;
end $$;
revoke all on function public.xml_salto_ciente(uuid, text, integer, integer) from public, anon;
grant execute on function public.xml_salto_ciente(uuid, text, integer, integer) to authenticated;
