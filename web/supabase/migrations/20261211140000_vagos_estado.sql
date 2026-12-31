-- Estado por número vago (PO-78-17): para cada número sem nota, o dia em que foi visto e a última reconsulta. O robô
-- reconsulta no máximo uma vez por dia, até o fim da competência (visto nos dias 29 a 31: até o dia 2 do mês seguinte),
-- e depois marca o número como encerrado. Coluna nova (json: número -> {visto, ultima, encerrado}); vagos que já
-- existem ficam sem registro e começam a contar no primeiro dia em que o robô os reconsultar. Reaplicável.
begin;

alter table public.xml_nfce_series add column if not exists vagos_estado jsonb not null default '{}'::jsonb;
alter table public.xml_nfe_emit_series add column if not exists vagos_estado jsonb not null default '{}'::jsonb;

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
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos, 'vagos_estado', s.vagos_estado)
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
                                       and ((m.reconsultar and n.emissao >= (date_trunc('month', now() at time zone 'America/Fortaleza') - interval '2 months') at time zone 'America/Fortaleza')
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
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos, 'vagos_estado', s.vagos_estado)
                                     order by s.serie)
                     from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa), '[]'::jsonb),
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfe_emit_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
         -- autorizadas que ainda não estão na pasta, de qualquer data: o Meu Danfe busca a nota na Receita mesmo
         -- depois dos 180 dias da consulta completa da SEFAZ. Primeiro as com XML enviado pelo escritório.
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie, 'xml', d.xml)
                                    order by d.tem_xml desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.emissao, n.xml, n.xml is not null as tem_xml
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada' and not n.arquivos
                            order by n.xml is not null desc, n.emissao desc limit 200) d), '[]'::jsonb),
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and n.emissao >= (date_trunc('month', now() at time zone 'America/Fortaleza') - interval '2 months') at time zone 'America/Fortaleza')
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
    vagos_estado = coalesce(x.vagos_estado, s.vagos_estado),
    atualizado_em = now()
    from jsonb_to_recordset(coalesce(p_series, '[]'::jsonb)) as x(serie text, maior_numero integer, menor_consultado integer, vagos integer[], vagos_estado jsonb)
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
    vagos_estado = coalesce(x.vagos_estado, s.vagos_estado),
    atualizado_em = now()
    from jsonb_to_recordset(coalesce(p_series, '[]'::jsonb)) as x(serie text, maior_numero integer, menor_consultado integer, vagos integer[], vagos_estado jsonb)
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

revoke all on function public.xml_nfce_pegar_monitor(text, integer) from public, anon, authenticated;
grant execute on function public.xml_nfce_pegar_monitor(text, integer) to service_role;
revoke all on function public.xml_nfe_emit_pegar_monitor(text, integer) from public, anon, authenticated;
grant execute on function public.xml_nfe_emit_pegar_monitor(text, integer) to service_role;
revoke all on function public.xml_nfce_concluir(uuid, uuid, jsonb, jsonb, text, text, integer, boolean) from public, anon, authenticated;
grant execute on function public.xml_nfce_concluir(uuid, uuid, jsonb, jsonb, text, text, integer, boolean) to service_role;
revoke all on function public.xml_nfe_emit_concluir(uuid, uuid, jsonb, jsonb, text, text, integer, boolean) from public, anon, authenticated;
grant execute on function public.xml_nfe_emit_concluir(uuid, uuid, jsonb, jsonb, text, text, integer, boolean) to service_role;

notify pgrst, 'reload schema';
commit;
