-- Spec 01 (V1.0.0), 01-B e contrato de tentativa: todo efeito de uma tentativa exige tentativa vigente E escritório ativo.
-- Escritório suspenso depois da reserva não conclui, não renova, não autoriza envio ao Drive e não grava notas ou histórico MEI.
-- As devoluções (xml_*_devolver, xml_devolver_tarefa_reservada) continuam exigindo só a tentativa: devolver reduz efeito.
-- Recusa não apaga nada: a reserva vence e a tarefa/monitor volta à fila quando o escritório for reativado
-- (as devoluções automáticas por prazo já exigem escritório ativo).
begin;

create or replace function public.xml_atualizar_tarefa_reservada(
  p_tarefa uuid, p_tentativa uuid, p_campos jsonb default '{}'::jsonb
) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if jsonb_typeof(p_campos) is distinct from 'object' then
    raise exception 'A atualização da tarefa precisa ser um objeto JSON.' using errcode = '22023';
  end if;
  if (p_campos - array['status','mensagem','detalhes','pasta','qtd_xml']) <> '{}'::jsonb
     or (p_campos ? 'status' and coalesce(p_campos->>'status', '') not in (
         'concluido', 'sem_notas', 'erro', 'fora_do_ar', 'certificado', 'senha_invalida')) then
    raise exception 'Campos ou estado inválidos na atualização da reserva.' using errcode = '22023';
  end if;

  update public.xml_tarefas t
     set status = coalesce(dados.status, t.status),
         mensagem = coalesce(dados.mensagem, t.mensagem),
         detalhes = coalesce(dados.detalhes, t.detalhes),
         pasta = coalesce(dados.pasta, t.pasta),
         qtd_xml = coalesce(dados.qtd_xml, t.qtd_xml),
         concluido_em = case when dados.status is null then t.concluido_em else clock_timestamp() end,
         tentativa_id = case when dados.status is null then t.tentativa_id end,
         reserva_ate = case when dados.status is null then clock_timestamp() + interval '90 minutes' end
    from jsonb_to_record(p_campos) as dados(status text, mensagem text, detalhes jsonb, pasta text, qtd_xml integer)
   where t.id = p_tarefa and t.status = 'processando' and t.tentativa_id = p_tentativa
     and t.reserva_ate > clock_timestamp()
     and exists (select 1 from public.organizacoes o where o.id = t.org_id and o.ativo);
  return found;
end $$;

create or replace function public.xml_renovar_reservas_atf(p_tentativas uuid[])
returns void language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  update public.xml_tarefas t set reserva_ate = clock_timestamp() + interval '90 minutes'
    from public.xml_agendamentos a
   where a.id = t.agendamento_id and a.org_id = t.org_id and a.origem = 'sefaz'
     and t.status = 'processando' and t.tentativa_id = any(p_tentativas)
     and t.reserva_ate > clock_timestamp()
     and exists (select 1 from public.organizacoes o where o.id = t.org_id and o.ativo);
end $$;

create or replace function public.xml_mei_registrar_tarefa_reservada(
  p_tarefa uuid, p_tentativa uuid, p_org uuid, p_ie text, p_meses jsonb, p_inicio_atividade date default null
) returns integer language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  perform 1 from public.organizacoes o where o.id = p_org for share;  -- o escritório antes da tarefa, como a suspensão
  perform 1 from public.xml_tarefas t
   where t.id = p_tarefa and t.status = 'processando' and t.tentativa_id = p_tentativa
     and t.reserva_ate > clock_timestamp()
     and exists (select 1 from public.organizacoes o where o.id = t.org_id and o.ativo)
   for update of t;
  if not found then
    return null;
  end if;
  return public.xml_mei_registrar_v2(p_tarefa, p_org, p_ie, p_meses, p_inicio_atividade);
end $$;

create or replace function public.xml_nfce_confirmar(p_id uuid, p_tentativa uuid)
returns boolean language plpgsql security invoker set search_path = '' as $$
begin
  update public.xml_nfce_monitor
     set iniciado_em = clock_timestamp()
   where id = p_id and status = 'processando' and ativo and tentativa_id = p_tentativa
     and iniciado_em > clock_timestamp() - interval '90 minutes'
     and exists (select 1 from public.organizacoes o where o.id = public.xml_nfce_monitor.org_id and o.ativo);
  return found;
end $$;

create or replace function public.xml_nfe_emit_confirmar(p_id uuid, p_tentativa uuid)
returns boolean language plpgsql security invoker set search_path = '' as $$
begin
  update public.xml_nfe_emit_monitor
     set iniciado_em = clock_timestamp()
   where id = p_id and status = 'processando' and ativo and tentativa_id = p_tentativa
     and iniciado_em > clock_timestamp() - interval '90 minutes'
     and exists (select 1 from public.organizacoes o where o.id = public.xml_nfe_emit_monitor.org_id and o.ativo);
  return found;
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

create or replace function public.xml_nfe_concluir(p_id uuid, p_ultimo_nsu bigint, p_max_nsu bigint, p_notas jsonb,
                                                  p_status text, p_mensagem text, p_espera_minutos integer default 0,
                                                  p_tentativa uuid default null)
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

-- NF-e recebidas: confirmar a reserva antes de cada ciência e de cada gravação; devolver só com a tentativa vigente.
create or replace function public.xml_nfe_confirmar(p_id uuid, p_tentativa uuid)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  update public.xml_nfe_monitor m
     set iniciado_em = clock_timestamp()
   where m.id = p_id and m.status = 'processando' and m.ativo and p_tentativa is not null and m.tentativa_id = p_tentativa
     and m.iniciado_em > clock_timestamp() - interval '90 minutes'
     and exists (select 1 from public.organizacoes o where o.id = m.org_id and o.ativo);
  return found;
end $$;

create or replace function public.xml_nfe_devolver(p_id uuid, p_tentativa uuid)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  update public.xml_nfe_monitor m
     set status = 'fila', iniciado_em = null, robo = null, tentativa_id = null
   where m.id = p_id and m.status = 'processando' and p_tentativa is not null and m.tentativa_id = p_tentativa
     and m.iniciado_em > clock_timestamp() - interval '90 minutes';
  return found;
end $$;

-- Motivo de uma recusa, para que a entrega decida entre suspender (retomar depois) e descartar (Specs 02/04).
-- null = tentativa vigente e escritório ativo.
create or replace function public.xml_tarefa_motivo_recusa(p_tarefa uuid, p_tentativa uuid)
returns text language plpgsql stable security definer set search_path = pg_catalog, pg_temp as $$
begin
  return (select case
           when t.id is null then 'inexistente'
           when t.status = 'cancelado' then 'cancelada'
           -- C10-P2-03: o escritório suspenso vem antes da tentativa. A reserva de um suspenso fica vencida até a
           -- reativação (C-2), e a entrega precisa saber que deve segurar o pedido, não descartá-lo.
           when not exists (select 1 from public.organizacoes o where o.id = t.org_id and o.ativo) then 'escritorio_inativo'
           when t.status <> 'processando' or p_tentativa is null or t.tentativa_id is distinct from p_tentativa
                or t.reserva_ate is null or t.reserva_ate <= clock_timestamp() then 'tentativa'
         end
    from (select 1) um left join public.xml_tarefas t on t.id = p_tarefa);
end $$;

revoke all on function public.xml_nfe_confirmar(uuid, uuid) from public, anon, authenticated;
grant execute on function public.xml_nfe_confirmar(uuid, uuid) to service_role;
revoke all on function public.xml_nfe_devolver(uuid, uuid) from public, anon, authenticated;
grant execute on function public.xml_nfe_devolver(uuid, uuid) to service_role;
revoke all on function public.xml_tarefa_motivo_recusa(uuid, uuid) from public, anon, authenticated;
grant execute on function public.xml_tarefa_motivo_recusa(uuid, uuid) to service_role;

notify pgrst, 'reload schema';
commit;
