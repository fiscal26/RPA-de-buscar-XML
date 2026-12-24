-- Spec 02, D1, D3, D4 e D5: uma reserva por pedido, pedido repetido, pausar/cancelar em coleta e repetição automática.
-- Desenho: docs/engineering/V1.0.0-SPEC02-DESENHO.md. Aplicar depois da 20261223100000, na ordem banco, robô, portal.
-- O robô antigo não conhece a pausa nas funções antigas de reserva: só libere o portal com o robô novo ligado.
begin;

alter table public.xml_agendamentos add column if not exists pausado_em timestamptz;
-- Só pedidos feitos depois desta migração se repetem sozinhos. Os que estiverem em curso não, nem com 15 erros ou mais:
-- neles, "Reprocessar erros" continua valendo
alter table public.xml_agendamentos add column if not exists repete_erros boolean not null default false;
alter table public.xml_agendamentos alter column repete_erros set default true;

-- Tentativa cancelada que o robô ainda não confirmou ter largado: a tela mostra "Cancelando" até lá ou até o prazo
alter table public.xml_tarefas add column if not exists parada_tentativa uuid;
alter table public.xml_tarefas add column if not exists parada_ate timestamptz;
-- Primeira vez que a caixa do ATF estava ocupada para esta tarefa: limita a espera
alter table public.xml_tarefas add column if not exists adiada_desde timestamptz;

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

  -- Escolhe um acesso e um pedido (Spec 02, D1): dois pedidos juntos repetiriam a mesma empresa na rodada. SKIP LOCKED pula tarefas já travadas por outra sessão.
  return query
  with grupo as (
    select c.id as acesso_id, a.id as agendamento_id
      from public.xml_tarefas t
      join public.xml_agendamentos a on a.id = t.agendamento_id and a.org_id = t.org_id
      join public.organizacoes o on o.id = t.org_id and o.ativo
      join public.xml_empresas e on e.id = t.empresa_id and e.org_id = t.org_id and e.ie = t.ie
      join public.xml_acessos c on c.id = e.acesso_id and c.org_id = t.org_id
     where t.status = 'pendente' and a.origem = 'sefaz' and a.pausado_em is null and a.executar_em <= now()
     and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
       and t.nfse_empresa_id is null
       -- a pasta desta empresa, serviço e competência ainda tem arquivo a caminho do Drive: a coleta nova espera
       and not exists (select 1 from public.xml_entregas x
                        where x.org_id = t.org_id and x.ie = t.ie and x.competencia = a.data_inicio
                          and x.estado = 'pendente'
                          and (x.servico = any(t.tipos) or ('cte' = any(t.tipos) and x.servico in ('cte_rem', 'cte_dest'))))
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
     where t.status = 'pendente' and a.origem = 'sefaz' and a.pausado_em is null and a.executar_em <= now()
     and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
       and t.nfse_empresa_id is null and a.id = g.agendamento_id
       -- a pasta desta empresa, serviço e competência ainda tem arquivo a caminho do Drive: a coleta nova espera
       and not exists (select 1 from public.xml_entregas x
                        where x.org_id = t.org_id and x.ie = t.ie and x.competencia = a.data_inicio
                          and x.estado = 'pendente'
                          and (x.servico = any(t.tipos) or ('cte' = any(t.tipos) and x.servico in ('cte_rem', 'cte_dest'))))
     order by a.executar_em, t.criado_em, t.id
     limit greatest(1, least(p_max, 50))
     for update of t skip locked for share of a, o, e, c
  ), retiradas as (
    update public.xml_tarefas t set status = 'processando', iniciado_em = statement_timestamp(), robo = p_robo,
           tentativa_id = gen_random_uuid(), reserva_ate = statement_timestamp() + interval '90 minutes',
           tentar_novamente_em = null, detalhes = '{}'::jsonb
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
     where t.status = 'pendente' and a.origem = 'nfse' and a.pausado_em is null and a.executar_em <= now()
     and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp()) and t.empresa_id is null
       and not exists (select 1 from public.xml_tarefas p
                        where p.org_id = t.org_id and p.status = 'processando'
                          and coalesce(p.reserva_ate, p.iniciado_em + interval '90 minutes') > statement_timestamp())
       and a.id = (select a2.id from public.xml_tarefas t2 join public.xml_agendamentos a2 on a2.id = t2.agendamento_id
                    where t2.org_id = t.org_id and t2.status = 'pendente' and a2.origem = 'nfse' and a2.pausado_em is null and a2.executar_em <= now()
                      and (t2.tentar_novamente_em is null or t2.tentar_novamente_em <= statement_timestamp()) and t2.empresa_id is null
                    order by a2.executar_em, a2.criado_em, a2.id limit 1)
     order by a.executar_em, t.criado_em, t.id
     limit greatest(1, least(p_max, 50))
     for update of t skip locked for share of a, o, e
  ), retiradas as (
    update public.xml_tarefas t set status = 'processando', iniciado_em = statement_timestamp(), robo = p_robo,
           tentativa_id = gen_random_uuid(), reserva_ate = statement_timestamp() + interval '90 minutes',
           tentar_novamente_em = null, detalhes = '{}'::jsonb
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

-- Pausa a coleta do pedido. A empresa que já começou termina; as reservadas que ainda não começaram voltam à fila.
-- "Começou" = o robô já registrou algum andamento da tentativa (ele registra antes de cada consulta, e a reserva
-- limpa o andamento da tentativa anterior). As entregas seguem: não consultam a origem.
create or replace function public.xml_pedido_pausar(p_id uuid, p_org uuid) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  -- a mesma trava de quem reserva: depois de "Pausado", nenhuma empresa sai
  perform pg_advisory_xact_lock(hashtext('lotivisse_fila_tarefas'));
  update public.xml_agendamentos a set pausado_em = now()
   where a.id = p_id and a.org_id = p_org and a.pausado_em is null
     and exists (select 1 from public.xml_tarefas t where t.agendamento_id = p_id and t.status in ('pendente', 'processando'));
  if not found then return false; end if;
  update public.xml_tarefas t set status = 'pendente', iniciado_em = null, robo = null, tentativa_id = null, reserva_ate = null
   where t.agendamento_id = p_id and t.status = 'processando' and t.detalhes = '{}'::jsonb;
  return true;
end $$;

create or replace function public.xml_pausar_agendamento(p_id uuid, p_pausar boolean) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_org uuid;
begin
  select a.org_id into v_org from public.xml_agendamentos a
   where a.id = p_id and (a.org_id = (select public.minha_org()) or public.sou_admin());
  if v_org is null or p_pausar is null then return false; end if;
  if p_pausar then return public.xml_pedido_pausar(p_id, v_org); end if;
  update public.xml_agendamentos a set pausado_em = null where a.id = p_id and a.pausado_em is not null;
  if not found then return false; end if;
  -- a espera pela caixa do ATF recomeça: o tempo parado não conta
  update public.xml_tarefas t set adiada_desde = null where t.agendamento_id = p_id and t.status = 'pendente';
  return true;
end $$;

-- Cancela o que ainda não terminou, inclusive em coleta, e a repetição automática que não começou. Entrega confirmada fica.
create or replace function public.xml_pedido_cancelar(p_id uuid, p_org uuid) returns integer
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare n integer; v_pedidos uuid[];
begin
  perform pg_advisory_xact_lock(hashtext('lotivisse_fila_tarefas'));  -- antes de qualquer tarefa, como a reserva e a suspensão
  perform pg_advisory_xact_lock(hashtextextended('entrega:' || p_org::text, 0));
  select array_agg(a.id) into v_pedidos from public.xml_agendamentos a
   where a.org_id = p_org and (a.id = p_id
      or (a.reprocessamento_de = p_id and a.reprocessamento_automatico
          and not exists (select 1 from public.xml_tarefas t where t.agendamento_id = a.id and t.status not in ('pendente', 'cancelado'))));
  -- cancelada antes pela suspensão: agora foi uma pessoa, e o que tinha sido coletado não é mais entregue
  update public.xml_tarefas t set suspensa_em = null, mensagem = 'Cancelado pelo usuário.'
   where t.agendamento_id = any(v_pedidos) and t.org_id = p_org and t.suspensa_em is not null and t.entrega_desfecho is null;
  update public.xml_tarefas t set status = 'cancelado', concluido_em = now(), mensagem = 'Cancelado pelo usuário.', suspensa_em = null,
         parada_tentativa = case when t.status = 'processando' then t.tentativa_id end,
         parada_ate = case when t.status = 'processando' then t.reserva_ate end,
         tentativa_id = case when t.status = 'processando' then null else t.tentativa_id end,
         reserva_ate = null
   where t.agendamento_id = any(v_pedidos) and t.org_id = p_org and t.status in ('pendente', 'processando', 'entregando');
  get diagnostics n = row_count;
  update public.xml_entregas e set estado = 'cancelada', motivo = 'pedido_cancelado'
   where e.estado in ('pendente', 'conflito')
     and exists (select 1 from public.xml_entrega_tarefas v join public.xml_tarefas t on t.id = v.tarefa_id
                  where v.entrega_id = e.id and t.agendamento_id = any(v_pedidos))
     and not exists (select 1 from public.xml_entrega_tarefas v join public.xml_tarefas t on t.id = v.tarefa_id
                      where v.entrega_id = e.id and t.status = 'entregando');
  return n;
end $$;

create or replace function public.xml_cancelar_agendamento(p_id uuid) returns integer
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_org uuid;
begin
  select a.org_id into v_org from public.xml_agendamentos a
   where a.id = p_id and (a.org_id = (select public.minha_org()) or public.sou_admin());
  if v_org is null then return 0; end if;
  return public.xml_pedido_cancelar(p_id, v_org);
end $$;

-- O robô avisa que largou a tentativa cancelada.
create or replace function public.xml_tarefa_confirmar_parada(p_tarefa uuid, p_tentativa uuid) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  update public.xml_tarefas t set parada_tentativa = null, parada_ate = null
   where t.id = p_tarefa and t.parada_tentativa = p_tentativa;
  return found;
end $$;

-- Caixa do ATF em uso por outra consulta do mesmo login: a tarefa volta à fila e tenta de novo em 10 minutos, por até
-- 2 horas seguidas. Depois disso devolve false e o robô termina em erro: a caixa pode precisar de conferência, e a
-- releitura dela só acontece com a fila vazia. Fora esse caso, a repetição automática tenta de novo às 22h.
create or replace function public.xml_tarefa_adiar(p_tarefa uuid, p_tentativa uuid, p_mensagem text) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  update public.xml_tarefas t
     set status = 'pendente', iniciado_em = null, robo = null, tentativa_id = null, reserva_ate = null, detalhes = '{}'::jsonb,
         mensagem = left(coalesce(p_mensagem, ''), 500), adiada_desde = coalesce(t.adiada_desde, clock_timestamp()),
         tentar_novamente_em = clock_timestamp() + interval '10 minutes'
   where t.id = p_tarefa and t.status = 'processando' and t.tentativa_id = p_tentativa
     and (t.adiada_desde is null or t.adiada_desde > clock_timestamp() - interval '2 hours');
  return found;
end $$;

create or replace function public.xml_tipos_expandidos(p_tipos text[]) returns text[]
language sql immutable set search_path = pg_catalog, pg_temp as $$
  select coalesce(array_agg(s.v order by u.o, s.o), '{}') from unnest(p_tipos) with ordinality u(v, o)
    cross join lateral unnest(case when u.v = 'cte' then array['cte_rem', 'cte_dest'] else array[u.v] end) with ordinality s(v, o)
$$;
revoke all on function public.xml_tipos_expandidos(text[]) from public, anon, authenticated;
grant execute on function public.xml_tipos_expandidos(text[]) to service_role;

-- Complemento NFS-e do MEI: as mesmas regras; só a trava do CNPJ deixa de ser tomada à toa.
create or replace function public.xml_mei_agendar_nfse_atf() returns trigger
language plpgsql security invoker set search_path = public as $$
declare
  v_empresa record; v_ag record; v_nfse uuid; v_novo uuid;
begin
  if new.empresa_id is null or new.status <> 'pendente' then return new; end if;
  select * into v_ag from public.xml_agendamentos where id = new.agendamento_id and org_id = new.org_id and origem = 'sefaz';
  if not found then return new; end if;
  select * into v_empresa from public.xml_empresas where id = new.empresa_id and org_id = new.org_id;
  if not found or v_empresa.cnpj !~ '^[0-9]{14}$' then return new; end if;
  if not public.xml_mei_pode_consultar(new.org_id,v_empresa.cnpj,v_ag.competencia) then return new; end if;
  if not ('mei' = any(new.tipos) or exists (
    select 1 from public.xml_mei_cadastros m where m.org_id = new.org_id and m.cnpj = v_empresa.cnpj
      and m.ativo and v_ag.competencia >= m.inicio_mei and (m.fim_mei is null or v_ag.competencia <= m.fim_mei)
  )) then return new; end if;

  -- Nada a criar: sai sem a trava do CNPJ, que quem agenda segura até o fim enquanto o robô grava resultados
  if not exists (
    select 1 from generate_series(date_trunc('year', v_ag.competencia), v_ag.competencia, interval '1 month') d
    where not exists (select 1 from public.xml_mei_nfse_meses m
      where m.org_id = new.org_id and m.cnpj = v_empresa.cnpj and m.competencia = d::date)
  ) then return new; end if;
  select id into v_nfse from public.xml_nfse_empresas where org_id = new.org_id and cnpj = v_empresa.cnpj;
  if v_nfse is not null and public.xml_mei_nfse_pendente(new.org_id, v_nfse, v_ag.competencia, v_ag.executar_em) is not null then return new; end if;

  -- Serializa pedidos concorrentes do mesmo CNPJ dentro da organização.
  perform pg_advisory_xact_lock(hashtextextended(new.org_id::text || ':' || v_empresa.cnpj, 0));
  if not exists (
    select 1 from generate_series(date_trunc('year', v_ag.competencia), v_ag.competencia, interval '1 month') d
    where not exists (select 1 from public.xml_mei_nfse_meses m
      where m.org_id = new.org_id and m.cnpj = v_empresa.cnpj and m.competencia = d::date)
  ) then return new; end if;

  insert into public.xml_nfse_empresas(org_id, cnpj, nome, codigo, tipos)
    values (new.org_id, v_empresa.cnpj, v_empresa.nome, v_empresa.codigo, array['nfse_emitidas'])
    on conflict (org_id, cnpj) do nothing;
  select id into v_nfse from public.xml_nfse_empresas where org_id = new.org_id and cnpj = v_empresa.cnpj;
  if public.xml_mei_nfse_pendente(new.org_id, v_nfse, v_ag.competencia, v_ag.executar_em) is not null then return new; end if;

  insert into public.xml_agendamentos(org_id, criado_por, competencia, executar_em, total, origem, nome_arquivo)
    values (new.org_id, v_ag.criado_por, v_ag.competencia, v_ag.executar_em, 1, 'nfse', 'Complemento NFS-e do MEI (ATF)') returning id into v_novo;
  insert into public.xml_tarefas(org_id, agendamento_id, nfse_empresa_id, ie, nome, codigo, tipos)
    values (new.org_id, v_novo, v_nfse, v_empresa.cnpj, v_empresa.nome, v_empresa.codigo, array['nfse_emitidas']);
  return new;
end $$;

-- Nome próprio, e não um parâmetro a mais em xml_agendar_periodo: duas versões da mesma função deixariam a chamada
-- ambígua. O portal antigo continua na de sempre, que passa a seguir estas regras sem a confirmação.
create or replace function public.xml_agendar_pedido(p_org uuid, p_criado_por uuid, p_inicio date, p_fim date,
  p_executar timestamptz, p_origem text, p_nome text, p_empresas jsonb, p_certificado uuid,
  p_nova_captura boolean, p_atuais uuid[] default null, p_acao text default null)
returns uuid[] language plpgsql security invoker set search_path = public as $$
declare v_mes date; v_ag uuid; v_ids uuid[]:='{}'; v_item record; v_total int; v_inseridas int; v_quando timestamptz; v_fim timestamptz; v_pedido jsonb;
  v_antecipar uuid[]:='{}'; v_novos date[]:='{}'; v_cancelar uuid[] := case when p_acao = 'cancelar' then coalesce(p_atuais, '{}') else '{}' end;
begin
  -- duas sessões do mesmo escritório não passam juntas pela checagem de repetição
  perform pg_advisory_xact_lock(hashtextextended('agendar:' || coalesce(p_org::text, ''), 0));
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
  -- a repetição guarda CT-e em dois serviços; o pedido pode trazer um só: compara sempre pelos dois
  select jsonb_agg(jsonb_build_object('id', x.id, 'tipos', public.xml_tipos_expandidos(x.tipos))) into v_pedido
    from jsonb_to_recordset(p_empresas) x(id uuid, tipos text[]);
  if p_acao is not null and p_acao not in ('pausar','cancelar') then raise exception 'Ação inválida'; end if;
  -- As consultas NFS-e que a pessoa mandou cancelar saem já: senão o gatilho do MEI acharia o complemento antigo ainda na
  -- fila, não criaria o do pedido novo, e o antigo seria cancelado no fim.
  perform public.xml_pedido_cancelar(a.id, p_org) from public.xml_agendamentos a
    where a.id = any (v_cancelar) and a.org_id = p_org and a.origem = 'nfse';
  for v_mes in select d::date from generate_series(p_inicio,p_fim,interval '1 month') d loop
    -- Repetição automática dos erros ainda não iniciada: igual ao pedido novo, ela mesma é antecipada. Senão, o que o
    -- pedido novo vai coletar antes dela sai dela (no fim). Assim a mesma consulta não vai duas vezes à origem.
    v_quando := coalesce(p_executar, now()); v_ag := null;
    select g.id into v_ag from public.xml_agendamentos g
     where g.org_id = p_org and g.origem = p_origem and g.competencia = v_mes and g.reprocessamento_automatico
       and g.executar_em > now() and g.executar_em >= v_quando
       and g.id <> all (v_cancelar) and not coalesce(g.reprocessamento_de = any (v_cancelar), false)
       and v_total = (select count(*) from public.xml_tarefas t where t.agendamento_id = g.id and t.status <> 'cancelado')
       and not exists (select 1 from jsonb_to_recordset(v_pedido) x(id uuid, tipos text[])
                        where not exists (select 1 from public.xml_tarefas t where t.agendamento_id = g.id and t.status = 'pendente'
                                             and t.empresa_id = x.id and t.tipos @> x.tipos and x.tipos @> t.tipos))
     order by g.executar_em limit 1;
    if v_ag is not null then
      v_antecipar := array_append(v_antecipar, v_ag); v_ids := array_append(v_ids, v_ag);
      continue;
    end if;
    v_novos := array_append(v_novos, v_mes);
    -- Basta uma empresa com tudo o que se pede dela ainda em andamento para o pedido ser repetido (F02-N1).
    -- A repetição automática que não começou não é um pedido em andamento.
    if exists (select 1 from public.xml_agendamentos g
                 join public.xml_tarefas t on t.agendamento_id = g.id and t.status in ('pendente', 'processando', 'entregando')
                 join jsonb_to_recordset(v_pedido) x(id uuid, tipos text[]) on x.id = coalesce(t.empresa_id, t.nfse_empresa_id) and public.xml_tipos_expandidos(t.tipos) @> x.tipos
                where g.org_id = p_org and g.origem = p_origem and g.competencia = v_mes and g.criado_em > now() - interval '30 minutes' and g.id <> all (v_cancelar)
                  and not (g.reprocessamento_automatico and g.executar_em > now() and t.status = 'pendente')) then
      raise exception 'Pedido repetido: já existe um pedido igual feito há menos de 30 minutos. Cancele o anterior para pedir de novo.';
    end if;
    -- PO-78-29: o mesmo pedido, concluído por inteiro com sucesso há menos de 30 minutos, só com confirmação de quem pede
    if not coalesce(p_nova_captura, false) then
      select max(c.fim) into v_fim from (
        select g.id, coalesce(max(t.concluido_em), g.criado_em) as fim from public.xml_agendamentos g
          join public.xml_tarefas t on t.agendamento_id = g.id and t.status in ('concluido', 'sem_notas')
          join jsonb_to_recordset(v_pedido) x(id uuid, tipos text[]) on x.id = coalesce(t.empresa_id, t.nfse_empresa_id) and public.xml_tipos_expandidos(t.tipos) @> x.tipos
         where g.org_id = p_org and g.origem = p_origem and g.competencia = v_mes
           and not exists (select 1 from jsonb_each(t.detalhes) d where jsonb_typeof(d.value) = 'object' and d.value->>'situacao' = 'erro')
         group by g.id having count(distinct x.id) = v_total) c where c.fim > now() - interval '30 minutes';
      if v_fim is not null then
        raise exception 'Pedido repetido: este pedido já foi concluído há pouco. Confirme para consultar de novo.'
          using errcode = 'PT409', detail = to_char(v_fim at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS"Z"');
      end if;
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
  -- Só aqui os pedidos que já existem mudam, com a trava da fila tomada antes de qualquer linha deles: quem reserva
  -- segue a mesma ordem, e ninguém trava ninguém. No fim, porque a fila é de todos os escritórios e não pode esperar
  -- as inclusões. Recusado o pedido novo, nada muda nos outros.
  perform pg_advisory_xact_lock(hashtext('lotivisse_fila_tarefas'));
  for v_item in select u.id from unnest(p_atuais) u(id) where p_acao is not null order by u.id loop
    if p_acao = 'pausar' then perform public.xml_pedido_pausar(v_item.id, p_org); else perform public.xml_pedido_cancelar(v_item.id, p_org); end if;
  end loop;
  -- alguém cancelou, durante as inclusões, a automática que ia ser antecipada: refeito do começo, vira pedido novo
  if exists (select 1 from unnest(v_antecipar) u(id) where not exists (
       select 1 from public.xml_tarefas t where t.agendamento_id = u.id and t.status <> 'cancelado')) then
    raise exception 'Pedido alterado por outra pessoa durante o agendamento' using errcode = 'serialization_failure';
  end if;
  -- criado_em também: a janela de repetição conta do pedido de agora
  update public.xml_agendamentos set executar_em = v_quando, criado_em = now(), pausado_em = null where id = any(v_antecipar);
  update public.xml_tarefas t
     set tipos = case when t.tipos <@ x.tipos then t.tipos else array(select u.v from unnest(t.tipos) with ordinality u(v, o) where u.v <> all (x.tipos) order by u.o) end,
         status = case when t.tipos <@ x.tipos then 'cancelado' else t.status end,
         concluido_em = case when t.tipos <@ x.tipos then now() end,
         mensagem = case when t.tipos <@ x.tipos then 'Substituída por um pedido novo.' else t.mensagem end
    from public.xml_agendamentos g, jsonb_to_recordset(v_pedido) x(id uuid, tipos text[])
   where t.agendamento_id = g.id and t.status = 'pendente' and t.empresa_id = x.id and t.tipos && x.tipos
     and g.org_id = p_org and g.origem = p_origem and g.competencia = any(v_novos) and g.reprocessamento_automatico
     and g.executar_em > now() and g.executar_em >= v_quando;
  update public.xml_agendamentos g set total = c.n
    from (select t.agendamento_id, count(*) n from public.xml_tarefas t where t.org_id = p_org and t.status <> 'cancelado' group by 1) c
   where c.agendamento_id = g.id and g.total <> c.n and g.org_id = p_org and g.origem = p_origem and g.competencia = any(v_novos)
     and g.reprocessamento_automatico and g.executar_em > now();
  return v_ids;
end $$;

create or replace function public.xml_agendar_periodo(p_org uuid, p_criado_por uuid, p_inicio date, p_fim date,
  p_executar timestamptz, p_origem text, p_nome text, p_empresas jsonb, p_certificado uuid default null)
returns uuid[] language sql security invoker set search_path = public as $$
  select public.xml_agendar_pedido(p_org, p_criado_por, p_inicio, p_fim, p_executar, p_origem, p_nome, p_empresas, p_certificado, false);
$$;

create or replace function public.xml_criar_reprocessamento_sefaz(p_id uuid, p_automatico boolean)
returns uuid language plpgsql security invoker set search_path = public as $$
declare v_ag record; v_filho record; v_id uuid; v_erros jsonb;
begin
  -- a pessoa pode clicar enquanto alguém agenda a mesma empresa ou a automática sai da fila: as mesmas travas, na mesma ordem
  if not p_automatico then
    perform pg_advisory_xact_lock(hashtextextended('agendar:' || a.org_id::text, 0)) from public.xml_agendamentos a where a.id = p_id;
    perform pg_advisory_xact_lock(hashtext('lotivisse_fila_tarefas'));
  end if;
  perform pg_advisory_xact_lock(hashtextextended('reprocessar-sefaz:' || p_id::text,0));
  select * into v_ag from public.xml_agendamentos where id=p_id and origem='sefaz';
  if not found then return null; end if;
  select * into v_filho from public.xml_agendamentos where reprocessamento_de=p_id;
  if found then
    v_id := v_filho.id;
    -- a pessoa não espera as 22h: a automática que não começou passa a valer agora, com todos os erros do pedido
    if p_automatico or not v_filho.reprocessamento_automatico
       or exists (select 1 from public.xml_tarefas t where t.agendamento_id=v_id and t.status not in ('pendente','cancelado')) then return v_id; end if;
  elsif p_automatico and (v_ag.reprocessamento_de is not null or v_ag.reprocessamento_automatico or not v_ag.repete_erros) then return null;
  end if;
  if exists(select 1 from public.xml_tarefas where agendamento_id=p_id and status in ('pendente','processando')) then return v_id; end if;

  -- Sozinho, o sistema não repete o que depende de alguém corrigir: senha, certificado, login sem acesso à empresa e
  -- cadastro que não confere mais. Por pedido da pessoa, repete tudo o que falhou. O que já está em andamento noutro
  -- pedido fica de fora nos dois casos: a mesma empresa nunca fica ativa em dois (F02-N1).
  select jsonb_agg(jsonb_build_object('empresa_id',t.empresa_id,'ie',t.ie,'nome',t.nome,'codigo',t.codigo,'tipos',f.tipos) order by t.criado_em,t.id)
    into v_erros from public.xml_tarefas t
      cross join lateral (select array_agg(u.x order by u.o) as tipos
        from unnest(public.xml_tipos_com_erro(t.status,t.tipos,t.detalhes)) with ordinality u(x,o)
       where (not p_automatico or coalesce(t.detalhes->u.x->>'motivo','')<>'sem_acesso')
         and not exists (select 1 from public.xml_tarefas o join public.xml_agendamentos g on g.id=o.agendamento_id
                          where g.org_id=v_ag.org_id and g.origem='sefaz' and g.competencia=v_ag.competencia and g.executar_em<=now()
                            and g.id<>p_id and g.id is distinct from v_id and o.empresa_id=t.empresa_id
                            and o.status in ('pendente','processando','entregando') and u.x=any(public.xml_tipos_expandidos(o.tipos)))) f
     where t.agendamento_id=p_id and t.org_id=v_ag.org_id and t.empresa_id is not null and cardinality(f.tipos)>0
       and (not p_automatico or (t.status not in ('senha_invalida','certificado')
         and not (t.status in ('concluido','sem_notas') and t.detalhes='{}'::jsonb) -- sem detalhe não há indício de erro
         and exists (select 1 from public.xml_empresas e join public.xml_acessos c on c.id=e.acesso_id and c.org_id=e.org_id
                      where e.id=t.empresa_id and e.org_id=t.org_id and e.ie=t.ie)));
  if v_erros is null then return case when p_automatico then v_id end; end if;  -- a pessoa é avisada de que não há o que repetir

  if v_id is null then
    insert into public.xml_agendamentos(org_id,criado_por,competencia,executar_em,total,origem,nome_arquivo,reprocessamento_de,reprocessamento_automatico)
      values(v_ag.org_id,v_ag.criado_por,v_ag.competencia,case when p_automatico then public.xml_proxima_22h(now()) else now() end,jsonb_array_length(v_erros),'sefaz',
        case when p_automatico then 'Reprocessamento automático de erros' else 'Reprocessamento de erros' end,p_id,p_automatico) returning id into v_id;
  else
    update public.xml_agendamentos set executar_em=least(executar_em,now()), criado_em=now(), pausado_em=null, total=jsonb_array_length(v_erros) where id=v_id;
    delete from public.xml_tarefas where agendamento_id=v_id;  -- nenhuma começou
  end if;
  insert into public.xml_tarefas(org_id,agendamento_id,empresa_id,ie,nome,codigo,tipos)
    select v_ag.org_id,v_id,r.empresa_id,r.ie,r.nome,r.codigo,r.tipos
      from jsonb_to_recordset(v_erros) r(empresa_id uuid,ie text,nome text,codigo text,tipos text[]);
  return v_id;
end $$;

create or replace function public.xml_reprocessar_sefaz_automatico() returns trigger
language plpgsql security invoker set search_path = public as $$
begin
  -- só quando a coleta termina: corrigir uma tarefa antiga não cria repetição, e cancelar também não
  if old.status in ('pendente','processando') and new.status not in ('pendente','processando','cancelado') then
    perform public.xml_criar_reprocessamento_sefaz(new.agendamento_id,true);
  end if;
  return new;
end $$;

revoke all on function public.xml_agendar_pedido(uuid,uuid,date,date,timestamptz,text,text,jsonb,uuid,boolean,uuid[],text) from public, anon, authenticated;
grant execute on function public.xml_agendar_pedido(uuid,uuid,date,date,timestamptz,text,text,jsonb,uuid,boolean,uuid[],text) to service_role;
-- Pedidos do escritório na fila ou em coleta agora: sem os pausados e sem os marcados para depois.
-- Roda com a permissão de quem chama (a RLS das tabelas decide o que a pessoa vê).
create or replace function public.xml_pedidos_atuais(p_org uuid) returns jsonb
language sql stable set search_path = pg_catalog, pg_temp as $$
  select coalesce(jsonb_agg(jsonb_build_object('id', p.id, 'competencia', p.competencia, 'origem', p.origem, 'faltam', p.faltam)
                            order by p.executar_em, p.criado_em, p.id), '[]'::jsonb)
    from (select a.id, a.competencia, a.origem, a.executar_em, a.criado_em, count(*) faltam
            from public.xml_agendamentos a join public.xml_tarefas t on t.agendamento_id = a.id
           where a.org_id = p_org and a.pausado_em is null and a.executar_em <= now() and t.status in ('pendente', 'processando')
           group by a.id) p
$$;
revoke all on function public.xml_pedidos_atuais(uuid) from public, anon;
grant execute on function public.xml_pedidos_atuais(uuid) to authenticated, service_role;

revoke all on function public.xml_pedido_pausar(uuid, uuid) from public, anon, authenticated;
grant execute on function public.xml_pedido_pausar(uuid, uuid) to service_role;
revoke all on function public.xml_pedido_cancelar(uuid, uuid) from public, anon, authenticated;
grant execute on function public.xml_pedido_cancelar(uuid, uuid) to service_role;
revoke all on function public.xml_pausar_agendamento(uuid, boolean) from public, anon;
grant execute on function public.xml_pausar_agendamento(uuid, boolean) to authenticated;
revoke all on function public.xml_tarefa_confirmar_parada(uuid, uuid) from public, anon, authenticated;
grant execute on function public.xml_tarefa_confirmar_parada(uuid, uuid) to service_role;
revoke all on function public.xml_tarefa_adiar(uuid, uuid, text) from public, anon, authenticated;
grant execute on function public.xml_tarefa_adiar(uuid, uuid, text) to service_role;

notify pgrst, 'reload schema';
commit;
