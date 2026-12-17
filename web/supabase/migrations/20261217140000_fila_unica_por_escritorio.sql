-- Spec 02 (V1.0.0): uma tarefa ativa por escritório, pedido repetido bloqueado por 30 min e cancelamento que vale também durante a execução.
create or replace function public.xml_agendar_periodo(p_org uuid, p_criado_por uuid, p_inicio date, p_fim date,
  p_executar timestamptz, p_origem text, p_nome text, p_empresas jsonb, p_certificado uuid default null)
returns uuid[] language plpgsql security invoker set search_path = public as $$
declare v_mes date; v_ag uuid; v_ids uuid[]:='{}'; v_item record; v_total int; v_inseridas int;
begin
  if p_origem is null or p_origem not in ('sefaz','nfse') or p_inicio is null or p_fim is null
    or extract(day from p_inicio)<>1 or extract(day from p_fim)<>1 or p_inicio>p_fim
    or p_inicio < (case when p_origem='nfse' then date '2023-01-01' else date '2006-01-01' end)
    or p_fim>date_trunc('month',now() at time zone 'America/Sao_Paulo')::date then raise exception 'Período inválido'; end if;
  if not exists(select 1 from public.organizacoes where id=p_org and ativo) then raise exception 'Escritório inativo'; end if;
  if p_empresas is null or jsonb_typeof(p_empresas)<>'array' or jsonb_array_length(p_empresas)=0 then raise exception 'Escolha as empresas'; end if;
  v_total:=jsonb_array_length(p_empresas);
  if (select count(distinct x.id) from jsonb_to_recordset(p_empresas) x(id uuid,tipos text[]))<>v_total then raise exception 'Empresas repetidas'; end if;
  for v_item in select * from jsonb_to_recordset(p_empresas) x(id uuid,tipos text[]) loop
    if v_item.id is null or coalesce(cardinality(v_item.tipos),0)=0 or array_position(v_item.tipos,null) is not null then raise exception 'Serviços inválidos'; end if;
    if p_origem='sefaz' then
      if not exists(select 1 from public.xml_empresas where id=v_item.id and org_id=p_org)
        or not(v_item.tipos <@ array['nfe_saida','nfe_entrada','nfce','cte','faturas','extrato','omissao','certidao','cartao','mei']) then raise exception 'Empresa ou serviço SEFAZ inválido'; end if;
    else
      if not exists(select 1 from public.xml_nfse_empresas where id=v_item.id and org_id=p_org)
        or not(v_item.tipos <@ array['nfse_emitidas','nfse_recebidas','nfse_pdf','nfse_retencoes']) then raise exception 'Empresa ou serviço NFS-e inválido'; end if;
    end if;
  end loop;
  if p_certificado is not null and (p_origem<>'nfse' or not exists(select 1 from public.xml_nfse_certificados where id=p_certificado and org_id=p_org)) then raise exception 'Certificado inválido'; end if;
  for v_mes in select d::date from generate_series(p_inicio,p_fim,interval '1 month') d loop
    if exists (select 1 from public.xml_agendamentos g
                where g.org_id = p_org and g.origem = p_origem and g.competencia = v_mes and g.criado_em > now() - interval '30 minutes'
                  and exists (select 1 from public.xml_tarefas t where t.agendamento_id = g.id and t.status <> 'cancelado')
                  and not exists (select 1 from jsonb_to_recordset(p_empresas) x(id uuid, tipos text[])
                                   where not exists (select 1 from public.xml_tarefas t
                                                      where t.agendamento_id = g.id and t.status <> 'cancelado'
                                                        and coalesce(t.empresa_id, t.nfse_empresa_id) = x.id and t.tipos @> x.tipos))) then
      raise exception 'Pedido repetido: já existe um pedido igual feito há menos de 30 minutos. Cancele o anterior para pedir de novo.';
    end if;
    insert into public.xml_agendamentos(org_id,criado_por,competencia,executar_em,total,origem,nome_arquivo,certificado_id)
      values(p_org,p_criado_por,v_mes,coalesce(p_executar,now()),v_total,p_origem,left(coalesce(p_nome,''),200),p_certificado) returning id into v_ag;
    if p_origem='sefaz' then
      insert into public.xml_tarefas(org_id,agendamento_id,empresa_id,ie,nome,codigo,tipos)
        select p_org,v_ag,e.id,e.ie,e.nome,e.codigo,x.tipos from jsonb_to_recordset(p_empresas) x(id uuid,tipos text[])
          join public.xml_empresas e on e.id=x.id and e.org_id=p_org;
    else
      insert into public.xml_tarefas(org_id,agendamento_id,nfse_empresa_id,ie,nome,codigo,tipos)
        select p_org,v_ag,e.id,e.cnpj,e.nome,e.codigo,x.tipos from jsonb_to_recordset(p_empresas) x(id uuid,tipos text[])
          join public.xml_nfse_empresas e on e.id=x.id and e.org_id=p_org;
    end if;
    get diagnostics v_inseridas = row_count;
    if v_inseridas<>v_total then raise exception 'Cadastro de empresas alterado durante o agendamento; tente novamente'; end if;
    v_ids:=array_append(v_ids,v_ag);
  end loop;
  return v_ids;
end $$;
create or replace function public.xml_atf_reservar_lote(p_robo text, p_login text default '', p_max integer default 15)
returns table (id uuid, ie text, cnpj text, nome text, codigo text, tipos text[], data_inicio date, data_fim date,
               login_atf text, senha_cifrada text, org_id uuid, org_nome text, tentativa_id uuid)
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
#variable_conflict use_column
begin
  -- Fila por escritório: quem escolhe tarefas entra um de cada vez, para que duas chamadas simultâneas não reservem o mesmo escritório.
  perform pg_advisory_xact_lock(hashtext('lotivisse_fila_tarefas'));
  update public.xml_tarefas t set status = 'pendente', iniciado_em = null, robo = null, tentativa_id = null, reserva_ate = null
    from public.xml_agendamentos a, public.organizacoes o
   where t.agendamento_id = a.id and a.origem = 'sefaz' and o.id = t.org_id and o.ativo
     and t.status = 'processando' and coalesce(t.reserva_ate, t.iniciado_em + interval '90 minutes') <= statement_timestamp();

  update public.xml_tarefas t set status = 'erro', concluido_em = now(),
         mensagem = 'Empresa, agendamento ou acesso do ATF incompatível com a organização da tarefa.'
    from public.xml_agendamentos a, public.organizacoes o
   where t.agendamento_id = a.id and a.origem = 'sefaz' and o.id = t.org_id and o.ativo
     and t.status = 'pendente' and a.executar_em <= now()
     and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
     and (a.org_id <> t.org_id or t.nfse_empresa_id is not null or not exists (
       select 1 from public.xml_empresas e
       join public.xml_acessos c on c.id = e.acesso_id and c.org_id = e.org_id
       where e.id = t.empresa_id and e.org_id = t.org_id and e.ie = t.ie
     ));

  perform public.xml_mei_limpar_fila();

  -- Escolhe um acesso e um período exato. SKIP LOCKED pula tarefas já travadas por outra sessão.
  return query
  with grupo as (
    select c.id as acesso_id, a.data_inicio, a.data_fim
      from public.xml_tarefas t
      join public.xml_agendamentos a on a.id = t.agendamento_id and a.org_id = t.org_id
      join public.organizacoes o on o.id = t.org_id and o.ativo
      join public.xml_empresas e on e.id = t.empresa_id and e.org_id = t.org_id and e.ie = t.ie
      join public.xml_acessos c on c.id = e.acesso_id and c.org_id = t.org_id
     where t.status = 'pendente' and a.origem = 'sefaz' and a.executar_em <= now()
     and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
       and t.nfse_empresa_id is null
       and not exists (select 1 from public.xml_tarefas p
                        where p.org_id = t.org_id and p.status = 'processando'
                          and coalesce(p.reserva_ate, p.iniciado_em + interval '90 minutes') > statement_timestamp())
     order by (c.login is not distinct from nullif(p_login, '')) desc, a.executar_em, t.criado_em, t.id
     limit 1 for update of t skip locked
  ), lote as (
    select t.id, t.ie, e.cnpj, t.nome, t.codigo, t.tipos, a.data_inicio, a.data_fim,
           c.login, c.senha_cifrada, t.org_id, o.nome as org_nome, a.executar_em, t.criado_em
      from grupo g
      join public.xml_acessos c on c.id = g.acesso_id
      join public.xml_empresas e on e.acesso_id = c.id and e.org_id = c.org_id
      join public.xml_tarefas t on t.empresa_id = e.id and t.org_id = e.org_id and t.ie = e.ie
      join public.xml_agendamentos a on a.id = t.agendamento_id and a.org_id = t.org_id
      join public.organizacoes o on o.id = t.org_id and o.ativo
     where t.status = 'pendente' and a.origem = 'sefaz' and a.executar_em <= now()
     and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
       and t.nfse_empresa_id is null and a.data_inicio = g.data_inicio and a.data_fim = g.data_fim
     order by a.executar_em, t.criado_em, t.id
     limit greatest(1, least(p_max, 50))
     for update of t skip locked for share of a, o, e, c
  ), retiradas as (
    update public.xml_tarefas t set status = 'processando', iniciado_em = statement_timestamp(), robo = p_robo,
           tentativa_id = gen_random_uuid(), reserva_ate = statement_timestamp() + interval '90 minutes',
           tentar_novamente_em = null
      from lote l where t.id = l.id returning t.id, t.tentativa_id
  )
  select l.id, l.ie, l.cnpj, l.nome, l.codigo, l.tipos, l.data_inicio, l.data_fim,
         l.login, l.senha_cifrada, l.org_id, l.org_nome, r.tentativa_id
    from lote l join retiradas r on r.id = l.id
   order by l.executar_em, l.criado_em, l.id;
end $$;
create or replace function public.xml_nfse_reservar_lote(p_robo text, p_max integer default 10)
returns table (id uuid, cnpj text, nome text, codigo text, tipos text[], data_inicio date, data_fim date,
               certificado_cnpj text, pfx_cifrado text, senha_cifrada text, org_id uuid, org_nome text, procurador boolean, mei boolean, mei_bloqueado boolean,
               tentativa_id uuid)
-- Executa com as permissões do proprietário. A concessão ao serviço limita quem pode chamar.
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
#variable_conflict use_column
begin
  -- Fila por escritório: quem escolhe tarefas entra um de cada vez, para que duas chamadas simultâneas não reservem o mesmo escritório.
  perform pg_advisory_xact_lock(hashtext('lotivisse_fila_tarefas'));
  update public.xml_tarefas t set status = 'pendente', iniciado_em = null, robo = null, tentativa_id = null, reserva_ate = null
    from public.xml_agendamentos a, public.organizacoes o
   where t.agendamento_id = a.id and a.origem = 'nfse' and o.id = t.org_id and o.ativo
     and t.status = 'processando' and coalesce(t.reserva_ate, t.iniciado_em + interval '90 minutes') <= statement_timestamp();

  update public.xml_tarefas t set status = 'erro', concluido_em = now(),
         mensagem = 'Empresa ou agendamento da NFS-e incompatível com a organização da tarefa.'
    from public.xml_agendamentos a, public.organizacoes o
   where t.agendamento_id = a.id and a.origem = 'nfse' and o.id = t.org_id and o.ativo
     and t.status = 'pendente' and a.executar_em <= now()
     and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
     and (a.org_id <> t.org_id or t.empresa_id is not null or not exists (
       select 1 from public.xml_nfse_empresas e
       where e.id = t.nfse_empresa_id and e.org_id = t.org_id and e.cnpj = t.ie
     ));

  update public.xml_tarefas t set status = 'certificado', concluido_em = now(),
         mensagem = 'Sem certificado A1 autorizado da empresa, matriz ou procurador nesta organização.'
    from public.xml_agendamentos a, public.organizacoes o, public.xml_nfse_empresas e
   where t.agendamento_id = a.id and a.org_id = t.org_id and a.origem = 'nfse' and a.executar_em <= now()
     and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
     and o.id = t.org_id and o.ativo and t.empresa_id is null and t.status = 'pendente'
     and e.id = t.nfse_empresa_id and e.org_id = t.org_id and e.cnpj = t.ie
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = t.org_id and (a.certificado_id is null or c.id = a.certificado_id)
                        and ((length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8)) or c.procurador));

  -- Reserva e credenciais saem das mesmas linhas. Os bloqueios mantêm os vínculos durante a operação.
  return query
  with lote as (
    select t.id, e.cnpj, t.nome, t.codigo, t.tipos, a.data_inicio, a.data_fim, c.cnpj as certificado_cnpj,
           c.pfx_cifrado, c.senha_cifrada, t.org_id, o.nome as org_nome, c.procurador,
           a.competencia, a.executar_em, t.criado_em
      from public.xml_tarefas t
      join public.xml_agendamentos a on a.id = t.agendamento_id and a.org_id = t.org_id
      join public.organizacoes o on o.id = t.org_id and o.ativo
      join public.xml_nfse_empresas e on e.id = t.nfse_empresa_id and e.org_id = t.org_id and e.cnpj = t.ie
      cross join lateral (
        select c.cnpj, c.pfx_cifrado, c.senha_cifrada,
               (c.cnpj <> e.cnpj and not (length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8))) as procurador
          from public.xml_nfse_certificados c
         where c.org_id = t.org_id and (a.certificado_id is null or c.id = a.certificado_id)
                        and ((length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8)) or c.procurador)
         order by (c.cnpj = e.cnpj) desc, (length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8)) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc, c.id
         limit 1 for share of c
      ) c
     where t.status = 'pendente' and a.origem = 'nfse' and a.executar_em <= now()
     and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp()) and t.empresa_id is null
       and not exists (select 1 from public.xml_tarefas p
                        where p.org_id = t.org_id and p.status = 'processando'
                          and coalesce(p.reserva_ate, p.iniciado_em + interval '90 minutes') > statement_timestamp())
       and a.id = (select a2.id from public.xml_tarefas t2 join public.xml_agendamentos a2 on a2.id = t2.agendamento_id
                    where t2.org_id = t.org_id and t2.status = 'pendente' and a2.origem = 'nfse' and a2.executar_em <= now()
                      and (t2.tentar_novamente_em is null or t2.tentar_novamente_em <= statement_timestamp()) and t2.empresa_id is null
                    order by a2.executar_em, a2.criado_em, a2.id limit 1)
     order by a.executar_em, t.criado_em, t.id
     limit greatest(1, least(p_max, 50))
     for update of t skip locked for share of a, o, e
  ), retiradas as (
    update public.xml_tarefas t set status = 'processando', iniciado_em = statement_timestamp(), robo = p_robo,
           tentativa_id = gen_random_uuid(), reserva_ate = statement_timestamp() + interval '90 minutes',
           tentar_novamente_em = null
      from lote l where t.id = l.id returning t.id, t.tentativa_id
  )
  select l.id, l.cnpj, l.nome, l.codigo, l.tipos, l.data_inicio, l.data_fim,
         l.certificado_cnpj, l.pfx_cifrado, l.senha_cifrada, l.org_id, l.org_nome, l.procurador,
         (exists (select 1 from public.xml_mei_cadastros m
                   where m.org_id = l.org_id and m.cnpj = l.cnpj and m.ativo
                     and l.competencia >= m.inicio_mei and (m.fim_mei is null or l.competencia <= m.fim_mei))
          or (not exists (select 1 from public.xml_mei_cadastros m where m.org_id = l.org_id and m.cnpj = l.cnpj)
              and exists (select 1 from public.xml_empresas s where s.org_id = l.org_id and s.cnpj = l.cnpj and 'mei' = any(s.tipos)))),
         not public.xml_mei_pode_consultar(l.org_id, l.cnpj, l.competencia), r.tentativa_id
    from lote l join retiradas r on r.id = l.id
   order by l.executar_em, l.criado_em, l.id;
end $$;
-- Cancelar também vale para o que já está em andamento: a tentativa perde a autorização e seus retornos tardios são recusados.
create or replace function public.xml_cancelar_agendamento(p_id uuid) returns integer
language plpgsql security definer set search_path = public as $$
declare n integer;
begin
  update public.xml_tarefas set status = 'cancelado', concluido_em = now(), mensagem = 'Cancelado pelo usuário.',
         tentativa_id = null, reserva_ate = null
   where agendamento_id = p_id and status in ('pendente', 'processando')
     and (org_id = (select public.minha_org()) or public.sou_admin());
  get diagnostics n = row_count;
  return n;
end $$;
