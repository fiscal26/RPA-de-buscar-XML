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
drop trigger if exists xml_drive_rota_mudar on public.organizacoes;
create trigger xml_drive_rota_mudar before insert or update of drive_rotas, drive_rotas_desde on public.organizacoes  -- a data também não se escreve por fora
  for each row execute function public.xml_drive_rota_mudar();

-- ------------------------------------------------------------------------------------------------ mês e acervo do ATF
alter table public.xml_pasta_meses drop constraint if exists xml_pasta_meses_competencia_check;
alter table public.xml_pasta_meses add constraint xml_pasta_meses_competencia_check check (extract(day from competencia) in (1, 2, 3, 4)  -- 4: Consulta Monitor Fiscal
  or (extract(month from competencia) = 12 and extract(day from competencia) = 31));  -- 31/12: o Dossiê MEI do ano
do $$
begin
  -- só ao criar a coluna: rodar de novo marcaria como levado o acervo do ATF de um mês que o monitor abriu
  if not exists (select 1 from pg_attribute where attrelid = 'public.xml_pasta_meses'::regclass and attname = 'acervo_atf' and not attisdropped) then
    alter table public.xml_pasta_meses add column acervo_atf boolean not null default false;  -- o que o servidor já tinha do ATF foi levado à pasta
    update public.xml_pasta_meses set acervo_atf = true where versao > 0 and extract(day from competencia) in (1, 31);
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

-- A NFC-e já lida que não tem XML para importar: a conta não fechou na leitura, ou faltou o XML de referência da empresa
create or replace function public.xml_nfce_parada(n public.xml_nfce_notas) returns text language sql immutable set search_path = pg_catalog, pg_temp as $$
  select case when n.situacao <> 'autorizada' then '' when n.conferencia <> '' then 'conta_nao_fechou' when n.pdf_sefaz and n.xml_importacao is null then 'sem_xml' else '' end;
$$;
revoke all on function public.xml_nfce_parada(public.xml_nfce_notas) from public, anon, authenticated, service_role;

-- As três origens com as mesmas colunas. `presa`: não vai à pasta (só o resumo, conta que não fechou, situação ainda sem resposta). `motivo`: o que a LotiVisse
-- precisa resolver para ela ir; vazio, só falta o monitor chegar nela. `salva`: o robô já gravou o arquivo no servidor
create or replace function public.xml_monitor_notas(p_org uuid, p_origem text, p_cnpj text, p_mes date default null)
returns table (chave text, situacao text, presa boolean, motivo text, salva boolean)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select n.chave, n.situacao, not n.completa or n.situacao not in ('autorizada', 'cancelada'), '', true
    from public.xml_nfe_notas_empresas v join public.xml_nfe_notas n on n.org_id = v.org_id and n.chave = v.chave
   where p_origem = 'nfe_recebidas' and v.org_id = p_org and v.cnpj = p_cnpj
     and (p_mes is null or substr(n.chave, 3, 4) = to_char(p_mes, 'YYMM'))
  union all
  select n.chave, n.situacao, not n.xml_pronto or n.situacao not in ('autorizada', 'cancelada'), '', n.arquivos
    from public.xml_nfe_emit_notas n where p_origem = 'nfe_emitidas' and n.org_id = p_org and n.cnpj = p_cnpj
     and (p_mes is null or substr(n.chave, 3, 4) = to_char(p_mes, 'YYMM'))
  union all
  select n.chave, n.situacao, not n.xml_pronto or n.situacao not in ('autorizada', 'cancelada'), public.xml_nfce_parada(n), true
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
   order by c.chave, c.valor is null, c.origem;  -- vai para o aviso: vale a linha que sabe o valor
$$;

-- O que já foi tratado de cada nota do monitor, gravado junto com a decisão (7c-7). Perder o índice do robô não reabre meses antigos.
create table if not exists public.xml_monitor_entregas (
  org_id      uuid not null references public.organizacoes(id) on delete cascade,
  origem      text not null check (origem in ('nfe_recebidas', 'nfe_emitidas', 'nfce_monitor')),
  cnpj        text not null check (cnpj ~ '^[0-9]{14}$'),
  item        text not null check (item ~ '^(nota:[0-9]{44}|evento:[0-9]{44}:[0-9]+:[0-9]+)$'),
  competencia date not null check (extract(day from competencia) = 1),
  md5         text not null check (md5 ~ '^[0-9a-f]{32}$'),   -- do arquivo salvo pelo monitor: mudou, volta a ser conferido
  destino     text not null check (destino in ('pasta', 'conferencia')),  -- na pasta, por este ou por outro arquivo; ou à espera da LotiVisse
  gravado_em  timestamptz not null default now(),
  primary key (org_id, origem, cnpj, item)
);
create index if not exists xml_monitor_entregas_mes_idx on public.xml_monitor_entregas (org_id, origem, cnpj, competencia);
alter table public.xml_monitor_entregas enable row level security;
revoke all on public.xml_monitor_entregas from public, anon, authenticated, service_role;

-- O que não foi, e por quê: nada fica parado em silêncio. O robô regrava a cada conferência do mês
create table if not exists public.xml_monitor_pendencias (
  org_id      uuid not null references public.organizacoes(id) on delete cascade,
  origem      text not null check (origem in ('nfe_recebidas', 'nfe_emitidas', 'nfce_monitor', 'retirada')),  -- retirada: nota que devia sair da pasta
  cnpj        text not null check (cnpj ~ '^[0-9]{14}$' or origem = 'retirada' and cnpj = ''),
  competencia date not null check (extract(day from competencia) = 1),
  motivo      text not null check (motivo in ('sem_pasta', 'monitor_inscricao', 'sem_arquivo', 'nao_abre', 'fora_da_tabela', 'zip_perdido', 'recusada', 'falhou', 'conta_nao_fechou', 'sem_xml')),
  quantidade  integer not null check (quantidade > 0),
  exemplos    text[] not null default '{}',   -- algumas das chaves. Na retirada, as pastas
  desde       timestamptz not null default now(),
  primary key (org_id, origem, cnpj, competencia, motivo)
);
alter table public.xml_monitor_pendencias enable row level security;
revoke all on public.xml_monitor_pendencias from public, anon, authenticated, service_role;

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
-- Os meses de cada monitor ligado (PO-78-44): do mês anterior à ligação em diante; antes disso, só o que recebeu nota nova depois dela. O mais
-- antigo também abre quando é pedido no ATF, e só para a inscrição pedida (`ies`). `carimbo`: enquanto não muda, não há o que reler.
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
  select coalesce(jsonb_agg(jsonb_build_object('origem', n.origem, 'cnpj', n.cnpj, 'competencia', m.mes, 'ies', a.ies,
           'carimbo', concat_ws('|', n.n, n.valem, n.canceladas, n.paradas, n.ultima, t.n, t.ultima, f.pastas, a.ies::text)) order by m.mes desc, n.origem, n.cnpj), '[]'::jsonb)
    from notas n join r on r.origem = n.origem
    cross join lateral (select to_date('20' || n.mes, 'YYYYMM') as mes) m
    left join pedidos d on d.origem = n.origem and d.cnpj = n.cnpj and d.mes = m.mes
    left join tratadas t on t.origem = n.origem and t.cnpj = n.cnpj and t.competencia = m.mes
    left join pastas f on f.cnpj = n.cnpj
    cross join lateral (select m.mes >= date_trunc('month', r.desde at time zone 'America/Fortaleza')::date - interval '1 month' or coalesce(n.ultima >= r.desde, false) as todo) x
    cross join lateral (select case when not x.todo then d.ies end as ies) a
   where x.todo or d.ies is not null;
$$;

-- Um mês de um monitor: a situação de cada nota, o que já foi tratado e as pastas da empresa. Nulo: a reserva do escritório não vale mais, ou a rota fechou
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
      where e.org_id = p_org and e.origem = p_origem and e.cnpj = p_cnpj and e.competencia = p_mes), '{}'::jsonb),
    'pastas', to_jsonb(v_pastas));
end $$;

-- `p_pendencias`: {motivo: {"quantidade", "exemplos"}}. No fim da conferência do mês (`p_fim`), o que não vier foi resolvido
create or replace function public.xml_monitor_pendencias_gravar(p_org uuid, p_reserva uuid, p_origem text, p_cnpj text, p_mes date, p_pendencias jsonb, p_fim boolean default true) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if jsonb_typeof(p_pendencias) is distinct from 'object' then raise exception 'Pendências do monitor inválidas.' using errcode = '22023'; end if;
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  delete from public.xml_monitor_pendencias x where p_fim and x.org_id = p_org and x.origem = p_origem and x.cnpj = p_cnpj and x.competencia = p_mes and not p_pendencias ? x.motivo;
  insert into public.xml_monitor_pendencias as x (org_id, origem, cnpj, competencia, motivo, quantidade, exemplos)
  select p_org, p_origem, p_cnpj, p_mes, k.key, (k.value->>'quantidade')::integer, array(select jsonb_array_elements_text(k.value->'exemplos') limit 20) from jsonb_each(p_pendencias) k
  on conflict (org_id, origem, cnpj, competencia, motivo) do update set quantidade = excluded.quantidade, exemplos = excluded.exemplos
   where (x.quantidade, x.exemplos) is distinct from (excluded.quantidade, excluded.exemplos);
  return true;
end $$;

-- As notas de monitor de uma pasta (ou de todas as do escritório) que o ATF entregou na pasta de outra inscrição do mesmo CNPJ, e o nome dela. Só no
-- mesmo sentido: na transferência entre as duas inscrições, a saída de uma é a entrada da outra
create or replace function public.xml_notas_em_outra(p_org uuid, p_competencia date, p_pasta uuid default null) returns table (pasta_id uuid, chave text, nome text)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with d as materialized (  -- a pasta aberta pelo CNPJ tem o CNPJ no lugar da inscrição
    select p.id, p.ie, p.nome, coalesce(nullif(e.cnpj, ''), p.ie) as cnpj from public.xml_pastas_entrega p left join public.xml_empresas e on e.org_id = p.org_id and e.ie = p.ie where p.org_id = p_org),
  pares as materialized (select d.id, q.id as outra, q.ie, q.nome from d join d q on q.cnpj = d.cnpj and q.id <> d.id where p_pasta is null or d.id = p_pasta),
  i as materialized (
    select a.pasta_id, a.servico like 'mon\_%' as monitor, a.servico in ('nfe_entrada', 'mon_recebidas') as entrada, split_part(z->>'id', ':', 2) as chave
      from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) z
     where a.pasta_id in (select id from pares union select outra from pares) and a.competencia = p_competencia
       and (a.estado = 'publicada' or a.estado = 'retirar' and a.servico like 'mon\_%') and z->>'id' like 'nota:%')
  select distinct on (x.id, m.chave) x.id, m.chave, x.nome
    from pares x join i m on m.pasta_id = x.id and m.monitor join i f on f.pasta_id = x.outra and f.chave = m.chave and f.entrada = m.entrada and not f.monitor
   order by x.id, m.chave, x.ie;
$$;

-- Os meses em que pode haver nota a retirar. Enquanto o carimbo não muda, não há o que procurar
create or replace function public.xml_monitor_retirar_meses(p_org uuid) returns jsonb
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select coalesce(jsonb_agg(jsonb_build_object('competencia', x.competencia, 'carimbo', x.carimbo) order by x.competencia desc), '[]'::jsonb) from (
  select m.competencia, concat_ws('|', sum(m.versao), max(c.n), min(concat_ws(',', o.drive_rotas->>'nfe_recebidas', '', o.drive_rotas->>'nfe_emitidas', '', o.drive_rotas->>'nfce_monitor'))) as carimbo
    from public.organizacoes o join public.xml_pastas_entrega p on p.org_id = o.id join public.xml_pasta_meses m on m.pasta_id = p.id and extract(day from m.competencia) = 1
    left join (
      select x.mes, count(*) as n from (
        select substr(n.chave, 3, 4) as mes from public.xml_nfe_notas n where n.org_id = p_org and n.situacao = 'cancelada'
        union all select substr(n.chave, 3, 4) from public.xml_nfe_emit_notas n where n.org_id = p_org and n.situacao = 'cancelada'
        union all select substr(n.chave, 3, 4) from public.xml_nfce_notas n where n.org_id = p_org and n.situacao = 'cancelada') x group by 1) c on c.mes = to_char(m.competencia, 'YYMM')
   where o.id = p_org and o.ativo and o.drive_rotas->>'sefaz_pb' = 'nova' and 'nova' in (o.drive_rotas->>'nfe_recebidas', o.drive_rotas->>'nfe_emitidas', o.drive_rotas->>'nfce_monitor')
   group by 1 having bool_or(m.versao > 0)) x;
$$;

-- As pastas do mês em que há: cancelada solta ou o evento dela; cancelada em ZIP, ou em duas versões à espera da LotiVisse, ainda sem aviso; cancelada
-- avisada ainda sem o XML em Canceladas; ou nota do monitor que o ATF entregou na outra inscrição. A nota cujo próprio XML já diz cancelada não conta
create or replace function public.xml_monitor_retirar(p_org uuid, p_mes date) returns jsonb
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with c as materialized (select c.chave from public.xml_notas_canceladas(p_org, p_mes) c),
  i as materialized (  -- só as notas e os eventos das canceladas
    select a.pasta_id as id, a.nome ilike '%.xml' as avulso, c.chave, z->>'id' like 'nota:%' as nota, z->>'situacao' in ('101', '151', '155') as ja_diz
      from public.xml_pastas_entrega p join public.xml_publicacoes a on a.pasta_id = p.id and a.competencia = p_mes and a.estado = 'publicada'
      cross join jsonb_array_elements(a.itens) z join c on c.chave = split_part(z->>'id', ':', 2)
     where p.org_id = p_org and exists (select 1 from c) and z->>'id' ~ '^(nota|evento):'),
  dizem as materialized (select i.id, i.chave from i where i.nota group by 1, 2 having bool_or(i.ja_diz)),
  avisos as materialized (
    select p.id, p.ie, coalesce(m.avisos->'monitor'->'canceladas', '[]'::jsonb) as canceladas, coalesce(k.avisos->'monitor'->'sem_xml', '[]'::jsonb) as sem_xml
      from public.xml_pastas_entrega p join public.xml_pasta_meses m on m.pasta_id = p.id and m.competencia = p_mes
      left join public.xml_pasta_meses k on k.pasta_id = p.id and k.competencia = p_mes + 3 where p.org_id = p_org),
  em_canceladas as materialized (
    select a.pasta_id as id, a.itens->0->>'id' as doc from public.xml_pastas_entrega p join public.xml_publicacoes a on a.pasta_id = p.id and a.competencia = p_mes + 3
     where p.org_id = p_org and a.estado in ('criar', 'publicada') and a.subpasta = 'Canceladas')
  select coalesce(jsonb_agg(x.ie order by x.ie), '[]'::jsonb) from (
  select v.ie from i join avisos v on v.id = i.id
   where (i.avulso or i.nota and not v.canceladas ? i.chave) and not exists (select 1 from dizem d where d.id = i.id and d.chave = i.chave)
  union
  select v.ie from avisos v join public.xml_pasta_conferencias k on k.pasta_id = v.id and k.competencia = p_mes and k.vale is null join c on c.chave = split_part(k.item, ':', 2)
   where k.item like 'nota:%' and not v.canceladas ? c.chave
  union
  select v.ie from avisos v cross join jsonb_array_elements_text(v.canceladas) x
   where not v.sem_xml ? x and not exists (select 1 from em_canceladas a where a.id = v.id and a.doc = 'doc:Canceladas/' || x || '.xml')
  union
  select v.ie from public.xml_notas_em_outra(p_org, p_mes) o join avisos v on v.id = o.pasta_id) x;
$$;

-- A pasta de cada nota: {chave: inscrição que está no XML} vira {chave: {"ie", "motivo"}}. `ie`: como o robô abre a pasta (a inscrição, ou o CNPJ
-- quando a empresa não tem nenhuma). `p_emitente`: a inscrição do XML é a de quem emitiu, sempre certa; se o cadastro não a tem, a nota espera a indicação,
-- e não vai para a única que há. Lê a pasta uma vez só, e não uma por nota
create or replace function public.xml_monitor_pastas(p_org uuid, p_cnpj text, p_notas jsonb, p_emitente boolean default false) returns jsonb
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with n as materialized (select e.key as chave, e.value as ie from jsonb_each_text(p_notas) e),
  c as materialized (select coalesce(array_agg(e.ie order by e.ie), '{}') as ies from public.xml_empresas e where e.org_id = p_org and e.cnpj = p_cnpj),
  sem_cnpj as (select e.ie from public.xml_empresas e where e.org_id = p_org and e.cnpj = ''),  -- cadastro incompleto: vale a inscrição do XML
  na_pasta as materialized (  -- no mesmo sentido: a que a outra inscrição recebeu não foi entregue como saída. Vale também a pasta aberta pelo CNPJ
    select distinct on (i->>'id') i->>'id' as item, p.ie from c
      join public.xml_pastas_entrega p on p.org_id = p_org and p.ie = any(c.ies || p_cnpj) and cardinality(c.ies) > 0
      join public.xml_publicacoes a on a.pasta_id = p.id and a.estado in ('criar', 'publicada') and (a.servico in ('nfe_entrada', 'mon_recebidas')) <> p_emitente
       and a.competencia in (select distinct to_date('20' || substr(n.chave, 3, 4), 'YYYYMM') from n)
      cross join jsonb_array_elements(a.itens) i where i->>'id' like 'nota:%' order by i->>'id', a.ordem),
  destino as (
    select n.chave, case when a.ie = p_cnpj then p_cnpj when n.ie = any(c.ies) or n.ie in (select s.ie from sem_cnpj s) then n.ie when cardinality(c.ies) = 0 then p_cnpj when cardinality(c.ies) = 1 and (n.ie = '' or not p_emitente) then c.ies[1]
             else coalesce(a.ie, (select p.ie from public.xml_pastas_entrega p where p.org_id = p_org and p.monitor_cnpj = p_cnpj and p.ie = any(c.ies))) end as ie
      from n cross join c left join na_pasta a on a.item = 'nota:' || n.chave)
  select coalesce(jsonb_object_agg(d.chave, jsonb_build_object('ie', d.ie, 'motivo', case when d.ie is null then 'monitor_inscricao'
           when not exists (select 1 from public.xml_pastas_entrega p where p.org_id = p_org and p.ie = d.ie) then 'sem_pasta' else '' end)), '{}'::jsonb) from destino d;
$$;

create or replace function public.xml_pasta_nomear(p_org uuid, p_ie text, p_codigo text, p_apelido text, p_visto text, p_assumir boolean default false)
returns text language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
  v_admin boolean := public.sou_admin(); v_pasta public.xml_pastas_entrega; v_outra public.xml_pastas_entrega; v_entregue boolean; v_quem public.perfis; v_nome_de_quem text;
  v_codigo text := normalize(btrim(p_codigo), nfc); v_apelido text := normalize(btrim(p_apelido), nfc); v_nome text := v_codigo || '-' || v_apelido;
begin
  if not v_admin and p_org is distinct from public.minha_org() then return 'sem_empresa'; end if;
  perform pg_advisory_xact_lock(hashtextextended('entrega:' || p_org::text, 0));
  perform 1 from public.organizacoes o where o.id = p_org and case when p_ie ~ '^[0-9]{14}$' then o.drive_rotas ? 'nfse_nacional' else o.drive_rotas ?| array['sefaz_pb', 'nfse_nacional'] end;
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
    'acervo_atf', coalesce((select m.acervo_atf from public.xml_pasta_meses m where m.pasta_id = v_pasta.id and m.competencia = p_competencia), false),
    'em_outra', case when extract(day from p_competencia) = 1 and exists (select 1 from public.xml_publicacoes a where a.pasta_id = v_pasta.id and a.competencia = p_competencia
        and a.estado = 'publicada' and a.servico like 'mon\_%') then coalesce((select jsonb_object_agg(o.chave, o.nome) from public.xml_notas_em_outra(p_org, p_competencia, v_pasta.id) o), '{}'::jsonb) else '{}'::jsonb end,
    'canceladas', case when extract(day from p_competencia) = 1 then coalesce((select jsonb_object_agg(c.chave, jsonb_build_object('valor', c.valor, 'copia', r.copia))
      from public.xml_notas_canceladas(p_org, p_competencia) c left join (  -- a cópia que saiu da pasta: está na lixeira do Drive, e pode ser a única
        select distinct on (chave) substring(a.nome from '[0-9]{44}') as chave, jsonb_build_object('drive_id', a.drive_id, 'md5', a.md5, 'caminho', a.caminho) as copia from public.xml_publicacoes a
         where a.pasta_id = v_pasta.id and a.competencia = p_competencia and a.estado in ('retirar', 'retirada') and a.nome ~* '^[^0-9]*[0-9]{44}[^0-9]*\.xml$'
         order by chave, a.ordem desc) r on r.chave = c.chave), '{}'::jsonb) else '{}'::jsonb end,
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
create or replace function public.xml_pasta_gravar(p_org uuid, p_escolha boolean, p_coleta uuid, p_acervo_atf boolean, p_pasta uuid, p_competencia date,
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
         acervo_atf = m.acervo_atf or p_acervo_atf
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
            and (a.motivo = 'cancelada' and split_part(f.id, ':', 2) = any(v_canceladas)
                 and (f.id not like 'nota:%' or coalesce(i->>'situacao', '') not in ('101', '151', '155'))  -- no evento, 155 é só o cancelamento fora do prazo
              or a.motivo = 'outra_inscricao' and a.servico like 'mon\_%' and split_part(f.id, ':', 2) in (select o.chave from public.xml_notas_em_outra(p_org, p_competencia, p_pasta) o)))) then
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
    p_tarefa is not null and not v_nfse,
    p_pasta, p_competencia, p_versao, p_arquivos, p_conferencias, p_ausentes, p_sem_original, p_avisos);
end $$;

-- A decisão que leva notas dos monitores, ou que retira as canceladas: no lugar do pedido, vale a rota da origem aberta. Cada nota precisa estar na tabela do
-- monitor daquele CNPJ. `p_itens`: [{"origem", "cnpj", "item", "md5", "destino"}]. Sem `p_arquivos`, a pasta não muda: só se anota o que já está nela
create or replace function public.xml_pasta_decidir_monitor(p_org uuid, p_reserva uuid, p_pasta uuid, p_competencia date, p_versao integer,
  p_arquivos jsonb, p_itens jsonb, p_conferencias jsonb default '{}'::jsonb, p_ausentes jsonb default '{}'::jsonb, p_sem_original jsonb default '[]'::jsonb,
  p_avisos jsonb default '{}'::jsonb) returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_mes date := date_trunc('month', p_competencia)::date; v_rotas jsonb;
begin
  p_arquivos := nullif(p_arquivos, 'null'::jsonb);
  if extract(day from p_competencia) not in (1, 4) or jsonb_typeof(p_itens) is distinct from 'array' or p_arquivos is not null and jsonb_typeof(p_arquivos) <> 'array'
     or p_itens = '[]'::jsonb and p_arquivos is null or extract(day from p_competencia) = 4 and p_itens <> '[]'::jsonb
     or (select count(*) <> count(distinct (i->>'origem', i->>'cnpj', i->>'item')) from jsonb_array_elements(p_itens) i) then
    raise exception 'Decisão do monitor inválida.' using errcode = '22023';
  end if;
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  select o.drive_rotas into v_rotas from public.organizacoes o where o.id = p_org;
  if 'nova' not in (coalesce(v_rotas->>'nfe_recebidas', ''), coalesce(v_rotas->>'nfe_emitidas', ''), coalesce(v_rotas->>'nfce_monitor', ''))
     or exists (select 1 from jsonb_array_elements(p_itens) i where i->>'origem' not in ('nfe_recebidas', 'nfe_emitidas', 'nfce_monitor') or v_rotas->>(i->>'origem') is distinct from 'nova') then
    return false;
  end if;
  -- nota de outro CNPJ, de outro escritório, que saiu da tabela ou que não vale: o robô lê de novo
  if exists (
       with i as materialized (select x.*, split_part(x.item, ':', 2) as chave from jsonb_to_recordset(p_itens) x(origem text, cnpj text, item text, destino text)),
       n as materialized (select g.*, x.chave, x.presa, x.situacao from (select distinct i.origem, i.cnpj from i) g cross join lateral public.xml_monitor_notas(p_org, g.origem, g.cnpj, v_mes) x)
       select 1 from i left join n on n.origem = i.origem and n.cnpj = i.cnpj and n.chave = i.chave
        where n.situacao = 'cancelada' or (n.chave is null or n.presa) and not (i.item like 'evento:%' and exists (  -- a carta de correção segue a nota que o ATF trouxe
          select 1 from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) z
           where a.pasta_id = p_pasta and a.competencia = p_competencia and a.estado = 'publicada' and z->>'id' = 'nota:' || i.chave))) then return false; end if;
  -- sem pedido, só entra a nota dita em `p_itens`; de outro serviço, só o que já estava na pasta e saiu de um ZIP desfeito
  if extract(day from p_competencia) = 1 and exists (
       select 1 from jsonb_array_elements(p_arquivos) x cross join jsonb_array_elements(x->'itens') a
        where not x ? 'id' and not x ? 'sai' and a->>'id' not like 'doc:%' and not case when x->>'servico' like 'mon\_%'
              then exists (select 1 from jsonb_array_elements(p_itens) i where i->>'item' = a->>'id' and i->>'destino' = 'pasta'
                              and x->>'servico' = case i->>'origem' when 'nfe_recebidas' then 'mon_recebidas' when 'nfe_emitidas' then 'mon_emitidas' else 'mon_nfce' end)
              else exists (select 1 from public.xml_publicacoes b cross join jsonb_array_elements(b.itens) z
                            where b.pasta_id = p_pasta and b.competencia = p_competencia and b.estado = 'publicada' and z->>'id' = a->>'id') end) then
    raise exception 'A decisão põe na pasta uma nota de monitor sem dizer de qual.' using errcode = '22023';
  end if;
  if p_arquivos is not null and not public.xml_pasta_gravar(p_org, false, null, false, p_pasta, p_competencia, p_versao, p_arquivos, p_conferencias, p_ausentes, p_sem_original, p_avisos) then
    return false;
  end if;
  -- o que se anota como tratado deixa de ser devido: só vale se for verdade depois desta decisão
  if exists (
       with aqui as materialized (select z->>'id' as item from public.xml_pastas_entrega p join public.xml_publicacoes a on a.pasta_id = p.id cross join jsonb_array_elements(a.itens) z
         where p.id = p_pasta and p.org_id = p_org and a.competencia = p_competencia and a.estado in ('criar', 'publicada'))
       select 1 from jsonb_array_elements(p_itens) i
        where case i->>'destino' when 'pasta' then i->>'item' not in (select aqui.item from aqui)
                else not exists (select 1 from public.xml_pasta_conferencias k join public.xml_pastas_entrega p on p.id = k.pasta_id and p.org_id = p_org
                                  where k.pasta_id = p_pasta and k.competencia = p_competencia and k.item = i->>'item') end) then
    raise exception 'O que o monitor anotou não confere com a pasta.' using errcode = '22023';
  end if;
  insert into public.xml_monitor_entregas as e (org_id, origem, cnpj, item, competencia, md5, destino)
  select p_org, i.origem, i.cnpj, i.item, v_mes, i.md5, i.destino from jsonb_to_recordset(p_itens) i(origem text, cnpj text, item text, md5 text, destino text)
  on conflict (org_id, origem, cnpj, item) do update set competencia = excluded.competencia, md5 = excluded.md5, destino = excluded.destino, gravado_em = now()
   where (e.md5, e.destino, e.competencia) is distinct from (excluded.md5, excluded.destino, excluded.competencia);
  return true;
end $$;

do $$
declare f text;
begin
  foreach f in array array['xml_monitor_notas(uuid, text, text, date)', 'xml_notas_canceladas(uuid, date)', 'xml_notas_em_outra(uuid, date, uuid)', 'xml_monitor_indicar_pasta(uuid, text, text)',
    'xml_pasta_gravar(uuid, boolean, uuid, boolean, uuid, date, integer, jsonb, jsonb, jsonb, jsonb, jsonb)'] loop
    execute format('revoke all on function public.%s from public, anon, authenticated, service_role', f);
  end loop;
  foreach f in array array['xml_monitor_meses(uuid)', 'xml_monitor_ler(uuid, uuid, text, text, date)', 'xml_monitor_pastas(uuid, text, jsonb, boolean)', 'xml_monitor_retirar_meses(uuid)',
    'xml_monitor_retirar(uuid, date)', 'xml_monitor_pendencias_gravar(uuid, uuid, text, text, date, jsonb, boolean)', 'xml_pasta_ler(uuid, uuid, text, date, uuid)',
    'xml_pasta_decidir(uuid, uuid, uuid, uuid, uuid, date, integer, jsonb, jsonb, jsonb, jsonb, jsonb)',
    'xml_pasta_decidir_monitor(uuid, uuid, uuid, date, integer, jsonb, jsonb, jsonb, jsonb, jsonb, jsonb)'] loop
    execute format('revoke all on function public.%s from public, anon, authenticated, service_role', f);
    execute format('grant execute on function public.%s to service_role', f);
  end loop;
  grant execute on function public.xml_monitor_indicar_pasta(uuid, text, text) to authenticated;
end $$;

notify pgrst, 'reload schema';
commit;
