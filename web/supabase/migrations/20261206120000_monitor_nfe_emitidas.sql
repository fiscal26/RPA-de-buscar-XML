-- Monitor Fiscal · NF-e (55) emitidas: as notas de saída que a empresa emite.
-- O robô descobre as notas pela numeração de cada série (consulta de protocolo da SVRS NF-e com o A1 do emitente),
-- confere a situação e baixa o XML autorizado pela consulta completa do Portal DF-e da SVRS (DANFE gerado do XML).
-- O escritório informa uma nota de referência por série (chave ou XML). Reaplicável, sem apagar dados.
begin;

create table if not exists public.xml_nfe_emit_monitor (
  id               uuid primary key default gen_random_uuid(),
  org_id           uuid not null references public.organizacoes(id) on delete cascade,
  cnpj             text not null check (cnpj ~ '^[0-9]{14}$'),
  nome             text not null default '',
  codigo           text not null default '',
  uf               text not null default '',
  cuf              text not null default '' check (cuf ~ '^([0-9]{2})?$'),
  ie               text not null default '',             -- lida do XML enviado (só para conferência)
  ativo            boolean not null default true,
  baixar_xml       boolean not null default true,        -- baixar o XML autorizado no Portal DF-e da SVRS
  reconsultar      boolean not null default false,       -- pedido do cliente: consultar de novo a situação das notas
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
create index if not exists xml_nfe_emit_monitor_fila_idx on public.xml_nfe_emit_monitor (proxima_consulta) where ativo;

-- Uma linha por série: de onde a busca parte, até onde a numeração já foi conferida e se a captura está ligada
create table if not exists public.xml_nfe_emit_series (
  monitor_id       uuid not null references public.xml_nfe_emit_monitor(id) on delete cascade,
  serie            text not null check (serie ~ '^[0-9]{3}$'),
  chave_referencia text not null check (chave_referencia ~ '^[0-9]{44}$'),
  ativa            boolean not null default true,
  maior_numero     integer,
  menor_consultado integer,
  vagos            integer[] not null default '{}',
  atualizado_em    timestamptz not null default now(),
  primary key (monitor_id, serie)
);

create table if not exists public.xml_nfe_emit_notas (
  org_id            uuid not null references public.organizacoes(id) on delete cascade,
  chave             text not null check (chave ~ '^[0-9]{44}$'),
  cnpj              text not null,                        -- a empresa monitorada (emitente)
  serie             text not null default '',
  numero            integer not null default 0,
  emissao           timestamptz,
  valor             numeric(15,2),
  situacao          text not null default 'pendente' check (situacao in ('pendente', 'autorizada', 'cancelada', 'denegada')),
  protocolo         text not null default '',
  autorizacao       timestamptz,
  destinatario_doc  text not null default '',
  destinatario_nome text not null default '',
  natureza          text not null default '',
  xml               text,                                 -- XML autorizado (nfeProc), lido pelas rotas do servidor
  danfe             boolean not null default false,       -- DANFE gerado do XML na pasta da empresa
  arquivos          boolean not null default false,       -- XML salvo na pasta da empresa (Google Drive)
  problema_xml      text not null default '',             -- por que o XML ainda não veio
  reaproveitada     boolean not null default false,
  situacao_em       timestamptz,
  xml_pronto        boolean generated always as (xml is not null) stored,
  encontrada_em     timestamptz not null default now(),
  primary key (org_id, chave)
);
create index if not exists xml_nfe_emit_notas_empresa_idx on public.xml_nfe_emit_notas (org_id, cnpj, emissao desc);

alter table public.xml_nfe_emit_monitor enable row level security;
alter table public.xml_nfe_emit_series  enable row level security;
alter table public.xml_nfe_emit_notas   enable row level security;
drop policy if exists xml_nfe_emit_monitor_ler on public.xml_nfe_emit_monitor;
create policy xml_nfe_emit_monitor_ler on public.xml_nfe_emit_monitor for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));
drop policy if exists xml_nfe_emit_series_ler on public.xml_nfe_emit_series;
create policy xml_nfe_emit_series_ler on public.xml_nfe_emit_series for select to authenticated
  using (exists (select 1 from public.xml_nfe_emit_monitor m where m.id = monitor_id
                  and ((select public.sou_admin()) or m.org_id = (select public.minha_org()))));
drop policy if exists xml_nfe_emit_notas_ler on public.xml_nfe_emit_notas;
create policy xml_nfe_emit_notas_ler on public.xml_nfe_emit_notas for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));
-- o XML autorizado é lido pelas rotas do portal (servidor), não pelo navegador
revoke all on public.xml_nfe_emit_monitor, public.xml_nfe_emit_series, public.xml_nfe_emit_notas from anon, authenticated;
grant select on public.xml_nfe_emit_monitor to authenticated;
grant select on public.xml_nfe_emit_series to authenticated;
grant select (org_id, chave, cnpj, serie, numero, emissao, valor, situacao, protocolo, autorizacao, destinatario_doc,
              destinatario_nome, natureza, danfe, arquivos, problema_xml, reaproveitada, situacao_em, encontrada_em, xml_pronto)
  on public.xml_nfe_emit_notas to authenticated;

-- Fila do robô: empresas cuja consulta venceu, com o A1 dela (ou o da matriz, mesma raiz do CNPJ), as séries ligadas,
-- os números já conhecidos e as notas que esperam a situação ou o XML
create or replace function public.xml_nfe_emit_pegar_monitor(p_robo text, p_max integer default 4)
returns table (id uuid, cnpj text, nome text, codigo text, uf text, cuf text, baixar_xml boolean, reconsultar boolean,
               org_nome text, certificado_cnpj text, pfx_cifrado text, senha_cifrada text,
               series jsonb, conhecidos jsonb, documentos jsonb, situacao jsonb, org_id uuid, tentativa_id uuid)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_ids uuid[];
begin
  update public.xml_nfe_emit_monitor set status = 'fila', iniciado_em = null, robo = null, tentativa_id = null
   where status = 'processando'
     and (tentativa_id is null or iniciado_em is null or iniciado_em <= now() - interval '90 minutes');

  update public.xml_nfe_emit_monitor m set status = 'certificado', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Sem certificado A1 desta empresa (nem da matriz). Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8));

  update public.xml_nfe_emit_monitor m set status = 'referencia', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Falta nota de referência: informe a chave (ou o XML) de uma NF-e emitida de cada série.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa);

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfe_emit_monitor m
     where m.ativo and m.status not in ('processando', 'certificado', 'referencia') and m.proxima_consulta <= now()
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfe_emit_monitor set status = 'processando', iniciado_em = clock_timestamp(), robo = p_robo,
         tentativa_id = gen_random_uuid()
   where xml_nfe_emit_monitor.id = any(v_ids);

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.uf, m.cuf, m.baixar_xml, m.reconsultar, o.nome,
         c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('serie', s.serie, 'chave_referencia', s.chave_referencia,
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos)
                                     order by s.serie)
                     from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa), '[]'::jsonb),
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfe_emit_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
         -- autorizadas que ainda não estão na pasta: as com XML enviado pelo escritório (qualquer data) e as sem XML
         -- dos últimos 180 dias (depois disso a consulta completa da SEFAZ não mostra mais a nota)
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie, 'xml', d.xml)
                                    order by d.tem_xml desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.emissao, n.xml, n.xml is not null as tem_xml
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada' and not n.arquivos
                              and (n.xml is not null or n.emissao > now() - interval '180 days')
                            order by n.xml is not null desc, n.emissao desc limit 200) d), '[]'::jsonb),
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and n.emissao > now() - interval '120 days')
                                            or (n.emissao > now() - interval '2 days'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours'))))
                            order by pendente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfe_emit_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8)
       order by (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
end $$;

create or replace function public.xml_nfe_emit_confirmar(p_id uuid, p_tentativa uuid)
returns boolean language plpgsql security invoker set search_path = '' as $$
begin
  update public.xml_nfe_emit_monitor
     set iniciado_em = clock_timestamp()
   where id = p_id and status = 'processando' and ativo and tentativa_id = p_tentativa
     and iniciado_em > clock_timestamp() - interval '90 minutes';
  return found;
end $$;

create or replace function public.xml_nfe_emit_devolver(p_id uuid, p_tentativa uuid)
returns boolean language plpgsql security invoker set search_path = '' as $$
begin
  update public.xml_nfe_emit_monitor
     set status = 'fila', iniciado_em = null, robo = null, tentativa_id = null
   where id = p_id and status = 'processando' and tentativa_id = p_tentativa
     and iniciado_em > clock_timestamp() - interval '90 minutes';
  return found;
end $$;

create or replace function public.xml_nfe_emit_concluir(p_id uuid, p_tentativa uuid, p_series jsonb, p_notas jsonb, p_status text,
                                                       p_mensagem text, p_espera_minutos integer default 0,
                                                       p_reconsultado boolean default false)
returns integer
language plpgsql security definer set search_path = public as $$
declare
  m public.xml_nfe_emit_monitor;
  v_novas integer := 0;
begin
  select * into m from public.xml_nfe_emit_monitor where id = p_id for update;
  if not found or not m.ativo or m.status <> 'processando' or p_tentativa is null
      or m.tentativa_id is distinct from p_tentativa or m.iniciado_em is null
      or m.iniciado_em <= clock_timestamp() - interval '90 minutes' then
    return null;
  end if;

  with dados as (
    select n.* from jsonb_to_recordset(coalesce(p_notas, '[]'::jsonb)) as n(
      chave text, serie text, numero integer, emissao timestamptz, valor numeric, situacao text, protocolo text,
      autorizacao timestamptz, destinatario_doc text, destinatario_nome text, natureza text, xml text, danfe boolean,
      arquivos boolean, problema_xml text, documentos boolean, reaproveitada boolean, situacao_consultada boolean)
     where n.chave ~ '^[0-9]{44}$' and substr(n.chave, 7, 14) = m.cnpj and substr(n.chave, 21, 2) = '55'
  ), gravadas as (
    insert into public.xml_nfe_emit_notas as t (org_id, chave, cnpj, serie, numero, emissao, valor, situacao, protocolo,
                                               autorizacao, destinatario_doc, destinatario_nome, natureza, xml, danfe,
                                               arquivos, problema_xml, reaproveitada, situacao_em)
    select m.org_id, d.chave, m.cnpj, coalesce(d.serie, substr(d.chave, 23, 3)), coalesce(d.numero, substr(d.chave, 26, 9)::integer),
           d.emissao, d.valor,
           case when d.situacao in ('autorizada', 'cancelada', 'denegada') then d.situacao else 'pendente' end,
           coalesce(d.protocolo, ''), d.autorizacao, coalesce(d.destinatario_doc, ''), coalesce(d.destinatario_nome, ''),
           coalesce(d.natureza, ''), case when d.documentos then d.xml end, coalesce(d.danfe, false),
           coalesce(d.arquivos, false), coalesce(d.problema_xml, ''), coalesce(d.reaproveitada, false),
           case when d.situacao_consultada then now() end
      from dados d
    on conflict (org_id, chave) do update set
      serie        = excluded.serie,
      numero       = excluded.numero,
      emissao      = coalesce(excluded.emissao, t.emissao),
      valor        = coalesce(excluded.valor, t.valor),
      situacao     = case when t.situacao = 'cancelada' or excluded.situacao = 'cancelada' then 'cancelada'
                          when t.situacao = 'denegada' or excluded.situacao = 'denegada' then 'denegada'
                          when excluded.situacao = 'autorizada' then 'autorizada' else t.situacao end,
      protocolo    = coalesce(nullif(excluded.protocolo, ''), t.protocolo),
      autorizacao  = coalesce(excluded.autorizacao, t.autorizacao),
      destinatario_doc  = coalesce(nullif(excluded.destinatario_doc, ''), t.destinatario_doc),
      destinatario_nome = coalesce(nullif(excluded.destinatario_nome, ''), t.destinatario_nome),
      natureza     = coalesce(nullif(excluded.natureza, ''), t.natureza),
      -- o XML só muda quando o robô o leu nesta rodada; nunca apaga o que já havia
      xml          = coalesce(excluded.xml, t.xml),
      danfe        = t.danfe or excluded.danfe,
      arquivos     = t.arquivos or excluded.arquivos,
      problema_xml = case when t.arquivos or excluded.arquivos then '' else coalesce(nullif(excluded.problema_xml, ''), t.problema_xml) end,
      reaproveitada = t.reaproveitada or excluded.reaproveitada,
      situacao_em  = greatest(t.situacao_em, excluded.situacao_em)
    returning (xmax = 0) as nova
  )
  select count(*) filter (where nova) into v_novas from gravadas;

  update public.xml_nfe_emit_series s set
    maior_numero = greatest(s.maior_numero, x.maior_numero),
    menor_consultado = case when x.menor_consultado is null then s.menor_consultado
                            else least(coalesce(s.menor_consultado, x.menor_consultado), x.menor_consultado) end,
    vagos = coalesce(x.vagos, s.vagos),
    atualizado_em = now()
    from jsonb_to_recordset(coalesce(p_series, '[]'::jsonb)) as x(serie text, maior_numero integer, menor_consultado integer, vagos integer[])
   where s.monitor_id = p_id and s.serie = x.serie;

  update public.xml_nfe_emit_monitor set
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
create or replace function public.xml_nfe_emit_consultar_agora(p_id uuid) returns timestamptz
language plpgsql security definer set search_path = public as $$
declare v timestamptz;
begin
  update public.xml_nfe_emit_monitor
     set proxima_consulta = now(), status = case when status in ('erro', 'certificado', 'referencia') then 'fila' else status end
   where id = p_id and ativo and status <> 'processando'
     and (org_id = (select public.minha_org()) or public.sou_admin())
  returning proxima_consulta into v;
  return v;
end $$;

create or replace function public.xml_nfe_emit_pedir_reconsulta(p_id uuid) returns boolean
language plpgsql security definer set search_path = public as $$
begin
  update public.xml_nfe_emit_monitor set reconsultar = true, proxima_consulta = now(),
         status = case when status in ('erro', 'certificado', 'referencia') then 'fila' else status end
   where id = p_id and ativo and status <> 'processando'
     and (org_id = (select public.minha_org()) or public.sou_admin());
  return found;
end $$;

-- Totais do período por empresa, sob a RLS das notas
create or replace function public.xml_nfe_emit_resumo(p_inicio timestamptz, p_fim timestamptz)
returns jsonb language sql stable security invoker set search_path = '' as $$
  select coalesce(jsonb_agg(to_jsonb(r)), '[]'::jsonb) from (
    select org_id, cnpj, count(*) as notas,
           coalesce(sum(valor) filter (where situacao = 'autorizada'), 0) as valor,
           count(*) filter (where situacao = 'cancelada') as canceladas,
           count(*) filter (where situacao = 'autorizada' and not xml_pronto) as sem_xml,
           max(emissao) as ultima, array_agg(distinct serie) as series
      from public.xml_nfe_emit_notas
     where emissao >= p_inicio and emissao < p_fim
     group by org_id, cnpj) r
$$;

grant select (id, status, ativo, tentativa_id, iniciado_em), update (status, iniciado_em, robo, tentativa_id)
  on public.xml_nfe_emit_monitor to service_role;

revoke all on function public.xml_nfe_emit_confirmar(uuid, uuid) from public, anon, authenticated;
revoke all on function public.xml_nfe_emit_devolver(uuid, uuid) from public, anon, authenticated;
revoke all on function public.xml_nfe_emit_pegar_monitor(text, integer) from public, anon, authenticated;
revoke all on function public.xml_nfe_emit_concluir(uuid, uuid, jsonb, jsonb, text, text, integer, boolean) from public, anon, authenticated;
grant execute on function public.xml_nfe_emit_confirmar(uuid, uuid) to service_role;
grant execute on function public.xml_nfe_emit_devolver(uuid, uuid) to service_role;
grant execute on function public.xml_nfe_emit_pegar_monitor(text, integer) to service_role;
grant execute on function public.xml_nfe_emit_concluir(uuid, uuid, jsonb, jsonb, text, text, integer, boolean) to service_role;
revoke all on function public.xml_nfe_emit_consultar_agora(uuid) from public, anon;
revoke all on function public.xml_nfe_emit_pedir_reconsulta(uuid) from public, anon;
revoke all on function public.xml_nfe_emit_resumo(timestamptz, timestamptz) from public, anon;
grant execute on function public.xml_nfe_emit_consultar_agora(uuid) to authenticated;
grant execute on function public.xml_nfe_emit_pedir_reconsulta(uuid) to authenticated;
grant execute on function public.xml_nfe_emit_resumo(timestamptz, timestamptz) to authenticated;

notify pgrst, 'reload schema';
commit;
