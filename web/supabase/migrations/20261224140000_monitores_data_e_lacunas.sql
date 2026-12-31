-- Spec 05. (1) A nota achada só pela consulta de situação ainda não tem a data do documento: sem data, sumia do mês no portal.
-- Recebe uma data estimada, sempre dentro do mês da chave, até o XML ou o PDF trazer a verdadeira.
-- (2) Documento do Ambiente Nacional que não abre: o robô registra o NSU, tenta de novo e segue sem prender os seguintes.
alter table public.xml_nfce_notas add column if not exists emissao_estimada boolean not null default false;
alter table public.xml_nfe_emit_notas add column if not exists emissao_estimada boolean not null default false;
-- As telas leem por coluna: sem isto, a consulta inteira é recusada.
grant select (emissao_estimada) on public.xml_nfce_notas to authenticated;
grant select (emissao_estimada) on public.xml_nfe_emit_notas to authenticated;
alter table public.xml_nfe_monitor add column if not exists lacunas jsonb not null default '{}'::jsonb;

-- A autorização, se for do mês da chave. Depois dele (nota emitida no fim do mês), o último dia; sem ela, o primeiro.
create or replace function public.xml_emissao_estimada(p_chave text, p_autorizacao timestamptz)
returns timestamptz language plpgsql stable set search_path = pg_catalog, pg_temp as $$
declare
  v_inicio timestamp;
begin
  if substr(p_chave, 5, 2) !~ '^(0[1-9]|1[0-2])$' then return p_autorizacao; end if;
  v_inicio := make_timestamp(2000 + substr(p_chave, 3, 2)::int, substr(p_chave, 5, 2)::int, 1, 12, 0, 0);
  if p_autorizacao is null or (p_autorizacao at time zone 'America/Fortaleza') < date_trunc('month', v_inicio) then
    return v_inicio at time zone 'America/Fortaleza';
  end if;
  if (p_autorizacao at time zone 'America/Fortaleza') < date_trunc('month', v_inicio) + interval '1 month' then
    return p_autorizacao;
  end if;
  return (v_inicio + interval '1 month' - interval '1 day') at time zone 'America/Fortaleza';
end $$;
revoke all on function public.xml_emissao_estimada(text, timestamptz) from public, anon, authenticated;
grant execute on function public.xml_emissao_estimada(text, timestamptz) to service_role;

-- As antigas sem documento guardavam a própria autorização como emissão: também eram estimadas.
update public.xml_nfce_notas set emissao = public.xml_emissao_estimada(chave, autorizacao), emissao_estimada = true where emissao is null
    or (emissao = autorizacao and not pdf_sefaz);
update public.xml_nfe_emit_notas set emissao = public.xml_emissao_estimada(chave, autorizacao), emissao_estimada = true where emissao is null
    or (emissao = autorizacao and not arquivos and xml is null);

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
      or m.iniciado_em <= clock_timestamp() - interval '90 minutes'
      or not exists (select 1 from public.organizacoes o where o.id = m.org_id and o.ativo) then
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
                                            reaproveitada, situacao_em, emissao_estimada)
    select m.org_id, d.chave, m.cnpj, coalesce(d.serie, substr(d.chave, 23, 3)), coalesce(d.numero, substr(d.chave, 26, 9)::integer),
           coalesce(d.emissao, public.xml_emissao_estimada(d.chave, d.autorizacao)), d.valor,
           case when d.situacao in ('autorizada', 'cancelada', 'denegada') then d.situacao else 'pendente' end,
           coalesce(d.protocolo, ''), d.autorizacao, coalesce(d.consumidor_doc, ''), coalesce(d.consumidor_nome, ''),
           coalesce(d.pdf_sefaz, false), coalesce(d.danfce, false), d.xml_importacao, coalesce(d.conferencia, ''),
           coalesce(d.reaproveitada, false), case when d.situacao_consultada then now() end, d.emissao is null
      from dados d
    on conflict (org_id, chave) do update set
      serie        = excluded.serie,
      numero       = excluded.numero,
      -- a data do documento sempre vale; a estimada só melhora outra estimada (nunca troca a real)
      emissao      = case when not excluded.emissao_estimada then excluded.emissao
                          when t.emissao is null or t.emissao_estimada
                            then public.xml_emissao_estimada(t.chave, coalesce(excluded.autorizacao, t.autorizacao))
                          else t.emissao end,
      emissao_estimada = excluded.emissao_estimada and (t.emissao is null or t.emissao_estimada),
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
      or m.iniciado_em <= clock_timestamp() - interval '90 minutes'
      or not exists (select 1 from public.organizacoes o where o.id = m.org_id and o.ativo) then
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
                                               arquivos, problema_xml, reaproveitada, situacao_em, emissao_estimada)
    select m.org_id, d.chave, m.cnpj, coalesce(d.serie, substr(d.chave, 23, 3)), coalesce(d.numero, substr(d.chave, 26, 9)::integer),
           coalesce(d.emissao, public.xml_emissao_estimada(d.chave, d.autorizacao)), d.valor,
           case when d.situacao in ('autorizada', 'cancelada', 'denegada') then d.situacao else 'pendente' end,
           coalesce(d.protocolo, ''), d.autorizacao, coalesce(d.destinatario_doc, ''), coalesce(d.destinatario_nome, ''),
           coalesce(d.natureza, ''), case when d.documentos then d.xml end, coalesce(d.danfe, false),
           coalesce(d.arquivos, false), coalesce(d.problema_xml, ''), coalesce(d.reaproveitada, false),
           case when d.situacao_consultada then now() end, d.emissao is null
      from dados d
    on conflict (org_id, chave) do update set
      serie        = excluded.serie,
      numero       = excluded.numero,
      -- a data do documento sempre vale; a estimada só melhora outra estimada (nunca troca a real)
      emissao      = case when not excluded.emissao_estimada then excluded.emissao
                          when t.emissao is null or t.emissao_estimada
                            then public.xml_emissao_estimada(t.chave, coalesce(excluded.autorizacao, t.autorizacao))
                          else t.emissao end,
      emissao_estimada = excluded.emissao_estimada and (t.emissao is null or t.emissao_estimada),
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

-- NF-e recebidas: os NSU sem leitura são gravados com as notas e o cursor, na mesma transação.
drop function if exists public.xml_nfe_concluir(uuid, bigint, bigint, jsonb, text, text, integer, uuid);
create or replace function public.xml_nfe_concluir(p_id uuid, p_ultimo_nsu bigint, p_max_nsu bigint, p_notas jsonb,
                                                  p_status text, p_mensagem text, p_espera_minutos integer default 0,
                                                  p_tentativa uuid default null, p_lacunas jsonb default null)
returns integer
language plpgsql security definer set search_path = public as $$
declare
  m public.xml_nfe_monitor;
  v_novas integer := 0;
begin
  select * into m from public.xml_nfe_monitor where id = p_id for update;
  -- só a tentativa vigente conclui: uma execução vencida não encerra a reserva de outra
  if not found or not m.ativo or m.status <> 'processando' or p_tentativa is null
      or m.tentativa_id is distinct from p_tentativa or m.iniciado_em is null
      or m.iniciado_em <= clock_timestamp() - interval '90 minutes'
      or not exists (select 1 from public.organizacoes o where o.id = m.org_id and o.ativo) then
    return 0;
  end if;

  with dados as (
    select n.* from jsonb_to_recordset(coalesce(p_notas, '[]'::jsonb)) as n(
      chave text, numero text, serie text, emitente_cnpj text, emitente_nome text, emitente_uf text,
      valor numeric, emissao timestamptz, situacao text, completa boolean, manifestada boolean, pdf boolean,
      xml_consultado boolean, xml_fora_prazo boolean)
     where n.chave ~ '^[0-9]{44}$'
  ), gravadas as (
    insert into public.xml_nfe_notas as t (org_id, chave, cnpj, numero, serie, emitente_cnpj, emitente_nome, emitente_uf,
                                           valor, emissao, situacao, completa, manifestada_em, pdf, xml_consultado_em, xml_fora_prazo)
    select m.org_id, d.chave, m.cnpj, coalesce(d.numero, ''), coalesce(d.serie, ''), coalesce(d.emitente_cnpj, ''),
           coalesce(d.emitente_nome, ''), coalesce(d.emitente_uf, ''), d.valor, d.emissao,
           case when d.situacao in ('autorizada', 'cancelada', 'denegada') then d.situacao else 'autorizada' end,
           coalesce(d.completa, false), case when d.manifestada then now() end, coalesce(d.pdf, false),
           case when d.xml_consultado then now() end, coalesce(d.xml_fora_prazo, false)
      from dados d
    on conflict (org_id, chave) do update set
      numero        = coalesce(nullif(excluded.numero, ''), t.numero),
      serie         = coalesce(nullif(excluded.serie, ''), t.serie),
      emitente_cnpj = coalesce(nullif(excluded.emitente_cnpj, ''), t.emitente_cnpj),
      emitente_nome = coalesce(nullif(excluded.emitente_nome, ''), t.emitente_nome),
      emitente_uf   = coalesce(nullif(excluded.emitente_uf, ''), t.emitente_uf),
      valor         = coalesce(excluded.valor, t.valor),
      emissao       = coalesce(excluded.emissao, t.emissao),
      -- cancelada vale mais que autorizada (o evento pode chegar antes ou depois da nota)
      situacao      = case when t.situacao = 'cancelada' or excluded.situacao = 'cancelada' then 'cancelada'
                           when excluded.situacao = 'denegada' then 'denegada' else t.situacao end,
      completa      = t.completa or excluded.completa,
      manifestada_em = coalesce(t.manifestada_em, excluded.manifestada_em),
      pdf           = t.pdf or excluded.pdf,
      xml_consultado_em = greatest(t.xml_consultado_em, excluded.xml_consultado_em),
      xml_fora_prazo = t.xml_fora_prazo or excluded.xml_fora_prazo
    returning (xmax = 0) as nova
  )
  select count(*) filter (where nova) into v_novas from gravadas;

  update public.xml_nfe_monitor set
    ultimo_nsu = greatest(ultimo_nsu, coalesce(p_ultimo_nsu, 0)),
    max_nsu = greatest(max_nsu, coalesce(p_max_nsu, 0)),
    lacunas = case when jsonb_typeof(p_lacunas) = 'object' then p_lacunas else lacunas end,
    status = case when p_status in ('ok', 'erro', 'certificado') then p_status else 'ok' end,
    mensagem = left(coalesce(p_mensagem, ''), 500),
    ultima_consulta = now(),
    ultima_nota_em = case when v_novas > 0 then now() else ultima_nota_em end,
    proxima_consulta = case when coalesce(p_espera_minutos, 0) > 0 then now() + make_interval(mins => p_espera_minutos)
                            else public.xml_nfe_proxima(org_id, now()) end,
    iniciado_em = null, robo = null, tentativa_id = null
  where id = p_id;
  return v_novas;
end $$;
revoke all on function public.xml_nfe_concluir(uuid, bigint, bigint, jsonb, text, text, integer, uuid, jsonb) from public, anon, authenticated;
grant execute on function public.xml_nfe_concluir(uuid, bigint, bigint, jsonb, text, text, integer, uuid, jsonb) to service_role;

-- Os NSU sem leitura das rodadas anteriores. Só a tentativa vigente, com o escritório ativo.
drop function if exists public.xml_nfe_lacunas(uuid, uuid, jsonb);
create or replace function public.xml_nfe_lacunas(p_id uuid, p_tentativa uuid)
returns jsonb language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select m.lacunas from public.xml_nfe_monitor m
   where m.id = p_id and m.status = 'processando' and m.ativo and p_tentativa is not null and m.tentativa_id = p_tentativa
     and m.iniciado_em > clock_timestamp() - interval '90 minutes'
     and exists (select 1 from public.organizacoes o where o.id = m.org_id and o.ativo)
$$;
revoke all on function public.xml_nfe_lacunas(uuid, uuid) from public, anon, authenticated;
grant execute on function public.xml_nfe_lacunas(uuid, uuid) to service_role;

-- PO-78-32: a suspensão para as coletas sem cancelar. Desfaz a versão que cancelava, onde ela chegou a ser aplicada.
drop trigger if exists xml_suspender_coletas on public.organizacoes;
drop function if exists public.xml_suspender_coletas();
drop trigger if exists xml_conferir_fila_ativa on public.xml_tarefas;
drop function if exists public.xml_conferir_fila_ativa();
