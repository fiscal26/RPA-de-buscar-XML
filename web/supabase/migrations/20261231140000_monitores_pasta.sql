-- Spec 03, passo 7c-b (PO-78-42 a 45): o banco dos monitores na pasta da Domínio. Nada muda para nenhum escritório: as rotas dos monitores
-- só poderão ser ligadas quando o robô e o portal estiverem prontos (xml_monitor_na_pasta).
begin;
set local lock_timeout = '5s';

-- ------------------------------------------------------------------------------------------------ rotas
alter table public.organizacoes drop constraint if exists organizacoes_drive_rotas_check;
alter table public.organizacoes add constraint organizacoes_drive_rotas_check check (drive_rotas is null or coalesce(
  jsonb_typeof(drive_rotas) = 'object' and drive_rotas <> '{}'::jsonb
  and drive_rotas - array['sefaz_pb', 'nfse_nacional', 'nfe_recebidas', 'nfe_emitidas', 'nfce_monitor'] = '{}'::jsonb
  and coalesce(drive_rotas->'sefaz_pb', '"nova"') in ('"preparando"', '"nova"', '"pausada"')
  and coalesce(drive_rotas->'nfse_nacional', '"nova"') in ('"preparando"', '"nova"', '"pausada"')
  and coalesce(drive_rotas->'nfe_recebidas', '"nova"') in ('"preparando"', '"nova"', '"pausada"')
  and coalesce(drive_rotas->'nfe_emitidas', '"nova"') in ('"preparando"', '"nova"', '"pausada"')
  and coalesce(drive_rotas->'nfce_monitor', '"nova"') in ('"preparando"', '"nova"', '"pausada"'), false));
-- Quando cada origem foi ligada pela primeira vez: é o que separa a nota nova da antiga (PO-78-44)
alter table public.organizacoes add column if not exists drive_rotas_desde jsonb not null default '{}'::jsonb;

create or replace function public.xml_monitor_na_pasta() returns boolean language sql immutable set search_path = pg_catalog, pg_temp as $$ select false $$;
revoke all on function public.xml_monitor_na_pasta() from public, anon, authenticated, service_role;

create or replace function public.xml_drive_rota_mudar() returns trigger
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_origem text; v_de text; v_para text;
begin
  new.drive_rotas_desde := case when tg_op = 'UPDATE' then old.drive_rotas_desde else '{}'::jsonb end;
  foreach v_origem in array array['sefaz_pb', 'nfse_nacional', 'nfe_recebidas', 'nfe_emitidas', 'nfce_monitor'] loop
    v_de := case when tg_op = 'UPDATE' then coalesce(old.drive_rotas->>v_origem, '') else '' end;
    v_para := coalesce(new.drive_rotas->>v_origem, '');
    continue when v_de = v_para;
    -- depois de "nova" não há volta para a cópia periódica: ela recolocaria na pasta o que saiu dela
    if (v_de, v_para) not in (('', 'preparando'), ('preparando', ''), ('preparando', 'nova'), ('nova', 'pausada'), ('pausada', 'nova')) then
      raise exception 'Rota do Drive: de "%" para "%" não é permitido.', v_de, v_para;
    end if;
    if v_origem in ('nfe_recebidas', 'nfe_emitidas', 'nfce_monitor') and not public.xml_monitor_na_pasta() then
      raise exception 'Rota do Drive: a de "%" ainda não pode ser ligada.', v_origem;
    end if;
    -- todas dividem a pasta da empresa e o mesmo publicador. Pausar a do ATF para também as outras
    if v_origem <> 'sefaz_pb' and v_para = 'nova' and new.drive_rotas->>'sefaz_pb' is distinct from 'nova' then
      raise exception 'Rota do Drive: a de "%" só pode ser ligada com a do ATF em "nova".', v_origem;
    end if;
    if v_para = 'nova' and not new.drive_rotas_desde ? v_origem then
      new.drive_rotas_desde := new.drive_rotas_desde || jsonb_build_object(v_origem, clock_timestamp());
    end if;
  end loop;
  return new;
end $$;
revoke all on function public.xml_drive_rota_mudar() from public, anon, authenticated, service_role;

-- ------------------------------------------------------------------------------------------------ mês e acervo de cada origem
alter table public.xml_pasta_meses drop constraint if exists xml_pasta_meses_competencia_check;
alter table public.xml_pasta_meses add constraint xml_pasta_meses_competencia_check check (extract(day from competencia) in (1, 2, 3, 4)  -- 4: Consulta Monitor Fiscal
  or (extract(month from competencia) = 12 and extract(day from competencia) = 31));  -- 31/12: o Dossiê MEI do ano
do $$
begin
  -- só ao criar a coluna: rodar de novo marcaria como levado o acervo do ATF de um mês que o monitor abriu
  if not exists (select 1 from pg_attribute where attrelid = 'public.xml_pasta_meses'::regclass and attname = 'acervos' and not attisdropped) then
    alter table public.xml_pasta_meses add column acervos text[] not null default '{}';  -- origens cujo acervo do mês já foi levado à pasta
    update public.xml_pasta_meses set acervos = '{sefaz_pb}' where versao > 0 and extract(day from competencia) in (1, 31);
  end if;
end $$;

-- ------------------------------------------------------------------------------------------------ o que o monitor sabe da nota
-- A mesma nota recebida pode ser vista por duas empresas do escritório (transportadora, autorizada a baixar), e a tabela guarda só a primeira.
create table if not exists public.xml_nfe_notas_empresas (
  org_id   uuid not null references public.organizacoes(id) on delete cascade,
  chave    text not null check (chave ~ '^[0-9]{44}$'),
  cnpj     text not null,
  vista_em timestamptz not null default now(),
  primary key (org_id, cnpj, chave)
);
alter table public.xml_nfe_notas_empresas enable row level security;
revoke all on public.xml_nfe_notas_empresas from public, anon, authenticated, service_role;
insert into public.xml_nfe_notas_empresas (org_id, chave, cnpj, vista_em) select n.org_id, n.chave, n.cnpj, n.encontrada_em from public.xml_nfe_notas n on conflict do nothing;

-- Quando a nota ficou pronta para a pasta. O resumo de um mês antigo que ganha o XML hoje é nota nova (PO-78-44)
alter table public.xml_nfe_notas add column if not exists pronta_em timestamptz;
alter table public.xml_nfe_emit_notas add column if not exists pronta_em timestamptz;
alter table public.xml_nfce_notas add column if not exists pronta_em timestamptz;
create or replace function public.xml_nota_pronta() returns trigger
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_agora boolean; v_antes boolean := false;
begin
  if tg_table_name = 'xml_nfe_notas' then
    if tg_op = 'INSERT' then  -- roda também quando a nota já existe e o comando vira atualização: é aí que a segunda empresa aparece
      insert into public.xml_nfe_notas_empresas (org_id, chave, cnpj, vista_em) values (new.org_id, new.chave, new.cnpj, new.encontrada_em) on conflict do nothing;
    else v_antes := old.completa; end if;
    v_agora := new.completa;
  elsif tg_table_name = 'xml_nfe_emit_notas' then
    if tg_op = 'UPDATE' then v_antes := old.xml is not null; end if;
    v_agora := new.xml is not null;
  else
    if tg_op = 'UPDATE' then v_antes := old.xml_importacao is not null and old.conferencia = ''; end if;
    v_agora := new.xml_importacao is not null and new.conferencia = '';
  end if;
  if v_agora and new.pronta_em is null then  -- a que já estava pronta antes desta coluna não vira nota nova
    new.pronta_em := case when tg_op = 'INSERT' or v_antes then new.encontrada_em else clock_timestamp() end;
  end if;
  return new;
end $$;
revoke all on function public.xml_nota_pronta() from public, anon, authenticated, service_role;
do $$
declare t text;
begin
  foreach t in array array['xml_nfe_notas', 'xml_nfe_emit_notas', 'xml_nfce_notas'] loop
    execute format('drop trigger if exists xml_nota_pronta on public.%I', t);
    execute format('create trigger xml_nota_pronta before insert or update on public.%I for each row execute function public.xml_nota_pronta()', t);
  end loop;
end $$;

-- As três origens com as mesmas colunas. `presa`: não vai à pasta (só o resumo, conta que não fechou, situação ainda sem resposta)
create or replace function public.xml_monitor_notas(p_org uuid, p_origem text, p_cnpj text, p_mes date default null)
returns table (chave text, situacao text, presa boolean, numero text, serie text, valor numeric, encontrada_em timestamptz)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select n.chave, n.situacao, not n.completa or n.situacao not in ('autorizada', 'cancelada'), n.numero, n.serie, n.valor, n.encontrada_em
    from public.xml_nfe_notas_empresas v join public.xml_nfe_notas n on n.org_id = v.org_id and n.chave = v.chave
   where p_origem = 'nfe_recebidas' and v.org_id = p_org and v.cnpj = p_cnpj
     and (p_mes is null or substr(n.chave, 3, 4) = to_char(p_mes, 'YYMM'))
  union all
  select n.chave, n.situacao, not n.xml_pronto or n.situacao not in ('autorizada', 'cancelada'), n.numero::text, n.serie, n.valor, n.encontrada_em
    from public.xml_nfe_emit_notas n where p_origem = 'nfe_emitidas' and n.org_id = p_org and n.cnpj = p_cnpj
     and (p_mes is null or substr(n.chave, 3, 4) = to_char(p_mes, 'YYMM'))
  union all
  select n.chave, n.situacao, not n.xml_pronto or n.situacao not in ('autorizada', 'cancelada'), n.numero::text, n.serie, n.valor, n.encontrada_em
    from public.xml_nfce_notas n where p_origem = 'nfce_monitor' and n.org_id = p_org and n.cnpj = p_cnpj
     and (p_mes is null or substr(n.chave, 3, 4) = to_char(p_mes, 'YYMM'));
$$;

create index if not exists xml_nfe_notas_canceladas_idx on public.xml_nfe_notas (org_id, substr(chave, 3, 4)) where situacao = 'cancelada';
create index if not exists xml_nfe_emit_notas_canceladas_idx on public.xml_nfe_emit_notas (org_id, substr(chave, 3, 4)) where situacao = 'cancelada';
create index if not exists xml_nfce_notas_canceladas_idx on public.xml_nfce_notas (org_id, substr(chave, 3, 4)) where situacao = 'cancelada';
-- As canceladas do mês no escritório (PO-78-43). Só das origens já ligadas: quem não ligou o monitor não vê diferença no ATF. Pausar não faz
-- a nota voltar a valer.
create or replace function public.xml_notas_canceladas(p_org uuid, p_mes date) returns table (chave text, origem text, numero text, serie text, valor numeric)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with r as (select o.drive_rotas as rotas from public.organizacoes o where o.id = p_org)
  select distinct on (c.chave) c.* from (
    select n.chave, 'nfe_emitidas' as origem, n.numero::text, n.serie, n.valor from public.xml_nfe_emit_notas n
     where n.org_id = p_org and substr(n.chave, 3, 4) = to_char(p_mes, 'YYMM') and n.situacao = 'cancelada'
    union all
    select n.chave, 'nfce_monitor', n.numero::text, n.serie, n.valor from public.xml_nfce_notas n
     where n.org_id = p_org and substr(n.chave, 3, 4) = to_char(p_mes, 'YYMM') and n.situacao = 'cancelada'
    union all
    select n.chave, 'nfe_recebidas', n.numero, n.serie, n.valor from public.xml_nfe_notas n
     where n.org_id = p_org and substr(n.chave, 3, 4) = to_char(p_mes, 'YYMM') and n.situacao = 'cancelada') c
    join r on r.rotas->>c.origem in ('nova', 'pausada')
   order by c.chave, c.origem;
$$;

-- O que já foi tratado de cada nota do monitor, gravado junto com a decisão (7c-7). Perder o índice do robô não reabre meses antigos.
create table if not exists public.xml_monitor_entregas (
  org_id      uuid not null references public.organizacoes(id) on delete cascade,
  origem      text not null check (origem in ('nfe_recebidas', 'nfe_emitidas', 'nfce_monitor')),
  cnpj        text not null check (cnpj ~ '^[0-9]{14}$'),
  item        text not null check (item ~ '^(nota:[0-9]{44}|evento:[0-9]{44}:[0-9]+:[0-9]+)$'),
  competencia date not null check (extract(day from competencia) = 1),
  md5         text not null check (md5 ~ '^[0-9a-f]{32}$'),   -- do arquivo salvo pelo monitor: mudou, volta a ser conferido
  destino     text not null check (destino in ('pasta', 'no_zip', 'conferencia', 'cancelada', 'outra_inscricao', 'nao_destinataria')),
  gravado_em  timestamptz not null default now(),
  primary key (org_id, origem, cnpj, item)
);
create index if not exists xml_monitor_entregas_mes_idx on public.xml_monitor_entregas (org_id, origem, cnpj, competencia);
alter table public.xml_monitor_entregas enable row level security;
revoke all on public.xml_monitor_entregas from public, anon, authenticated, service_role;

-- ------------------------------------------------------------------------------------------------ de qual pasta é a nota
alter table public.xml_pastas_entrega add column if not exists monitor_cnpj text check (monitor_cnpj ~ '^[0-9]{14}$');  -- indicação da LotiVisse
create unique index if not exists xml_pastas_entrega_monitor_idx on public.xml_pastas_entrega (org_id, monitor_cnpj);

-- CNPJ com mais de uma inscrição e nota que não diz qual: a LotiVisse indica uma vez, para o CNPJ inteiro. O que já foi entregue fica onde está
create or replace function public.xml_monitor_indicar_pasta(p_org uuid, p_cnpj text, p_ie text) returns text
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_pasta uuid;
begin
  if not public.sou_admin() then raise exception 'Só a LotiVisse indica a inscrição do monitor.' using errcode = '42501'; end if;
  perform pg_advisory_xact_lock(hashtextextended('entrega:' || p_org::text, 0));
  if not exists (select 1 from public.xml_empresas e where e.org_id = p_org and e.cnpj = p_cnpj and e.ie = p_ie) then return 'sem_empresa'; end if;
  select p.id into v_pasta from public.xml_pastas_entrega p where p.org_id = p_org and p.ie = p_ie;
  if v_pasta is null then return 'sem_pasta'; end if;
  update public.xml_pastas_entrega p set monitor_cnpj = null where p.org_id = p_org and p.monitor_cnpj = p_cnpj and p.id <> v_pasta;
  update public.xml_pastas_entrega p set monitor_cnpj = p_cnpj where p.id = v_pasta;
  return 'ok';
end $$;

-- ------------------------------------------------------------------------------------------------ o que o robô lê
-- Os meses de cada monitor ligado (PO-78-44): do mês anterior à ligação em diante; antes disso, só o que recebeu nota nova depois dela ou já
-- foi levado num pedido do ATF.
create or replace function public.xml_monitor_meses(p_org uuid) returns table (origem text, cnpj text, competencia date)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with r as (
    select x.origem, (o.drive_rotas_desde->>x.origem)::timestamptz as desde from public.organizacoes o
      cross join (values ('nfe_recebidas'), ('nfe_emitidas'), ('nfce_monitor')) x(origem)
     where o.id = p_org and o.ativo and o.drive_rotas->>'sefaz_pb' = 'nova' and o.drive_rotas->>x.origem = 'nova'),
  notas as (
    select 'nfe_recebidas' as origem, v.cnpj, substr(n.chave, 3, 4) as mes, max(greatest(n.pronta_em, n.encontrada_em, v.vista_em)) as ultima
      from public.xml_nfe_notas_empresas v join public.xml_nfe_notas n on n.org_id = v.org_id and n.chave = v.chave where v.org_id = p_org and n.completa group by 2, 3
    union all select 'nfe_emitidas', n.cnpj, substr(n.chave, 3, 4), max(greatest(n.pronta_em, n.encontrada_em)) from public.xml_nfe_emit_notas n where n.org_id = p_org and n.xml_pronto group by 2, 3
    union all select 'nfce_monitor', n.cnpj, substr(n.chave, 3, 4), max(greatest(n.pronta_em, n.encontrada_em)) from public.xml_nfce_notas n where n.org_id = p_org and n.xml_pronto group by 2, 3)
  select n.origem, n.cnpj, m.mes from notas n join r on r.origem = n.origem
    cross join lateral (select to_date('20' || n.mes, 'YYYYMM') as mes) m
   where m.mes >= date_trunc('month', r.desde at time zone 'America/Fortaleza')::date - interval '1 month' or n.ultima >= r.desde
      or exists (select 1 from public.xml_monitor_entregas e where e.org_id = p_org and e.origem = n.origem and e.cnpj = n.cnpj and e.competencia = m.mes)
   order by m.mes desc, n.origem, n.cnpj;
$$;

-- Um mês de um monitor: a situação de cada nota e o que já foi tratado. Nulo: a reserva do escritório não vale mais
create or replace function public.xml_monitor_ler(p_org uuid, p_reserva uuid, p_origem text, p_cnpj text, p_mes date) returns jsonb
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return null; end if;
  return jsonb_build_object(
    'notas', coalesce((select jsonb_object_agg(n.chave, jsonb_build_object('situacao', n.situacao, 'presa', n.presa, 'numero', n.numero, 'serie', n.serie, 'valor', n.valor))
      from public.xml_monitor_notas(p_org, p_origem, p_cnpj, p_mes) n), '{}'::jsonb),
    'itens', coalesce((select jsonb_object_agg(e.item, jsonb_build_object('md5', e.md5, 'destino', e.destino)) from public.xml_monitor_entregas e
      where e.org_id = p_org and e.origem = p_origem and e.cnpj = p_cnpj and e.competencia = p_mes), '{}'::jsonb));
end $$;

-- A pasta de cada nota: {chave: inscrição que está no XML} vira {chave: {"ie", "motivo"}}. `ie`: como o robô abre a pasta (a inscrição, ou o CNPJ
-- quando a empresa não tem nenhuma). Lê a pasta uma vez só, e não uma por nota
create or replace function public.xml_monitor_pastas(p_org uuid, p_cnpj text, p_notas jsonb) returns jsonb
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with n as materialized (select e.key as chave, e.value as ie from jsonb_each_text(p_notas) e),
  c as materialized (select coalesce(array_agg(e.ie order by e.ie), '{}') as ies from public.xml_empresas e where e.org_id = p_org and e.cnpj = p_cnpj),
  sem_cnpj as (select e.ie from public.xml_empresas e where e.org_id = p_org and e.cnpj = ''),  -- cadastro incompleto: vale a inscrição do XML
  na_pasta as materialized (
    select distinct on (i->>'id') i->>'id' as item, p.ie from c
      join public.xml_pastas_entrega p on p.org_id = p_org and p.ie = any(c.ies) and cardinality(c.ies) > 1
      join public.xml_publicacoes a on a.pasta_id = p.id and a.estado in ('criar', 'publicada')
       and a.competencia in (select distinct to_date('20' || substr(n.chave, 3, 4), 'YYYYMM') from n)
      cross join jsonb_array_elements(a.itens) i where i->>'id' like 'nota:%' order by i->>'id', a.ordem),
  destino as (
    select n.chave, case when n.ie = any(c.ies) or n.ie in (select s.ie from sem_cnpj s) then n.ie when cardinality(c.ies) = 0 then p_cnpj when cardinality(c.ies) = 1 then c.ies[1]
             else coalesce(a.ie, (select p.ie from public.xml_pastas_entrega p where p.org_id = p_org and p.monitor_cnpj = p_cnpj and p.ie = any(c.ies))) end as ie
      from n cross join c left join na_pasta a on a.item = 'nota:' || n.chave)
  select coalesce(jsonb_object_agg(d.chave, jsonb_build_object('ie', d.ie, 'motivo', case when d.ie is null then 'monitor_inscricao'
           when not exists (select 1 from public.xml_pastas_entrega p where p.org_id = p_org and p.ie = d.ie) then 'sem_pasta' else '' end)), '{}'::jsonb) from destino d;
$$;

create or replace function public.xml_pasta_ler(p_org uuid, p_reserva uuid, p_ie text, p_competencia date, p_tarefa uuid default null) returns jsonb
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_pasta public.xml_pastas_entrega; v_nfse record;
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return null; end if;
  if p_ie ~ '^[0-9]{14}$' and extract(day from p_competencia) in (2, 3) then
    select * into v_nfse from public.xml_pasta_da_nfse(p_org, p_ie);
    if v_nfse.motivo <> '' then return jsonb_build_object('bloqueio', v_nfse.motivo); end if;
    update public.xml_pastas_entrega p set nfse_cnpj = p_ie where p.id = v_nfse.pasta and p.nfse_cnpj is null;
    select p.* into v_pasta from public.xml_pastas_entrega p where p.id = v_nfse.pasta;
  else
    select p.* into v_pasta from public.xml_pastas_entrega p where p.org_id = p_org and p.ie = p_ie;
  end if;
  if v_pasta.id is null then return '{"bloqueio": "sem_pasta"}'::jsonb; end if;
  return jsonb_build_object('pasta_id', v_pasta.id, 'nome', v_pasta.nome,
    'ja_refeitos', coalesce((select jsonb_agg(distinct s.servico) from public.xml_tarefas t join public.xml_agendamentos a on a.id = t.agendamento_id
      join public.xml_tarefas n on n.org_id = t.org_id and n.ie = t.ie and n.criado_em > t.suspensa_em and n.status <> 'cancelado' and n.entrega_desfecho is not null
      join public.xml_agendamentos b on b.id = n.agendamento_id and b.data_inicio = a.data_inicio
      cross join unnest(public.xml_tipos_expandidos(n.tipos)) s(servico) where t.id = p_tarefa), '[]'::jsonb),
    'versao', coalesce((select m.versao from public.xml_pasta_meses m where m.pasta_id = v_pasta.id and m.competencia = p_competencia), 0),
    'acervos', coalesce((select to_jsonb(m.acervos) from public.xml_pasta_meses m where m.pasta_id = v_pasta.id and m.competencia = p_competencia), '[]'::jsonb),
    'canceladas', case when extract(day from p_competencia) in (1, 4) then coalesce((select jsonb_object_agg(c.chave, to_jsonb(c) - 'chave')
      from public.xml_notas_canceladas(p_org, p_competencia) c), '{}'::jsonb) else '{}'::jsonb end,
    'ausentes', coalesce((select m.ausentes from public.xml_pasta_meses m where m.pasta_id = v_pasta.id and m.competencia = p_competencia), '{}'::jsonb),
    'avisos', coalesce((select m.avisos from public.xml_pasta_meses m where m.pasta_id = v_pasta.id and m.competencia = p_competencia), '{}'::jsonb),
    -- a primeira entrega do mês leva o que o acervo já tinha, menos o que só veio em pedido cancelado ou excluído
    'cancelados', coalesce((select jsonb_agg(e.caminho || '|' || e.md5) from public.xml_entregas e
      where e.org_id = p_org and e.ie = p_ie and e.competencia = p_competencia and e.estado = 'cancelada' and e.motivo in ('pedido_cancelado', 'sem_tarefa') and not e.ja_entregue), '[]'::jsonb),
    'arquivos', coalesce((select jsonb_agg(to_jsonb(a) order by a.ordem) from public.xml_publicacoes a
                           where a.pasta_id = v_pasta.id and a.competencia = p_competencia and a.estado <> 'retirada'), '[]'::jsonb),
    'conferencias', coalesce((select jsonb_object_agg(c.item, jsonb_build_object('vale', c.vale, 'aplicada', c.aplicada, 'versoes', c.versoes))
      from public.xml_pasta_conferencias c where c.pasta_id = v_pasta.id and c.competencia = p_competencia), '{}'::jsonb),
    'pastas', coalesce((select jsonb_object_agg(d.caminho, d.drive_id) from public.xml_pastas_drive d
      where d.org_id = p_org and (d.caminho in ('.', 'Empresas', 'Consulta NFS-e', 'Consulta Monitor Fiscal') or starts_with(d.caminho || '/', 'Empresas/' || v_pasta.nome || '/')
        or starts_with(d.caminho || '/', 'Consulta NFS-e/' || v_pasta.nome || '/') or starts_with(d.caminho || '/', 'Consulta Monitor Fiscal/' || v_pasta.nome || '/'))), '{}'::jsonb));
end $$;

-- ------------------------------------------------------------------------------------------------ a decisão
-- Interna: o que toda decisão confere e grava, de um pedido, de uma escolha da LotiVisse ou de um monitor. Quem chama já travou o escritório
create or replace function public.xml_pasta_gravar(p_org uuid, p_escolha boolean, p_coleta uuid, p_acervos text[], p_pasta uuid, p_competencia date,
  p_versao integer, p_arquivos jsonb, p_conferencias jsonb, p_ausentes jsonb, p_sem_original jsonb, p_avisos jsonb)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
  v_consulta constant boolean := extract(day from p_competencia) in (2, 3, 4);  -- nada sai sem dizer por quê
  v_saem jsonb; v_antes text[]; v_depois text[]; v_ficam uuid[]; v_canceladas text[] := '{}';
  c_nota constant text := '^(nota|evento|xml):';  -- não sai da pasta. Aviso resolvido e lote derivado saem
begin
  if jsonb_typeof(p_arquivos) is distinct from 'array' or jsonb_typeof(p_conferencias) is distinct from 'object'
     or jsonb_typeof(p_ausentes) is distinct from 'object' or jsonb_typeof(p_sem_original) is distinct from 'array'
     or jsonb_typeof(p_avisos) is distinct from 'object' then
    raise exception 'Decisão da pasta inválida.' using errcode = '22023';
  end if;
  select coalesce(jsonb_object_agg(x->>'sai', x->>'motivo') filter (where x ? 'sai'), '{}'), coalesce(jsonb_agg(x order by n) filter (where not x ? 'sai'), '[]')
    into v_saem, p_arquivos from jsonb_array_elements(p_arquivos) with ordinality y(x, n);
  perform 1 from public.xml_pastas_entrega p where p.id = p_pasta and p.org_id = p_org;
  if not found then return false; end if;
  if extract(day from p_competencia) = 1 then
    select coalesce(array_agg(c.chave), '{}') into v_canceladas from public.xml_notas_canceladas(p_org, p_competencia) c;
  end if;
  -- N1: a última trava. Quem calcula já tira a cancelada; se chegou aqui, ela foi cancelada no meio do cálculo, e ele refaz
  if extract(day from p_competencia) = 1 and exists (
       select 1 from jsonb_array_elements(p_arquivos) x cross join jsonb_array_elements(x->'itens') i
        where not x ? 'id' and i->>'id' like 'nota:%' and split_part(i->>'id', ':', 2) = any(v_canceladas)
          and coalesce(i->>'situacao', '') not in ('101', '151', '155')) then return false; end if;
  insert into public.xml_pasta_meses (pasta_id, competencia) values (p_pasta, p_competencia) on conflict do nothing;
  update public.xml_pasta_meses m set versao = m.versao + 1, ausentes = p_ausentes, avisos = p_avisos,
         acervos = array(select distinct x from unnest(m.acervos || p_acervos) x order by 1)
   where m.pasta_id = p_pasta and m.competencia = p_competencia and m.versao = p_versao
     and not exists (select 1 from public.xml_publicacoes a where a.pasta_id = p_pasta and a.competencia = p_competencia
                        and a.estado in ('criar', 'retirar'));
  if not found then return false; end if;

  select coalesce(array_agg((x->>'id')::uuid), '{}') into v_ficam from jsonb_array_elements(p_arquivos) x where x ? 'id';
  if (select count(*) from public.xml_publicacoes a where a.pasta_id = p_pasta and a.competencia = p_competencia
         and a.estado = 'publicada' and a.id = any(v_ficam)) <> cardinality(v_ficam)
     or exists (select 1 from jsonb_array_elements(p_arquivos) x where x ? 'substitui' and not exists (
           select 1 from public.xml_publicacoes a where a.id = (x->>'substitui')::uuid and a.pasta_id = p_pasta
              and a.competencia = p_competencia and a.estado = 'publicada' and a.id <> all(v_ficam))) then
    raise exception 'A decisão cita um arquivo que não está na pasta.' using errcode = '22023';
  end if;
  if exists (select 1 from jsonb_array_elements(p_arquivos) x join public.xml_publicacoes a on a.id = (x->>'substitui')::uuid
              where exists (select i->>'id' from jsonb_array_elements(a.itens) i where i->>'id' ~ c_nota
                            except select i->>'id' from jsonb_array_elements(x->'itens') i)) then
    raise exception 'A versão nova de um arquivo não traz todas as notas da anterior.' using errcode = '23514';
  end if;
  if exists (select 1 from jsonb_array_elements(p_arquivos) x join public.xml_publicacoes a on a.drive_id = x->>'drive_id'
              where not x ? 'id' and not x ? 'substitui') then
    raise exception 'O identificador do Drive já é de outro arquivo.' using errcode = '23514';
  end if;
  if v_consulta and exists (select 1 from public.xml_publicacoes a where a.pasta_id = p_pasta and a.competencia = p_competencia
        and a.estado = 'publicada' and a.id <> all(v_ficam) and coalesce(v_saem->>a.id::text, '') <> all(case when extract(day from p_competencia) = 4 then array['cancelada', 'outra_inscricao'] else array['cancelada', 'sem_notas'] end)
        and not exists (select 1 from jsonb_array_elements(p_arquivos) x where x->>'substitui' = a.id::text)) then
    raise exception 'A decisão tiraria da pasta um arquivo sem motivo.' using errcode = '23514';
  end if;
  select coalesce(array_agg(i->>'id'), '{}') into v_antes from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) i
   where a.pasta_id = p_pasta and a.competencia = p_competencia and a.estado = 'publicada' and i->>'id' ~ c_nota and not p_sem_original ? a.id::text;

  update public.xml_publicacoes a set estado = 'retirar', motivo = coalesce(v_saem->>a.id::text, '')
   where a.pasta_id = p_pasta and a.competencia = p_competencia and a.estado = 'publicada' and a.id <> all(v_ficam);
  insert into public.xml_publicacoes (pasta_id, competencia, subpasta, nome, servico, origem, caminho, solto, md5, tamanho, itens, texto, drive_id, substitui, coleta)
  select p_pasta, p_competencia, coalesce(x.subpasta, ''), x.nome, x.servico, x.origem, x.caminho, x.solto, x.md5, x.tamanho, x.itens, x.texto,
         coalesce(s.drive_id, x.drive_id), s.id, p_coleta
    from jsonb_array_elements(p_arquivos) with ordinality e(j, n)
   cross join lateral jsonb_to_record(e.j) x(subpasta text, nome text, servico text, origem text, caminho text, solto boolean, md5 text,
                                             tamanho bigint, itens jsonb, texto text, drive_id text, substitui uuid)
    left join public.xml_publicacoes s on s.id = x.substitui
   where not e.j ? 'id' order by e.n;

  select coalesce(array_agg(i->>'id'), '{}') into v_depois from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) i
   where a.pasta_id = p_pasta and a.competencia = p_competencia and a.estado in ('criar', 'publicada');
  if cardinality(v_depois) <> (select count(distinct d) from unnest(v_depois) d) then  -- item sem id também cai aqui
    raise exception 'A decisão repetiria uma nota na pasta.' using errcode = '23514';
  end if;
  -- só falta, e com o motivo dito, a nota que o monitor sabe cancelada (e cujo XML ainda diz autorizada), ou a do monitor que o ATF já entregou
  -- na pasta da outra inscrição do mesmo CNPJ. O evento acompanha a nota
  if exists (
       select 1 from (select unnest(v_antes) as id except select unnest(v_depois)) f where not exists (
         select 1 from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) i
          where a.pasta_id = p_pasta and a.competencia = p_competencia and a.estado = 'retirar' and i->>'id' = f.id
            and (a.motivo = 'cancelada' and split_part(f.id, ':', 2) = any(v_canceladas) and coalesce(i->>'situacao', '') not in ('101', '151', '155')
              or a.motivo = 'outra_inscricao' and a.servico like 'mon\_%' and exists (
                select 1 from public.xml_pastas_entrega p left join public.xml_empresas e on e.org_id = p.org_id and e.ie = p.ie
                  join public.xml_pastas_entrega q on q.org_id = p.org_id and q.id <> p.id left join public.xml_empresas y on y.org_id = q.org_id and y.ie = q.ie
                  join public.xml_publicacoes b on b.pasta_id = q.id and b.competencia = p_competencia and b.estado = 'publicada'
                  cross join jsonb_array_elements(b.itens) z
                 where p.id = p_pasta and coalesce(nullif(e.cnpj, ''), p.ie) = coalesce(nullif(y.cnpj, ''), q.ie)  -- a pasta aberta pelo CNPJ tem o CNPJ no lugar da inscrição
                   and z->>'id' in (f.id, 'nota:' || split_part(f.id, ':', 2)))))) then
    raise exception 'A decisão tiraria da pasta uma nota já entregue.' using errcode = '23514';
  end if;

  -- só o recálculo aplica as escolhas, todas de uma vez: o pedido em curso pode nem tratar daquelas notas
  update public.xml_pasta_conferencias c set aplicada = true
   where p_escolha and c.pasta_id = p_pasta and c.competencia = p_competencia and c.vale is not null and not c.aplicada;
  insert into public.xml_pasta_conferencias as c (pasta_id, competencia, item, versoes)
  select p_pasta, p_competencia, k.key, k.value from jsonb_each(p_conferencias) k
  on conflict (pasta_id, competencia, item) do update set versoes = excluded.versoes, vale = null, aplicada = false, criado_em = now()
   -- versão que ninguém conferiu ainda, ou a escolhida se perdeu: volta a esperar
   where c.versoes <> excluded.versoes or exists (
     select 1 from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) i
      where a.pasta_id = p_pasta and p_sem_original ? a.id::text and i->>'id' = c.item);
  return true;
end $$;

create or replace function public.xml_pasta_decidir(p_org uuid, p_reserva uuid, p_tarefa uuid, p_tentativa uuid, p_pasta uuid,
  p_competencia date, p_versao integer, p_arquivos jsonb, p_conferencias jsonb default '{}'::jsonb, p_ausentes jsonb default '{}'::jsonb,
  p_sem_original jsonb default '[]'::jsonb,  -- arquivos que o escritório apagou e cujo original não existe mais: não há como devolver as notas
  p_avisos jsonb default '{}'::jsonb)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_nfse constant boolean := extract(day from p_competencia) in (2, 3); v_tarefa public.xml_tarefas; v_antecipada boolean := false;
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  if p_tarefa is null then
    perform 1 from public.xml_pasta_conferencias c
      where c.pasta_id = p_pasta and c.competencia = p_competencia and c.vale is not null and not c.aplicada;
    if not found then return false; end if;
  else
    v_tarefa := public.xml_entrega_travar(p_tarefa, p_tentativa);
    if v_tarefa.id is null or v_tarefa.org_id <> p_org then return false; end if;
    -- em coleta, só a do ATF e com a reserva valendo: é a antecipação dos serviços que já terminaram
    v_antecipada := v_tarefa.status = 'processando' and not v_nfse and v_tarefa.reserva_ate > clock_timestamp();
    if v_tarefa.status <> 'entregando' and v_antecipada is not true then return false; end if;
    if v_nfse <> (select a.origem = 'nfse' from public.xml_agendamentos a where a.id = v_tarefa.agendamento_id)
       or v_nfse and public.xml_entrega_rota(p_tarefa, p_tentativa) <> 'nova' then return false; end if;
  end if;
  return public.xml_pasta_gravar(p_org, p_tarefa is null, case when v_antecipada then p_tentativa end,
    case when p_tarefa is not null and not v_nfse then array['sefaz_pb'] else '{}' end,
    p_pasta, p_competencia, p_versao, p_arquivos, p_conferencias, p_ausentes, p_sem_original, p_avisos);
end $$;

-- A decisão que leva notas dos monitores. Com pedido, valem as regras do pedido; sem ele, a rota da origem aberta. Nas duas, cada nota precisa
-- estar na tabela do monitor daquele CNPJ. `p_monitor`: {"acervos": [origens levadas], "itens": [{"origem", "cnpj", "item", "md5", "destino"}]}
create or replace function public.xml_pasta_decidir_monitor(p_org uuid, p_reserva uuid, p_tarefa uuid, p_tentativa uuid, p_pasta uuid, p_competencia date, p_versao integer,
  p_arquivos jsonb, p_monitor jsonb, p_conferencias jsonb default '{}'::jsonb, p_ausentes jsonb default '{}'::jsonb, p_sem_original jsonb default '[]'::jsonb,
  p_avisos jsonb default '{}'::jsonb) returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_mes date := date_trunc('month', p_competencia)::date; v_rotas jsonb; v_gravou boolean;
begin
  if extract(day from p_competencia) not in (1, 4) or jsonb_typeof(p_monitor->'itens') is distinct from 'array' or jsonb_typeof(p_monitor->'acervos') is distinct from 'array'
     or jsonb_typeof(p_arquivos) is distinct from 'array' or extract(day from p_competencia) = 4 and (p_tarefa is not null or p_monitor <> '{"itens": [], "acervos": []}'::jsonb)
     or (select count(*) <> count(distinct (i->>'origem', i->>'cnpj', i->>'item')) from jsonb_array_elements(p_monitor->'itens') i) then
    raise exception 'Decisão do monitor inválida.' using errcode = '22023';
  end if;
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  select o.drive_rotas into v_rotas from public.organizacoes o where o.id = p_org;
  if exists (select 1 from (select i->>'origem' as origem from jsonb_array_elements(p_monitor->'itens') i union select jsonb_array_elements_text(p_monitor->'acervos')) x
              where x.origem not in ('nfe_recebidas', 'nfe_emitidas', 'nfce_monitor') or v_rotas->>x.origem is distinct from 'nova') then return false; end if;
  -- nota de outro CNPJ, de outro escritório, que saiu da tabela ou que não pode ir: o robô lê de novo
  if exists (
       with i as materialized (select x.*, split_part(x.item, ':', 2) as chave from jsonb_to_recordset(p_monitor->'itens') x(origem text, cnpj text, item text, destino text)),
       n as materialized (select g.*, x.chave, x.presa, x.situacao from (select distinct i.origem, i.cnpj from i) g cross join lateral public.xml_monitor_notas(p_org, g.origem, g.cnpj, v_mes) x)
       select 1 from i left join n on n.origem = i.origem and n.cnpj = i.cnpj and n.chave = i.chave
        where n.chave is null or i.destino = 'pasta' and (n.presa or n.situacao = 'cancelada')) then return false; end if;
  if extract(day from p_competencia) = 1 and exists (
       select a->>'id', case x->>'servico' when 'mon_recebidas' then 'nfe_recebidas' when 'mon_emitidas' then 'nfe_emitidas' when 'mon_nfce' then 'nfce_monitor' end
         from jsonb_array_elements(p_arquivos) x cross join jsonb_array_elements(x->'itens') a where not x ? 'id' and not x ? 'sai' and x->>'servico' like 'mon\_%'
       except select i->>'item', i->>'origem' from jsonb_array_elements(p_monitor->'itens') i where i->>'destino' = 'pasta') then
    raise exception 'A decisão põe na pasta uma nota de monitor sem dizer de qual.' using errcode = '22023';
  end if;
  if p_tarefa is not null then
    v_gravou := public.xml_pasta_decidir(p_org, p_reserva, p_tarefa, p_tentativa, p_pasta, p_competencia, p_versao, p_arquivos, p_conferencias, p_ausentes, p_sem_original, p_avisos);
  else
    v_gravou := public.xml_pasta_gravar(p_org, false, null, '{}', p_pasta, p_competencia, p_versao, p_arquivos, p_conferencias, p_ausentes, p_sem_original, p_avisos);
  end if;
  if not v_gravou then return false; end if;
  -- o que se anota como tratado deixa de ser devido: só vale se for verdade depois desta decisão
  if exists (
       with i as materialized (select x.* from jsonb_to_recordset(p_monitor->'itens') x(origem text, cnpj text, item text, destino text)),
       aqui as materialized (select z->>'id' as item, a.solto from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) z
         where a.pasta_id = p_pasta and a.competencia = p_competencia and a.estado in ('criar', 'publicada')),
       fora as materialized (select c.chave from public.xml_notas_canceladas(p_org, v_mes) c),
       la as materialized (select z->>'id' as item from public.xml_pastas_entrega p join public.xml_publicacoes a on a.pasta_id = p.id and a.estado = 'publicada'
         cross join jsonb_array_elements(a.itens) z where p.org_id = p_org and p.id <> p_pasta and a.competencia = p_competencia and exists (select 1 from i where i.destino = 'outra_inscricao'))
       select 1 from i left join aqui on aqui.item = i.item
        where case i.destino
                when 'pasta' then aqui.item is null
                when 'no_zip' then aqui.item is null
                when 'cancelada' then coalesce(aqui.solto, false) or split_part(i.item, ':', 2) not in (select c.chave from fora c)  -- a do ZIP já entregue fica (PO-78-22)
                when 'outra_inscricao' then not exists (select 1 from la where la.item in (i.item, 'nota:' || split_part(i.item, ':', 2)))
                when 'nao_destinataria' then i.origem <> 'nfe_recebidas'
                else false end) then
    raise exception 'O que o monitor anotou não confere com a pasta.' using errcode = '22023';
  end if;
  update public.xml_pasta_meses m set acervos = array(select distinct x from unnest(m.acervos || array(select jsonb_array_elements_text(p_monitor->'acervos'))) x order by 1)
   where m.pasta_id = p_pasta and m.competencia = p_competencia;
  insert into public.xml_monitor_entregas as e (org_id, origem, cnpj, item, competencia, md5, destino)
  select p_org, i.origem, i.cnpj, i.item, v_mes, i.md5, i.destino from jsonb_to_recordset(p_monitor->'itens') i(origem text, cnpj text, item text, md5 text, destino text)
  on conflict (org_id, origem, cnpj, item) do update set competencia = excluded.competencia, md5 = excluded.md5, destino = excluded.destino, gravado_em = now()
   where (e.md5, e.destino, e.competencia) is distinct from (excluded.md5, excluded.destino, excluded.competencia);
  return true;
end $$;

do $$
declare f text;
begin
  foreach f in array array['xml_monitor_notas(uuid, text, text, date)', 'xml_notas_canceladas(uuid, date)',
    'xml_pasta_gravar(uuid, boolean, uuid, text[], uuid, date, integer, jsonb, jsonb, jsonb, jsonb, jsonb)', 'xml_monitor_indicar_pasta(uuid, text, text)', 'xml_monitor_meses(uuid)',
    'xml_monitor_ler(uuid, uuid, text, text, date)', 'xml_monitor_pastas(uuid, text, jsonb)', 'xml_pasta_ler(uuid, uuid, text, date, uuid)',
    'xml_pasta_decidir(uuid, uuid, uuid, uuid, uuid, date, integer, jsonb, jsonb, jsonb, jsonb, jsonb)',
    'xml_pasta_decidir_monitor(uuid, uuid, uuid, uuid, uuid, date, integer, jsonb, jsonb, jsonb, jsonb, jsonb, jsonb)'] loop
    execute format('revoke all on function public.%s from public, anon, authenticated, service_role', f);
  end loop;
  foreach f in array array['xml_monitor_meses(uuid)', 'xml_monitor_ler(uuid, uuid, text, text, date)', 'xml_monitor_pastas(uuid, text, jsonb)', 'xml_pasta_ler(uuid, uuid, text, date, uuid)',
    'xml_pasta_decidir(uuid, uuid, uuid, uuid, uuid, date, integer, jsonb, jsonb, jsonb, jsonb, jsonb)',
    'xml_pasta_decidir_monitor(uuid, uuid, uuid, uuid, uuid, date, integer, jsonb, jsonb, jsonb, jsonb, jsonb, jsonb)'] loop
    execute format('grant execute on function public.%s to service_role', f);
  end loop;
  grant execute on function public.xml_monitor_indicar_pasta(uuid, text, text) to authenticated;
end $$;

notify pgrst, 'reload schema';
commit;
