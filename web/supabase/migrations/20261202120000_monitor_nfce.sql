-- Monitor Fiscal · NFC-e (65): cupons de venda emitidos pela empresa.
-- O robô descobre as notas pela numeração de cada série (consulta de protocolo da SVRS com o A1 do emitente),
-- confere a situação, baixa o DANFE da consulta pública da SEFAZ e monta o XML de importação para o sistema contábil.
-- Reaplicável, sem apagar dados.
begin;

create table if not exists public.xml_nfce_monitor (
  id               uuid primary key default gen_random_uuid(),
  org_id           uuid not null references public.organizacoes(id) on delete cascade,
  cnpj             text not null check (cnpj ~ '^[0-9]{14}$'),
  nome             text not null default '',
  codigo           text not null default '',
  uf               text not null default '',
  cuf              text not null default '' check (cuf ~ '^([0-9]{2})?$'),
  ativo            boolean not null default true,
  danfe            boolean not null default true,      -- baixar o DANFE da consulta pública (captcha) e montar DANFC-e e XML
  xml_referencia   text,                               -- XML autorizado de uma NFC-e da empresa: modelo do XML de importação
  reconsultar      boolean not null default false,     -- pedido do cliente: consultar de novo a situação das notas
  status           text not null default 'fila'
                   check (status in ('fila', 'processando', 'ok', 'erro', 'certificado', 'referencia')),
  mensagem         text not null default '',
  proxima_consulta timestamptz not null default now(),
  ultima_consulta  timestamptz,
  ultima_nota_em   timestamptz,
  iniciado_em      timestamptz,
  robo             text,
  tentativa_id     uuid,
  adicionado_por   uuid references auth.users(id) on delete set null,
  criado_em        timestamptz not null default now(),
  unique (org_id, cnpj)
);
alter table public.xml_nfce_monitor add column if not exists tentativa_id uuid;
create index if not exists xml_nfce_monitor_fila_idx on public.xml_nfce_monitor (proxima_consulta) where ativo;

-- Uma linha por série: de onde a busca parte e até onde a numeração já foi conferida
create table if not exists public.xml_nfce_series (
  monitor_id       uuid not null references public.xml_nfce_monitor(id) on delete cascade,
  serie            text not null check (serie ~ '^[0-9]{3}$'),
  chave_referencia text not null check (chave_referencia ~ '^[0-9]{44}$'),
  maior_numero     integer,                            -- maior número com nota encontrada
  menor_consultado integer,                            -- até onde o histórico para trás já foi olhado
  vagos            integer[] not null default '{}',    -- números sem nota no meio da sequência (conferidos de novo)
  atualizado_em    timestamptz not null default now(),
  primary key (monitor_id, serie)
);

create table if not exists public.xml_nfce_notas (
  org_id          uuid not null references public.organizacoes(id) on delete cascade,
  chave           text not null check (chave ~ '^[0-9]{44}$'),
  cnpj            text not null,                       -- a empresa monitorada (emitente)
  serie           text not null default '',
  numero          integer not null default 0,
  emissao         timestamptz,
  valor           numeric(15,2),
  situacao        text not null default 'pendente' check (situacao in ('pendente', 'autorizada', 'cancelada', 'denegada')),
  protocolo       text not null default '',
  autorizacao     timestamptz,
  consumidor_doc  text not null default '',
  consumidor_nome text not null default '',
  pdf_sefaz       boolean not null default false,      -- PDF "Imprimir DANFE NFC-e" salvo na pasta da empresa
  danfce          boolean not null default false,      -- DANFC-e de bobina salvo na pasta da empresa
  xml_importacao  text,                                -- XML de importação (nfeProc sem assinatura) para o sistema contábil
  conferencia     text not null default '',            -- contas que não fecharam no PDF: fica fora do pacote
  reaproveitada   boolean not null default false,      -- número emitido fora da sequência da série
  reler           boolean not null default false,      -- pedido do cliente: ler o PDF da SEFAZ de novo
  situacao_em     timestamptz,                         -- última consulta da situação na SEFAZ
  xml_pronto      boolean generated always as (xml_importacao is not null and conferencia = '') stored,
  encontrada_em   timestamptz not null default now(),
  primary key (org_id, chave)
);
alter table public.xml_nfce_notas alter column situacao set default 'pendente';
alter table public.xml_nfce_notas drop constraint if exists xml_nfce_notas_situacao_check;
alter table public.xml_nfce_notas add constraint xml_nfce_notas_situacao_check
  check (situacao in ('pendente', 'autorizada', 'cancelada', 'denegada'));
create index if not exists xml_nfce_notas_empresa_idx on public.xml_nfce_notas (org_id, cnpj, emissao desc);

alter table public.xml_nfce_monitor enable row level security;
alter table public.xml_nfce_series  enable row level security;
alter table public.xml_nfce_notas   enable row level security;
drop policy if exists xml_nfce_monitor_ler on public.xml_nfce_monitor;
create policy xml_nfce_monitor_ler on public.xml_nfce_monitor for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));
drop policy if exists xml_nfce_series_ler on public.xml_nfce_series;
create policy xml_nfce_series_ler on public.xml_nfce_series for select to authenticated
  using (exists (select 1 from public.xml_nfce_monitor m where m.id = monitor_id
                  and ((select public.sou_admin()) or m.org_id = (select public.minha_org()))));
drop policy if exists xml_nfce_notas_ler on public.xml_nfce_notas;
create policy xml_nfce_notas_ler on public.xml_nfce_notas for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));
-- o XML de referência e os XML de importação são lidos pelas rotas do portal (servidor), não pelo navegador
revoke select on public.xml_nfce_monitor from anon, authenticated;
grant select (id, org_id, cnpj, nome, codigo, uf, cuf, ativo, danfe, reconsultar, status, mensagem, proxima_consulta,
              ultima_consulta, ultima_nota_em, criado_em) on public.xml_nfce_monitor to authenticated;
revoke select on public.xml_nfce_notas from anon, authenticated;
grant select (org_id, chave, cnpj, serie, numero, emissao, valor, situacao, protocolo, autorizacao, consumidor_doc,
              consumidor_nome, pdf_sefaz, danfce, conferencia, reaproveitada, reler, situacao_em, encontrada_em, xml_pronto)
  on public.xml_nfce_notas to authenticated;
grant select on public.xml_nfce_series to authenticated;

-- Fila do robô: empresas cuja consulta venceu, com o A1 dela (ou o da matriz, mesma raiz do CNPJ), as séries,
-- os números já conhecidos e as notas que esperam a situação ou os documentos
drop function if exists public.xml_nfce_pegar_monitor(text, integer);
create or replace function public.xml_nfce_pegar_monitor(p_robo text, p_max integer default 4)
returns table (id uuid, cnpj text, nome text, codigo text, uf text, cuf text, danfe boolean, reconsultar boolean,
               xml_referencia text, org_nome text, certificado_cnpj text, pfx_cifrado text, senha_cifrada text,
               series jsonb, conhecidos jsonb, documentos jsonb, situacao jsonb, org_id uuid, tentativa_id uuid)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_ids uuid[];
begin
  update public.xml_nfce_monitor set status = 'fila', iniciado_em = null, robo = null, tentativa_id = null
   where status = 'processando'
     and (tentativa_id is null or iniciado_em is null or iniciado_em <= now() - interval '90 minutes');

  update public.xml_nfce_monitor m set status = 'certificado', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Sem certificado A1 desta empresa (nem da matriz). Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8));

  update public.xml_nfce_monitor m set status = 'referencia', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Informe uma NFC-e de cada série para o robô começar a busca.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfce_series s where s.monitor_id = m.id);

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfce_monitor m
     where m.ativo and m.status not in ('processando', 'certificado', 'referencia') and m.proxima_consulta <= now()
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfce_monitor set status = 'processando', iniciado_em = clock_timestamp(), robo = p_robo, tentativa_id = gen_random_uuid()
   where xml_nfce_monitor.id = any(v_ids);

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.uf, m.cuf, m.danfe, m.reconsultar, m.xml_referencia, o.nome,
         c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('serie', s.serie, 'chave_referencia', s.chave_referencia,
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos)
                                     order by s.serie)
                     from public.xml_nfce_series s where s.monitor_id = m.id), '[]'::jsonb),
         -- números já encontrados, por série: não são procurados de novo
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfce_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
         -- notas autorizadas que ainda esperam o PDF da SEFAZ (ou que o cliente pediu para ler de novo)
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie) order by d.reler desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.reler, n.emissao from public.xml_nfce_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada'
                              and (n.reler or not n.pdf_sefaz or n.xml_importacao is null)
                            order by n.reler desc, n.emissao desc limit 200) d), '[]'::jsonb),
         -- Descobertas ainda sem situação confirmada têm prioridade, independentemente da competência.
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima
                             from public.xml_nfce_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and n.emissao > now() - interval '120 days')
                                            or (n.emissao > now() - interval '2 days'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours'))))
                            order by pendente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfce_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8)
       order by (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
end $$;

-- Antes de publicar arquivos, confirma e prorroga a reserva vigente.
create or replace function public.xml_nfce_confirmar(p_id uuid, p_tentativa uuid)
returns boolean language plpgsql security invoker set search_path = '' as $$
begin
  update public.xml_nfce_monitor
     set iniciado_em = clock_timestamp()
   where id = p_id and status = 'processando' and ativo and tentativa_id = p_tentativa
     and iniciado_em > clock_timestamp() - interval '90 minutes';
  return found;
end $$;

create or replace function public.xml_nfce_devolver(p_id uuid, p_tentativa uuid)
returns boolean language plpgsql security invoker set search_path = '' as $$
begin
  update public.xml_nfce_monitor
     set status = 'fila', iniciado_em = null, robo = null, tentativa_id = null
   where id = p_id and status = 'processando' and tentativa_id = p_tentativa
     and iniciado_em > clock_timestamp() - interval '90 minutes';
  return found;
end $$;

-- O robô devolve a rodada: grava as notas (sem perder o que já se sabia), o estado de cada série e quando
-- consultar de novo (o horário do escritório no dia seguinte, ou daqui a p_espera_minutos quando a SEFAZ pediu)
drop function if exists public.xml_nfce_concluir(uuid, jsonb, jsonb, text, text, integer, boolean);
create or replace function public.xml_nfce_concluir(p_id uuid, p_tentativa uuid, p_series jsonb, p_notas jsonb, p_status text, p_mensagem text,
                                                   p_espera_minutos integer default 0, p_reconsultado boolean default false)
returns integer
language plpgsql security definer set search_path = public as $$
declare
  m public.xml_nfce_monitor;
  v_novas integer := 0;
begin
  select * into m from public.xml_nfce_monitor where id = p_id for update;
  if not found or not m.ativo or m.status <> 'processando' or p_tentativa is null
      or m.tentativa_id is distinct from p_tentativa or m.iniciado_em is null
      or m.iniciado_em <= clock_timestamp() - interval '90 minutes' then
    return null;
  end if;

  with dados as (
    select n.* from jsonb_to_recordset(coalesce(p_notas, '[]'::jsonb)) as n(
      chave text, serie text, numero integer, emissao timestamptz, valor numeric, situacao text, protocolo text,
      autorizacao timestamptz, consumidor_doc text, consumidor_nome text, pdf_sefaz boolean, danfce boolean,
      xml_importacao text, conferencia text, documentos boolean, reaproveitada boolean, situacao_consultada boolean)
     where n.chave ~ '^[0-9]{44}$' and substr(n.chave, 7, 14) = m.cnpj and substr(n.chave, 21, 2) = '65'
  ), gravadas as (
    insert into public.xml_nfce_notas as t (org_id, chave, cnpj, serie, numero, emissao, valor, situacao, protocolo, autorizacao,
                                            consumidor_doc, consumidor_nome, pdf_sefaz, danfce, xml_importacao, conferencia,
                                            reaproveitada, situacao_em)
    select m.org_id, d.chave, m.cnpj, coalesce(d.serie, substr(d.chave, 23, 3)), coalesce(d.numero, substr(d.chave, 26, 9)::integer),
           d.emissao, d.valor,
           case when d.situacao in ('autorizada', 'cancelada', 'denegada') then d.situacao else 'pendente' end,
           coalesce(d.protocolo, ''), d.autorizacao, coalesce(d.consumidor_doc, ''), coalesce(d.consumidor_nome, ''),
           coalesce(d.pdf_sefaz, false), coalesce(d.danfce, false), d.xml_importacao, coalesce(d.conferencia, ''),
           coalesce(d.reaproveitada, false), case when d.situacao_consultada then now() end
      from dados d
    on conflict (org_id, chave) do update set
      serie        = excluded.serie,
      numero       = excluded.numero,
      emissao      = coalesce(excluded.emissao, t.emissao),
      valor        = coalesce(excluded.valor, t.valor),
      -- cancelada vale mais que autorizada (o cancelamento pode ser visto antes ou depois)
      situacao     = case when t.situacao = 'cancelada' or excluded.situacao = 'cancelada' then 'cancelada'
                          when t.situacao = 'denegada' or excluded.situacao = 'denegada' then 'denegada'
                          when excluded.situacao = 'autorizada' then 'autorizada' else t.situacao end,
      protocolo    = coalesce(nullif(excluded.protocolo, ''), t.protocolo),
      autorizacao  = coalesce(excluded.autorizacao, t.autorizacao),
      consumidor_doc  = coalesce(nullif(excluded.consumidor_doc, ''), t.consumidor_doc),
      consumidor_nome = coalesce(nullif(excluded.consumidor_nome, ''), t.consumidor_nome),
      pdf_sefaz    = t.pdf_sefaz or excluded.pdf_sefaz,
      danfce       = t.danfce or excluded.danfce,
      -- os documentos só mudam quando o robô leu o PDF nesta rodada
      xml_importacao = case when (select d.documentos from dados d where d.chave = excluded.chave)
                            then excluded.xml_importacao else t.xml_importacao end,
      conferencia  = case when (select d.documentos from dados d where d.chave = excluded.chave)
                          then excluded.conferencia else t.conferencia end,
      reler        = case when (select d.documentos from dados d where d.chave = excluded.chave) then false else t.reler end,
      reaproveitada = t.reaproveitada or excluded.reaproveitada,
      situacao_em  = greatest(t.situacao_em, excluded.situacao_em)
    returning (xmax = 0) as nova
  )
  select count(*) filter (where nova) into v_novas from gravadas;

  -- estado de cada série (só das séries que a empresa já tem)
  update public.xml_nfce_series s set
    maior_numero = greatest(s.maior_numero, x.maior_numero),
    menor_consultado = case when x.menor_consultado is null then s.menor_consultado
                            else least(coalesce(s.menor_consultado, x.menor_consultado), x.menor_consultado) end,
    vagos = coalesce(x.vagos, s.vagos),
    atualizado_em = now()
    from jsonb_to_recordset(coalesce(p_series, '[]'::jsonb)) as x(serie text, maior_numero integer, menor_consultado integer, vagos integer[])
   where s.monitor_id = p_id and s.serie = x.serie;

  update public.xml_nfce_monitor set
    status = case when p_status in ('ok', 'erro', 'certificado') then p_status else 'ok' end,
    mensagem = left(coalesce(p_mensagem, ''), 500),
    ultima_consulta = now(),
    ultima_nota_em = case when v_novas > 0 then now() else ultima_nota_em end,
    reconsultar = case when p_reconsultado then false else reconsultar end,
    proxima_consulta = case when coalesce(p_espera_minutos, 0) > 0 then now() + make_interval(mins => p_espera_minutos)
                            else public.xml_nfe_proxima(org_id, now()) end,
    iniciado_em = null, robo = null, tentativa_id = null
  where id = p_id;
  return v_novas;
end $$;

-- Ações do portal (quem é do escritório da empresa, ou o administrador)
create or replace function public.xml_nfce_consultar_agora(p_id uuid) returns timestamptz
language plpgsql security definer set search_path = public as $$
declare v timestamptz;
begin
  update public.xml_nfce_monitor
     set proxima_consulta = now(), status = case when status in ('erro', 'certificado', 'referencia') then 'fila' else status end
   where id = p_id and ativo and status <> 'processando'
     and (org_id = (select public.minha_org()) or public.sou_admin())
  returning proxima_consulta into v;
  return v;
end $$;

create or replace function public.xml_nfce_pedir_reconsulta(p_id uuid) returns boolean
language plpgsql security definer set search_path = public as $$
begin
  update public.xml_nfce_monitor set reconsultar = true, proxima_consulta = now(),
         status = case when status in ('erro', 'certificado', 'referencia') then 'fila' else status end
   where id = p_id and ativo and status <> 'processando'
     and (org_id = (select public.minha_org()) or public.sou_admin());
  return found;
end $$;

create or replace function public.xml_nfce_pedir_releitura(p_id uuid, p_chave text) returns boolean
language plpgsql security definer set search_path = public as $$
declare m public.xml_nfce_monitor;
begin
  select * into m from public.xml_nfce_monitor
   where id = p_id and (org_id = (select public.minha_org()) or public.sou_admin());
  if not found then return false; end if;
  update public.xml_nfce_notas set reler = true where org_id = m.org_id and cnpj = m.cnpj and chave = p_chave and situacao = 'autorizada';
  if not found then return false; end if;
  update public.xml_nfce_monitor set proxima_consulta = now(),
         status = case when status in ('erro', 'certificado', 'referencia') then 'fila' else status end
   where id = p_id and status <> 'processando';
  return true;
end $$;

-- Totais do mês por empresa, sob a RLS das notas
create or replace function public.xml_nfce_resumo(p_inicio timestamptz, p_fim timestamptz)
returns jsonb language sql stable security invoker set search_path = '' as $$
  select coalesce(jsonb_agg(to_jsonb(r)), '[]'::jsonb) from (
    select org_id, cnpj, count(*) as notas,
           coalesce(sum(valor) filter (where situacao = 'autorizada'), 0) as valor,
           count(*) filter (where situacao = 'cancelada') as canceladas,
           count(*) filter (where situacao = 'autorizada' and not xml_pronto) as conferir,
           max(emissao) as ultima, array_agg(distinct serie) as series
      from public.xml_nfce_notas
     where emissao >= p_inicio and emissao < p_fim
     group by org_id, cnpj) r
$$;

grant select (id, status, ativo, tentativa_id, iniciado_em), update (status, iniciado_em, robo, tentativa_id)
  on public.xml_nfce_monitor to service_role;

revoke all on function public.xml_nfce_confirmar(uuid, uuid) from public, anon, authenticated;
revoke all on function public.xml_nfce_devolver(uuid, uuid) from public, anon, authenticated;
grant execute on function public.xml_nfce_confirmar(uuid, uuid) to service_role;
grant execute on function public.xml_nfce_devolver(uuid, uuid) to service_role;
revoke all on function public.xml_nfce_pegar_monitor(text, integer) from public, anon, authenticated;
revoke all on function public.xml_nfce_concluir(uuid, uuid, jsonb, jsonb, text, text, integer, boolean) from public, anon, authenticated;
grant execute on function public.xml_nfce_pegar_monitor(text, integer) to service_role;
grant execute on function public.xml_nfce_concluir(uuid, uuid, jsonb, jsonb, text, text, integer, boolean) to service_role;
revoke all on function public.xml_nfce_consultar_agora(uuid) from public, anon;
revoke all on function public.xml_nfce_pedir_reconsulta(uuid) from public, anon;
revoke all on function public.xml_nfce_pedir_releitura(uuid, text) from public, anon;
revoke all on function public.xml_nfce_resumo(timestamptz, timestamptz) from public, anon;
grant execute on function public.xml_nfce_consultar_agora(uuid) to authenticated;
grant execute on function public.xml_nfce_pedir_reconsulta(uuid) to authenticated;
grant execute on function public.xml_nfce_pedir_releitura(uuid, text) to authenticated;
grant execute on function public.xml_nfce_resumo(timestamptz, timestamptz) to authenticated;

notify pgrst, 'reload schema';
commit;
