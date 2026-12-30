-- Monitores na pasta da Domínio, parte do portal (7c-e). A entrega continua trancada: quem abre é a migração seguinte.
-- 1. A empresa que só tem monitor ganha pasta pelo CNPJ, como a que só tem NFS-e.
-- 2. "Entregar este mês" (PO-78-45): o que o escritório apagou, e o que ainda não foi, volta para a pasta.
-- 3. O portal passa a dizer o que não entrou na pasta, e por quê.
-- 4. Nota cancelada que chegou em duas versões deixa de ser pedida à LotiVisse.
-- Aplicar depois da 20261231150000. O robô funciona com ou sem ela.
begin;
set local lock_timeout = '5s';

-- ------------------------------------------------------------------------------------------------ a empresa que só tem monitor
-- Interna: as empresas de cada monitor, nos escritórios em que a entrega de algum monitor já foi preparada
create or replace function public.xml_monitor_empresas() returns table (org_id uuid, origem text, cnpj text, nome text, codigo text)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select m.* from (
    select r.org_id, 'nfe_recebidas', r.cnpj, r.nome, btrim(r.codigo) from public.xml_nfe_monitor r
    union all select s.org_id, 'nfe_emitidas', s.cnpj, s.nome, btrim(s.codigo) from public.xml_nfe_emit_monitor s
    union all select c.org_id, 'nfce_monitor', c.cnpj, c.nome, btrim(c.codigo) from public.xml_nfce_monitor c) m(org_id, origem, cnpj, nome, codigo)
    join public.organizacoes o on o.id = m.org_id and o.drive_rotas ?| array['nfe_recebidas', 'nfe_emitidas', 'nfce_monitor'];
$$;

-- Interna: a identidade da pasta (inscrição ou, sem ela, o CNPJ da NFS-e ou de um monitor) está no cadastro do escritório.
create or replace function public.xml_pasta_no_cadastro(p_org uuid, p_ie text) returns boolean
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select exists (select 1 from public.xml_empresas e where e.org_id = p_org and e.ie = p_ie)
      or exists (select 1 from public.xml_nfse_empresas n where n.org_id = p_org and n.cnpj = p_ie)
      or p_ie ~ '^[0-9]{14}$' and exists (select 1 from public.xml_monitor_empresas() m where m.org_id = p_org and m.cnpj = p_ie);
$$;

create or replace function public.xml_pastas_portal() returns table (
  org_id uuid, escritorio text, ie text, cnpj text, empresa text, no_cadastro boolean, codigo_cadastro text, codigo text, apelido text,
  nome_pasta text, renomear_de text, confirmada_nome text, confirmada_em timestamptz, entregue boolean, esperando integer, codigo_de text,
  codigo_de_removida boolean, pode_mudar boolean)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with quem as (select public.sou_admin() as admin, public.minha_org() as org),
  orgs as (select o.id, o.nome, q.admin, o.drive_rotas ? 'nfse_nacional' as nfse from quem q join public.organizacoes o on q.admin or o.id = q.org
            where o.drive_rotas ?| array['sefaz_pb', 'nfse_nacional']),
  monitores as materialized (  -- a que só tem monitor aparece pelo CNPJ. O nome e o código são os do primeiro monitor que os tem
    select m.org_id, m.cnpj, (array_agg(m.nome order by m.nome = '', m.ordem))[1] as nome, (array_agg(m.codigo order by m.codigo = '', m.ordem))[1] as codigo
      from (select x.*, array_position(array['nfe_recebidas', 'nfe_emitidas', 'nfce_monitor'], x.origem) as ordem from public.xml_monitor_empresas() x) m join orgs o on o.id = m.org_id
     where not exists (select 1 from public.xml_empresas e where e.org_id = m.org_id and e.cnpj = m.cnpj) group by 1, 2),
  -- uma leitura só dos pedidos, e não uma por empresa: no dia da ativação nenhuma tem pasta
  pedidos as materialized (
    select t.org_id, t.ie, count(*)::integer as n, max(t.nome) as nome from public.xml_tarefas t join orgs o on o.id = t.org_id
     where t.status = 'entregando' and (o.nfse or t.ie ~ '^[0-9]{9}$') group by t.org_id, t.ie),
  notas as materialized (  -- a pasta em que entra a NFS-e de cada CNPJ
    select c.org_id, c.cnpj, r.ie, r.motivo from (
      select n.org_id, n.cnpj from public.xml_nfse_empresas n join orgs o on o.id = n.org_id and o.nfse
      union select t.org_id, t.ie from pedidos t where t.ie ~ '^[0-9]{14}$') c cross join lateral public.xml_pasta_da_nfse(c.org_id, c.cnpj) r),
  esperando as (
    select t.org_id, coalesce(n.ie, t.ie) as ie, sum(t.n)::integer as n, max(t.nome) as nome
      from pedidos t left join notas n on n.org_id = t.org_id and n.cnpj = t.ie group by 1, 2),
  identidades as (
    select e.org_id, e.ie from public.xml_empresas e join orgs o on o.id = e.org_id
    union select n.org_id, n.ie from notas n
    union select m.org_id, m.cnpj from monitores m
    union select p.org_id, p.ie from public.xml_pastas_entrega p join orgs o on o.id = p.org_id
           where exists (select 1 from public.xml_pasta_meses m where m.pasta_id = p.id)
    union select t.org_id, t.ie from esperando t)
  select i.org_id, o.nome, i.ie, coalesce(e.cnpj, x.cnpj, k.cnpj, ''), coalesce(e.nome, x.nome, k.nome, p.apelido, t.nome, ''), e.id is not null or x.id is not null or k.cnpj is not null,
         c.codigo, p.codigo, p.apelido, p.nome, coalesce(p.renomear_de, ''), p.confirmada_nome, p.confirmada_em, m.tem, coalesce(t.n, 0), r.nome,
         coalesce(r.removida, false), (o.admin or not m.tem) and n.motivo is distinct from 'nfse_codigo'
    from identidades i join orgs o on o.id = i.org_id
    left join public.xml_empresas e on e.org_id = i.org_id and e.ie = i.ie
    left join public.xml_nfse_empresas x on x.org_id = i.org_id and x.cnpj = i.ie
    left join monitores k on k.org_id = i.org_id and k.cnpj = i.ie
    left join notas n on n.org_id = i.org_id and n.cnpj = i.ie and n.ie = i.ie
    left join public.xml_pastas_entrega p on p.org_id = i.org_id and p.ie = i.ie
    cross join lateral (select coalesce(e.codigo, nullif(x.codigo, ''), k.codigo, '') as codigo) c
    cross join lateral (select exists (select 1 from public.xml_pasta_meses y where y.pasta_id = p.id) as tem) m
    left join esperando t on p.id is null and t.org_id = i.org_id and t.ie = i.ie
    -- de quem é a pasta que já usa o código do cadastro desta empresa (PO-78-35). A que nasceu pelo CNPJ dela não é de outra
    left join lateral (select y.nome, not z.tem as removida
                         from public.xml_pastas_entrega y cross join lateral (select public.xml_pasta_no_cadastro(y.org_id, y.ie) as tem) z
                        where p.id is null and y.org_id = i.org_id and y.ie is distinct from e.cnpj and lower(y.codigo) = lower(btrim(c.codigo))
                          and (z.tem or public.xml_pasta_pedidos(y.org_id, y.ie) > 0 or exists (select 1 from public.xml_pasta_meses w where w.pasta_id = y.id))) r on true
   order by o.nome, 5, i.ie;
$$;

create or replace function public.xml_pasta_nomear(p_org uuid, p_ie text, p_codigo text, p_apelido text, p_visto text, p_assumir boolean default false)
returns text language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
  v_admin boolean := public.sou_admin(); v_pasta public.xml_pastas_entrega; v_outra public.xml_pastas_entrega; v_entregue boolean; v_quem public.perfis; v_nome_de_quem text;
  v_codigo text := normalize(btrim(p_codigo), nfc); v_apelido text := normalize(btrim(p_apelido), nfc); v_nome text := v_codigo || '-' || v_apelido;
begin
  if not v_admin and p_org is distinct from public.minha_org() then return 'sem_empresa'; end if;
  perform pg_advisory_xact_lock(hashtextextended('entrega:' || p_org::text, 0));
  perform 1 from public.organizacoes o where o.id = p_org and case when p_ie ~ '^[0-9]{14}$' then o.drive_rotas ?| array['nfse_nacional', 'nfe_recebidas', 'nfe_emitidas', 'nfce_monitor'] else o.drive_rotas ?| array['sefaz_pb', 'nfse_nacional'] end;
  if not found then return 'sem_empresa'; end if;
  select p.* into v_pasta from public.xml_pastas_entrega p where p.org_id = p_org and p.ie = p_ie for update;
  if v_pasta.id is null and public.xml_pasta_pedidos(p_org, p_ie) = 0
     and not public.xml_pasta_no_cadastro(p_org, p_ie) then return 'sem_empresa'; end if;
  -- pelo CNPJ só a empresa sem inscrição: com ela, a NFS-e vai para a pasta da inscrição
  if v_pasta.id is null and p_ie ~ '^[0-9]{14}$' and (select r.ie <> p_ie or r.motivo <> 'sem_pasta' from public.xml_pasta_da_nfse(p_org, p_ie) r) then return 'sem_empresa'; end if;
  if coalesce(v_pasta.nome, '') is distinct from p_visto then return 'mudou'; end if;
  if v_nome = v_pasta.nome and v_codigo = v_pasta.codigo then return 'ok'; end if;
  if v_pasta.id is null then  -- a que nasceu pelo CNPJ desta empresa, se é a do código ou se a inscrição é a única
    select p.* into v_pasta from public.xml_empresas e join public.xml_pastas_entrega p on p.org_id = e.org_id and p.ie = e.cnpj and p.ie ~ '^[0-9]{14}$'
     where e.org_id = p_org and e.ie = p_ie and (lower(p.codigo) = lower(v_codigo)
       or (select count(*) from public.xml_empresas y where y.org_id = p_org and y.cnpj = e.cnpj) = 1) for update of p;
  end if;

  -- a empresa que saiu do cadastro sem entrega nem pedido não segura o código nem o nome
  delete from public.xml_pastas_entrega p where p.org_id = p_org and p.ie <> p_ie and (lower(p.codigo) = lower(v_codigo) or lower(p.nome) = lower(v_nome))
     and not exists (select 1 from public.xml_pasta_meses m where m.pasta_id = p.id)
     and p.id is distinct from v_pasta.id and not public.xml_pasta_no_cadastro(p_org, p.ie) and public.xml_pasta_pedidos(p_org, p.ie) = 0;
  select p.* into v_outra from public.xml_pastas_entrega p where p.org_id = p_org and p.ie <> p_ie and p.id is distinct from v_pasta.id and lower(p.codigo) = lower(v_codigo) for update;
  if v_outra.id is not null then
    if not v_admin or v_pasta.id is not null or public.xml_pasta_pedidos(p_org, v_outra.ie) > 0
       or public.xml_pasta_no_cadastro(p_org, v_outra.ie) then return 'codigo_repetido'; end if;
    if not coalesce(p_assumir, false) then return 'codigo_de_removida'; end if;
    v_pasta := v_outra;
  end if;
  v_entregue := exists (select 1 from public.xml_pasta_meses m where m.pasta_id = v_pasta.id);
  if v_entregue and not v_admin and (v_nome, v_codigo) is distinct from (v_pasta.nome, v_pasta.codigo) then return 'so_lotivisse'; end if;
  -- sem pasta, o robô para antes de qualquer efeito: a primeira confirmação não precisa esperar por ele
  if v_pasta.id is not null and exists (select 1 from public.xml_publicadores r where r.org_id = p_org and r.ate > clock_timestamp()) then return 'ocupado'; end if;
  if exists (select 1 from public.xml_pastas_entrega p where p.org_id = p_org and p.id is distinct from v_pasta.id and lower(p.nome) = lower(v_nome)) then
    return 'nome_repetido';
  end if;
  if exists (select 1 from public.xml_pastas_entrega p where p.org_id = p_org and p.id is distinct from v_pasta.id and p.renomear_de <> ''
                and (lower(p.renomear_de) = lower(v_nome) or starts_with(lower(p.renomear_de), lower(v_codigo) || '-'))) then return 'aguarda_renomear'; end if;

  select q.* into v_quem from public.perfis q where q.id = auth.uid();
  -- o escritório vê este nome: quem é da LotiVisse e não tem nome no perfil não expõe o e-mail
  v_nome_de_quem := coalesce(nullif(v_quem.nome, ''), case when v_admin then 'LotiVisse' else v_quem.email end, '');
  if v_pasta.id is null then
    insert into public.xml_pastas_entrega (org_id, ie, codigo, apelido, confirmada_por, confirmada_nome, nfse_cnpj)
    values (p_org, p_ie, v_codigo, v_apelido, v_quem.id, v_nome_de_quem, substring(p_ie from '^[0-9]{14}$'));
    return 'ok';
  end if;
  update public.xml_pastas_entrega p set ie = p_ie, codigo = v_codigo, apelido = v_apelido, confirmada_por = v_quem.id,
         confirmada_nome = v_nome_de_quem, confirmada_em = clock_timestamp(),
         -- o nome que a pasta tem hoje no Drive, se não é o novo
         renomear_de = case when v_entregue and coalesce(nullif(p.renomear_de, ''), p.nome) <> v_nome then coalesce(nullif(p.renomear_de, ''), p.nome) else '' end
   where p.id = v_pasta.id;
  -- as pastas já criadas continuam as mesmas, pelo identificador
  update public.xml_pastas_drive d set caminho = 'Empresas/' || v_nome || substr(d.caminho, length('Empresas/' || v_pasta.nome) + 1)
   where d.org_id = p_org and starts_with(d.caminho || '/', 'Empresas/' || v_pasta.nome || '/');
  update public.xml_pastas_drive d set caminho = 'Consulta NFS-e/' || v_nome || substr(d.caminho, length('Consulta NFS-e/' || v_pasta.nome) + 1)
   where d.org_id = p_org and starts_with(d.caminho || '/', 'Consulta NFS-e/' || v_pasta.nome || '/');
  update public.xml_pastas_drive d set caminho = 'Consulta Monitor Fiscal/' || v_nome || substr(d.caminho, length('Consulta Monitor Fiscal/' || v_pasta.nome) + 1)
   where d.org_id = p_org and starts_with(d.caminho || '/', 'Consulta Monitor Fiscal/' || v_pasta.nome || '/');
  return 'ok';
exception when check_violation or not_null_violation then return 'invalido';
end $$;

-- Para a mesma tela: as empresas que só têm monitor. `codigos`: os que os monitores dizem, quando são diferentes. `completar`: a empresa do cadastro
-- com o mesmo nome ou código e sem CNPJ. É provavelmente a mesma, e completar o CNPJ evita duas pastas
create or replace function public.xml_pastas_monitor_portal() returns table (org_id uuid, cnpj text, codigos text[], completar text)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with quem as (select public.sou_admin() as admin, public.minha_org() as org)
  select m.org_id, m.cnpj, coalesce(array_agg(distinct m.codigo) filter (where m.codigo <> ''), '{}'),
         coalesce((select min(e.nome) from public.xml_empresas e where e.org_id = m.org_id and e.cnpj = ''
                     and (lower(btrim(e.nome)) = any(array_agg(lower(btrim(m.nome)))) or btrim(e.codigo) <> '' and lower(btrim(e.codigo)) = any(array_agg(lower(m.codigo))))), '')
    from public.xml_monitor_empresas() m join quem q on q.admin or m.org_id = q.org
   where not exists (select 1 from public.xml_empresas e where e.org_id = m.org_id and e.cnpj = m.cnpj)
   group by m.org_id, m.cnpj order by 1, 2;
$$;

-- ------------------------------------------------------------------------------------------------ entregar este mês
create table if not exists public.xml_monitor_pedidos (
  id           uuid primary key default gen_random_uuid(),
  org_id       uuid not null references public.organizacoes(id) on delete cascade,
  origem       text not null check (origem in ('nfe_recebidas', 'nfe_emitidas', 'nfce_monitor')),
  cnpj         text not null check (cnpj ~ '^[0-9]{14}$'),
  competencia  date not null check (extract(day from competencia) = 1),
  criado_em    timestamptz not null default clock_timestamp(),  -- só volta o que foi entregue antes disto
  pedido_por   uuid references public.perfis(id) on delete set null,
  pedido_nome  text not null default '',
  encerrado_em timestamptz,
  desfecho     text not null default '' check (desfecho in ('', 'atendido', 'parou')),
  entregues    integer not null default 0,   -- notas que entraram ou voltaram para a pasta
  pendentes    integer not null default 0,   -- as que não entraram: aparecem em Pastas no Drive, com o motivo
  no_atf       integer not null default 0,   -- as que o escritório apagou e que vieram do ATF: só voltam com pedido do ATF
  nao_voltaram integer not null default 0,   -- arquivos que o sistema não tem mais, nem na lixeira do Drive
  incompleto   boolean not null default false,  -- fechou pelo prazo de um dia, com parte do mês sem conferir
  andamento    jsonb not null default '{}',  -- do robô: até onde conferiu o que foi apagado, para não recomeçar a cada passada
  check ((encerrado_em is null) = (desfecho = ''))
);
create unique index if not exists xml_monitor_pedidos_aberto_idx on public.xml_monitor_pedidos (org_id, origem, cnpj, competencia) where encerrado_em is null;
create index if not exists xml_monitor_pedidos_empresa_idx on public.xml_monitor_pedidos (org_id, origem, cnpj, criado_em desc);
alter table public.xml_monitor_pedidos enable row level security;
revoke all on public.xml_monitor_pedidos from public, anon, authenticated, service_role;

-- Interna: por que a empresa não pode pedir agora, ou vazio
create or replace function public.xml_monitor_entrega_situacao(p_org uuid, p_origem text, p_cnpj text) returns text
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select case when not o.ativo then 'suspenso'
              when coalesce(o.drive_rotas->>p_origem, '') in ('', 'preparando') then 'desligada'
              when o.drive_rotas->>p_origem <> 'nova' or o.drive_rotas->>'sefaz_pb' is distinct from 'nova' then 'pausada'
              when not exists (select 1 from public.xml_pastas_entrega p where p.org_id = p_org
                                 and (p.ie = p_cnpj or p.ie in (select e.ie from public.xml_empresas e where e.org_id = p_org and e.cnpj = p_cnpj))) then 'sem_pasta'
              else '' end
    from public.organizacoes o where o.id = p_org;
$$;

-- Devolve 'ok', 'ja_pedido', 'sem_empresa', 'invalido' ou a situação acima
create or replace function public.xml_monitor_pedir(p_org uuid, p_origem text, p_cnpj text, p_mes date) returns text
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_admin boolean := public.sou_admin(); v_situacao text; v_quem public.perfis;
begin
  if auth.uid() is null or not v_admin and p_org is distinct from public.minha_org() then return 'sem_empresa'; end if;
  if p_mes is null or extract(day from p_mes) <> 1 or p_mes < date '2006-01-01' or p_mes > (clock_timestamp() at time zone 'America/Fortaleza')::date then return 'invalido'; end if;
  perform 1 from public.organizacoes o where o.id = p_org for share;  -- a suspensão no mesmo instante vê o pedido, ou o pedido vê a suspensão
  if not exists (select 1 from public.xml_monitor_empresas() m where m.org_id = p_org and m.origem = p_origem and m.cnpj = p_cnpj) then return 'sem_empresa'; end if;
  v_situacao := public.xml_monitor_entrega_situacao(p_org, p_origem, p_cnpj);
  if v_situacao <> '' then return v_situacao; end if;
  select q.* into v_quem from public.perfis q where q.id = auth.uid();
  insert into public.xml_monitor_pedidos (org_id, origem, cnpj, competencia, pedido_por, pedido_nome)
  values (p_org, p_origem, p_cnpj, p_mes, v_quem.id, coalesce(nullif(v_quem.nome, ''), case when v_admin then 'LotiVisse' else v_quem.email end, ''))
  on conflict (org_id, origem, cnpj, competencia) where encerrado_em is null do nothing;
  return case when found then 'ok' else 'ja_pedido' end;
end $$;

-- O que a tela da empresa mostra: a situação, as pastas em que as notas entram, as inscrições ainda sem pasta e os últimos pedidos
create or replace function public.xml_monitor_entrega(p_org uuid, p_origem text, p_cnpj text) returns jsonb
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select jsonb_build_object('situacao', public.xml_monitor_entrega_situacao(p_org, p_origem, p_cnpj),
    'pastas', coalesce((select jsonb_agg(p.nome order by p.nome) from public.xml_pastas_entrega p where p.org_id = p_org
      and (p.ie = p_cnpj or p.ie in (select e.ie from public.xml_empresas e where e.org_id = p_org and e.cnpj = p_cnpj))), '[]'::jsonb),
    'sem_pasta', coalesce((select jsonb_agg(e.ie order by e.ie) from public.xml_empresas e where e.org_id = p_org and e.cnpj = p_cnpj
      and not exists (select 1 from public.xml_pastas_entrega p where p.org_id = p_org and p.ie = e.ie)), '[]'::jsonb),
    'pedidos', coalesce((select jsonb_agg(to_jsonb(x) - 'org_id' - 'origem' - 'cnpj' - 'pedido_por' - 'andamento' order by x.criado_em desc) from (select * from public.xml_monitor_pedidos k
      where k.org_id = p_org and k.origem = p_origem and k.cnpj = p_cnpj order by k.criado_em desc limit 5) x), '[]'::jsonb))
   where (public.sou_admin() or p_org = public.minha_org())
     and exists (select 1 from public.xml_monitor_empresas() m where m.org_id = p_org and m.origem = p_origem and m.cnpj = p_cnpj);
$$;

create or replace function public.xml_monitor_pedido_andar(p_org uuid, p_reserva uuid, p_pedido uuid, p_andamento jsonb) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  update public.xml_monitor_pedidos k set andamento = p_andamento where k.id = p_pedido and k.org_id = p_org and k.encerrado_em is null;
  return found;
end $$;

-- O robô conferiu o mês inteiro. Quantas entraram se vê na pasta, e não no que ele diz: ele pode ter reiniciado no meio
create or replace function public.xml_monitor_pedido_fechar(p_org uuid, p_reserva uuid, p_pedido uuid, p_pendentes integer, p_incompleto boolean) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  update public.xml_monitor_pedidos k set encerrado_em = clock_timestamp(), desfecho = 'atendido', pendentes = p_pendentes, incompleto = p_incompleto,
         no_atf = coalesce((k.andamento->>'no_atf')::integer, 0), nao_voltaram = coalesce((k.andamento->>'nao_voltaram')::integer, 0),
         entregues = (select count(distinct i->>'id') from public.xml_pastas_entrega p join public.xml_publicacoes a on a.pasta_id = p.id cross join jsonb_array_elements(a.itens) i
           where p.org_id = k.org_id and (p.ie = k.cnpj or p.ie in (select e.ie from public.xml_empresas e where e.org_id = k.org_id and e.cnpj = k.cnpj))
             and a.competencia = k.competencia and a.estado = 'publicada' and a.publicada_em >= k.criado_em and i->>'id' like 'nota:%'
             and a.servico = case k.origem when 'nfe_recebidas' then 'mon_recebidas' when 'nfe_emitidas' then 'mon_emitidas' else 'mon_nfce' end)
   where k.id = p_pedido and k.org_id = p_org and k.encerrado_em is null;
  return true;
end $$;

-- Suspender o escritório ou pausar a entrega encerra o pedido: ninguém o atenderia, e "já pedido" ficaria na tela para sempre. Depois, é pedir de novo
create or replace function public.xml_monitor_pedidos_parar() returns trigger
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  update public.xml_monitor_pedidos k set encerrado_em = clock_timestamp(), desfecho = 'parou'
   where k.org_id = new.id and k.encerrado_em is null
     and (not new.ativo or new.drive_rotas->>'sefaz_pb' is distinct from 'nova' or new.drive_rotas->>k.origem is distinct from 'nova');
  return null;
end $$;
drop trigger if exists xml_monitor_pedidos_parar on public.organizacoes;
create trigger xml_monitor_pedidos_parar after update of ativo, drive_rotas on public.organizacoes
  for each row when (old.ativo is distinct from new.ativo or old.drive_rotas is distinct from new.drive_rotas) execute function public.xml_monitor_pedidos_parar();

-- Com o pedido aberto, o mês inteiro entra, para todas as inscrições, mesmo sem nota nenhuma: é o robô que o encerra
create or replace function public.xml_monitor_meses(p_org uuid) returns jsonb
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with r as (
    select x.origem, x.tipo, (o.drive_rotas_desde->>x.origem)::timestamptz as desde from public.organizacoes o
      cross join (values ('nfe_recebidas', 'nfe_entrada'), ('nfe_emitidas', 'nfe_saida'), ('nfce_monitor', 'nfce')) x(origem, tipo)
     where o.id = p_org and o.ativo and o.drive_rotas->>'sefaz_pb' = 'nova' and o.drive_rotas->>x.origem = 'nova'),
  notas as (  -- só o resumo não conta, mas o mês aparece: a carta de correção pode ser de nota que o ATF trouxe
    select 'nfe_recebidas' as origem, v.cnpj, substr(n.chave, 3, 4) as mes, 0::bigint as paradas, max(greatest(n.pronta_em, n.encontrada_em, v.vista_em)) filter (where n.completa) as ultima,
           count(*) as n, count(*) filter (where n.situacao = 'autorizada') as valem, count(*) filter (where n.situacao = 'cancelada') as canceladas
      from public.xml_nfe_notas_empresas v join public.xml_nfe_notas n on n.org_id = v.org_id and n.chave = v.chave where v.org_id = p_org group by 2, 3
    union all
    select 'nfe_emitidas', n.cnpj, substr(n.chave, 3, 4), 0, max(greatest(n.pronta_em, n.encontrada_em)) filter (where n.xml_pronto),
           count(*), count(*) filter (where n.situacao = 'autorizada'), count(*) filter (where n.situacao = 'cancelada')
      from public.xml_nfe_emit_notas n where n.org_id = p_org group by 2, 3
    union all
    select 'nfce_monitor', n.cnpj, substr(n.chave, 3, 4), count(*) filter (where public.xml_nfce_parada(n) <> ''), max(greatest(n.pronta_em, n.encontrada_em)) filter (where n.xml_pronto),
           count(*), count(*) filter (where n.situacao = 'autorizada'), count(*) filter (where n.situacao = 'cancelada')
      from public.xml_nfce_notas n where n.org_id = p_org group by 2, 3),
  tratadas as (select e.origem, e.cnpj, e.competencia, count(*) as n, max(e.gravado_em) as ultima from public.xml_monitor_entregas e where e.org_id = p_org group by 1, 2, 3),
  pedidos as (  -- só o que terminou depois da ligação
    select r.origem, e.cnpj, date_trunc('month', g.data_inicio)::date as mes, array_agg(distinct t.ie order by t.ie) as ies
      from r join public.xml_tarefas t on t.org_id = p_org and t.status in ('concluido', 'sem_notas') and r.tipo = any(t.tipos) and t.concluido_em >= r.desde
      join public.xml_agendamentos g on g.id = t.agendamento_id join public.xml_empresas e on e.org_id = p_org and e.ie = t.ie group by 1, 2, 3),
  pastas as (  -- a pasta aberta pelo CNPJ tem o CNPJ no lugar da inscrição
    select x.cnpj, string_agg(concat_ws('=', p.ie, p.monitor_cnpj), ',' order by p.ie) as pastas
      from (select e.cnpj, e.ie from public.xml_empresas e where e.org_id = p_org union select p.ie, p.ie from public.xml_pastas_entrega p where p.org_id = p_org) x
      join public.xml_pastas_entrega p on p.org_id = p_org and p.ie = x.ie group by 1)
  select coalesce(jsonb_agg(jsonb_build_object('origem', b.origem, 'cnpj', b.cnpj, 'competencia', m.mes, 'ies', a.ies, 'pedido', case when k.id is not null then jsonb_build_object('id', k.id, 'em', k.criado_em, 'vencido', k.criado_em < clock_timestamp() - interval '24 hours', 'andamento', k.andamento) end,
           'carimbo', concat_ws('|', k.id, n.n, n.valem, n.canceladas, n.paradas, n.ultima, t.n, t.ultima, f.pastas, a.ies::text)) order by k.criado_em, m.mes desc, b.origem, b.cnpj), '[]'::jsonb)
    from (select n.origem, n.cnpj, n.mes from notas n union select a.origem, a.cnpj, to_char(a.competencia, 'YYMM') from public.xml_monitor_pedidos a where a.org_id = p_org and a.encerrado_em is null) b
    join r on r.origem = b.origem
    left join notas n on n.origem = b.origem and n.cnpj = b.cnpj and n.mes = b.mes
    cross join lateral (select to_date('20' || b.mes, 'YYYYMM') as mes) m
    left join public.xml_monitor_pedidos k on k.org_id = p_org and k.origem = b.origem and k.cnpj = b.cnpj and k.competencia = m.mes and k.encerrado_em is null
    left join pedidos d on d.origem = b.origem and d.cnpj = b.cnpj and d.mes = m.mes
    left join tratadas t on t.origem = b.origem and t.cnpj = b.cnpj and t.competencia = m.mes
    left join pastas f on f.cnpj = b.cnpj
    -- o mês antigo que alguém pediu continua sendo visto enquanto houver o que não entrou: resolvido o motivo, o robô entrega sem outro pedido
    cross join lateral (select exists (select 1 from public.xml_monitor_pendencias q where q.org_id = p_org and q.origem = b.origem and q.cnpj = b.cnpj and q.competencia = m.mes)
      and exists (select 1 from public.xml_monitor_pedidos a where a.org_id = p_org and a.origem = b.origem and a.cnpj = b.cnpj and a.competencia = m.mes and a.desfecho = 'atendido') as falta) f2
    cross join lateral (select k.id is not null or f2.falta or m.mes >= date_trunc('month', r.desde at time zone 'America/Fortaleza')::date - interval '1 month' or coalesce(n.ultima >= r.desde, false) as todo) x
    cross join lateral (select case when not x.todo then d.ies end as ies) a
   where x.todo or d.ies is not null;
$$;

-- No pedido, a nota anotada como entregue que não está em pasta nenhuma (o ATF a tinha num ZIP que se perdeu) volta a ser devida
create or replace function public.xml_monitor_ler(p_org uuid, p_reserva uuid, p_origem text, p_cnpj text, p_mes date) returns jsonb
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_pastas text[];
begin
  if not public.xml_publicador_travar(p_org, p_reserva) or not exists (select 1 from public.organizacoes o where o.id = p_org and o.drive_rotas->>p_origem = 'nova') then return null; end if;
  select coalesce(array_agg(p.ie order by p.ie), '{}') into v_pastas from public.xml_pastas_entrega p
   where p.org_id = p_org and (p.ie = p_cnpj or p.ie in (select e.ie from public.xml_empresas e where e.org_id = p_org and e.cnpj = p_cnpj));
  return jsonb_build_object(
    'notas', coalesce((select jsonb_object_agg(n.chave, jsonb_build_object('presa', n.presa, 'motivo', case when o.chave is null then n.motivo else '' end, 'salva', n.salva,
        'situacao', case when c.chave is null then n.situacao else 'cancelada' end))  -- só o monitor de quem emitiu pode saber do cancelamento
      from public.xml_monitor_notas(p_org, p_origem, p_cnpj, p_mes) n left join public.xml_notas_canceladas(p_org, p_mes) c on c.chave = n.chave
      left join (  -- a NFC-e cujo XML original o ATF já entregou não depende mais do montado
        select distinct split_part(i->>'id', ':', 2) as chave from public.xml_pastas_entrega p join public.xml_publicacoes a on a.pasta_id = p.id
         cross join jsonb_array_elements(a.itens) i where p_origem = 'nfce_monitor' and p.org_id = p_org and p.ie = any(v_pastas) and a.competencia = p_mes
           and a.estado = 'publicada' and i->>'id' like 'nota:%' and (i->>'qualidade')::integer > 0) o on o.chave = n.chave), '{}'::jsonb),
    'itens', coalesce((select jsonb_object_agg(e.item, e.md5) from public.xml_monitor_entregas e
      where e.org_id = p_org and e.origem = p_origem and e.cnpj = p_cnpj and e.competencia = p_mes
        and (e.destino <> 'pasta' or not exists (select 1 from public.xml_monitor_pedidos k where k.org_id = p_org and k.origem = p_origem and k.cnpj = p_cnpj and k.competencia = p_mes and k.encerrado_em is null)
          or e.item in (select i->>'id' from public.xml_pastas_entrega p join public.xml_publicacoes a on a.pasta_id = p.id cross join jsonb_array_elements(a.itens) i
            where p.org_id = p_org and p.ie = any(v_pastas) and a.competencia = p_mes and a.estado in ('criar', 'publicada')))), '{}'::jsonb),
    'pastas', to_jsonb(v_pastas));
end $$;

-- ------------------------------------------------------------------------------------------------ o que não entrou na pasta
-- `inscricoes`: as do CNPJ, com a pasta de cada uma, para a LotiVisse indicar. Na origem "retirada", `exemplos` são as pastas em que a cancelada continua
create or replace function public.xml_monitor_pendencias_portal() returns table (org_id uuid, escritorio text, origem text, cnpj text, empresa text, competencia date, motivo text,
  quantidade integer, exemplos text[], desde timestamptz, inscricoes jsonb)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with quem as (select public.sou_admin() as admin, public.minha_org() as org)
  select x.org_id, o.nome, x.origem, x.cnpj,
         coalesce((select max(m.nome) from public.xml_monitor_empresas() m where m.org_id = x.org_id and m.cnpj = x.cnpj),
                  (select min(e.nome) from public.xml_empresas e where e.org_id = x.org_id and e.cnpj = x.cnpj and x.cnpj <> ''), ''),
         x.competencia, x.motivo, x.quantidade,
         case when x.origem = 'retirada' then coalesce((select array_agg(p.nome order by p.nome) from public.xml_pastas_entrega p where p.org_id = x.org_id and p.ie = any(x.exemplos)), '{}') else x.exemplos end,
         x.desde,
         case when x.motivo = 'monitor_inscricao' then coalesce((select jsonb_agg(jsonb_build_object('ie', e.ie, 'pasta', p.nome, 'indicada', p.monitor_cnpj is not distinct from x.cnpj) order by e.ie)
           from public.xml_empresas e left join public.xml_pastas_entrega p on p.org_id = e.org_id and p.ie = e.ie where e.org_id = x.org_id and e.cnpj = x.cnpj), '[]'::jsonb) else '[]'::jsonb end
    from quem q join public.xml_monitor_pendencias x on q.admin or x.org_id = q.org join public.organizacoes o on o.id = x.org_id
   -- "tenta de novo sozinho" só vale para o mês que o robô ainda olha: o antigo, cujo pedido foi interrompido, espera outro pedido
   where x.motivo not in ('falhou', 'recusada') or x.origem = 'retirada'
      or x.competencia >= date_trunc('month', (o.drive_rotas_desde->>x.origem)::timestamptz at time zone 'America/Fortaleza')::date - interval '1 month'
      or coalesce((select bool_or(k.desfecho <> 'parou') from public.xml_monitor_pedidos k
            where k.org_id = x.org_id and k.origem = x.origem and k.cnpj = x.cnpj and k.competencia = x.competencia), true)
   order by x.origem <> 'retirada', x.desde, x.org_id, x.cnpj, x.competencia, x.origem, x.motivo;
$$;

create or replace function public.xml_conferencias_portal() returns table (
  pasta_id uuid, org_id uuid, escritorio text, ie text, empresa text, competencia date, item text, versoes jsonb, na_pasta text,
  vale text, aplicada boolean, escolhida_nome text, escolhida_em timestamptz, criado_em timestamptz, pode_escolher boolean)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with quem as (select public.sou_admin() as admin, public.minha_org() as org)
  select p.id, p.org_id, o.nome, p.ie, coalesce(e.nome, p.nome), c.competencia, c.item,
         (select jsonb_agg((v - 'caminho' - 'origem' - 'conteudo') || jsonb_build_object('arquivo', regexp_replace(v->>'caminho', '^.*/', '')) order by n)
            from jsonb_array_elements(c.versoes) with ordinality x(v, n)),
         (select v->>'versao' from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) i cross join jsonb_array_elements(c.versoes) v
           where a.pasta_id = c.pasta_id and a.competencia = c.competencia and a.estado = 'publicada' and i->>'id' = c.item
             and (i->'conteudo', i->'qualidade', i->'situacao', i->'recebido_em') is not distinct from (v->'conteudo', v->'qualidade', v->'situacao', v->'recebido_em') limit 1),
         c.vale, c.aplicada, case when c.vale is not null then c.escolhida_nome end, case when c.vale is not null then c.escolhida_em end, c.criado_em, q.admin
    from quem q join public.organizacoes o on q.admin or o.id = q.org
    join public.xml_pastas_entrega p on p.org_id = o.id
    join public.xml_pasta_conferencias c on c.pasta_id = p.id
    left join public.xml_empresas e on e.org_id = p.org_id and e.ie = p.ie
   where c.vale is not null or extract(day from c.competencia) <> 1  -- a cancelada não vai à pasta: não há o que escolher
      or not exists (select 1 from public.xml_notas_canceladas(p.org_id, c.competencia) k where k.chave = split_part(c.item, ':', 2))
   order by c.aplicada, c.criado_em desc, c.item;
$$;

do $$
declare f text;
begin
  foreach f in array array['xml_monitor_empresas()', 'xml_monitor_entrega_situacao(uuid, text, text)', 'xml_monitor_pedidos_parar()', 'xml_pasta_no_cadastro(uuid, text)'] loop
    execute format('revoke all on function public.%s from public, anon, authenticated, service_role', f);
  end loop;
  foreach f in array array['xml_monitor_meses(uuid)', 'xml_monitor_ler(uuid, uuid, text, text, date)', 'xml_monitor_pedido_andar(uuid, uuid, uuid, jsonb)', 'xml_monitor_pedido_fechar(uuid, uuid, uuid, integer, boolean)'] loop
    execute format('revoke all on function public.%s from public, anon, authenticated, service_role', f);
    execute format('grant execute on function public.%s to service_role', f);
  end loop;
  foreach f in array array['xml_pastas_portal()', 'xml_pastas_monitor_portal()', 'xml_pasta_nomear(uuid, text, text, text, text, boolean)', 'xml_monitor_pedir(uuid, text, text, date)',
    'xml_monitor_entrega(uuid, text, text)', 'xml_monitor_pendencias_portal()', 'xml_conferencias_portal()'] loop
    execute format('revoke all on function public.%s from public, anon, authenticated, service_role', f);
    execute format('grant execute on function public.%s to authenticated', f);
  end loop;
end $$;

notify pgrst, 'reload schema';
commit;
