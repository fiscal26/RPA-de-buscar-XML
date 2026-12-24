-- PO-78-26 e PO-78-31 (Spec 02, D2): a entrega no Drive deixa de ocupar a vaga da coleta.
-- Terminada a coleta, a tarefa passa a 'entregando', que nenhuma função de coleta reconhece: não vence, não volta à
-- origem e não segura a próxima competência. Cada arquivo tem uma linha em xml_entregas até o Drive confirmar o conteúdo.
-- Aplicar depois da 20261222100000 e antes do robô e do portal novos. O robô antigo continua no fluxo anterior.
begin;

alter table public.xml_tarefas drop constraint if exists xml_tarefas_status_check;
alter table public.xml_tarefas add constraint xml_tarefas_status_check check (status in (
  'pendente', 'processando', 'entregando', 'concluido', 'sem_notas', 'senha_invalida', 'certificado', 'erro', 'fora_do_ar', 'cancelado'));
-- Resultado da coleta (situação, mensagem e detalhes) que passa a valer quando a última entrega é resolvida
alter table public.xml_tarefas add column if not exists entrega_desfecho jsonb;
-- PO-78-38: cancelada pela suspensão do escritório (20261224190000), e não por uma pessoa: o que já foi coletado é entregue
alter table public.xml_tarefas add column if not exists suspensa_em timestamptz;

create table if not exists public.xml_entregas (
  id            uuid primary key default gen_random_uuid(),
  org_id        uuid not null references public.organizacoes(id) on delete cascade,
  ie            text not null,                     -- identidade da pasta: vale mesmo se a empresa for apagada e recriada
  competencia   date not null,
  servico       text not null,
  caminho       text not null,                     -- relativo à raiz dos arquivos, igual no Drive
  md5           text not null check (md5 ~ '^[0-9a-f]{32}$'),  -- o que o Drive informa para conferir os bytes
  tamanho       bigint check (tamanho >= 0),
  estado        text not null default 'pendente' check (estado in ('pendente', 'confirmada', 'conflito', 'cancelada')),
  motivo        text not null default '',
  md5_observado text,                              -- conteúdo diferente encontrado no Drive
  criado_em     timestamptz not null default now(),
  confirmada_em timestamptz,                       -- início da retenção de 60 dias (PO-78-24)
  unique (org_id, caminho, md5),
  check ((estado = 'confirmada') = (confirmada_em is not null))
);
create unique index if not exists xml_entregas_uma_pendente_idx on public.xml_entregas (org_id, caminho) where estado = 'pendente';
create index if not exists xml_entregas_pasta_idx on public.xml_entregas (org_id, ie, competencia) where estado = 'pendente';

-- As tarefas que exigem o arquivo: o mesmo arquivo pedido duas vezes é enviado uma vez
create table if not exists public.xml_entrega_tarefas (
  entrega_id uuid not null references public.xml_entregas(id) on delete cascade,
  tarefa_id  uuid not null references public.xml_tarefas(id) on delete cascade,
  primary key (tarefa_id, entrega_id)
);
create index if not exists xml_entrega_tarefas_entrega_idx on public.xml_entrega_tarefas (entrega_id);

alter table public.xml_entregas enable row level security;
alter table public.xml_entrega_tarefas enable row level security;
drop policy if exists xml_entregas_ler on public.xml_entregas;
create policy xml_entregas_ler on public.xml_entregas for select to authenticated
  using (org_id = (select public.minha_org()) or (select public.sou_admin()));
drop policy if exists xml_entrega_tarefas_ler on public.xml_entrega_tarefas;
create policy xml_entrega_tarefas_ler on public.xml_entrega_tarefas for select to authenticated
  using (exists (select 1 from public.xml_entregas e where e.id = entrega_id));
-- Só as funções abaixo escrevem
revoke all on public.xml_entregas, public.xml_entrega_tarefas from public, anon, authenticated, service_role;
grant select on public.xml_entregas, public.xml_entrega_tarefas to authenticated, service_role;

-- Agendamento ou tarefa apagados: a entrega que nenhuma tarefa em entrega exige não fica pendente para sempre, senão segura
-- a fila da competência (a tarefa cancelada ou terminada que também a trouxe não vai enviar mais nada)
create or replace function public.xml_entregas_sem_tarefa() returns trigger
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  update public.xml_entregas e set estado = 'cancelada', motivo = 'sem_tarefa'
   where e.id in (select r.entrega_id from removidas r) and e.estado in ('pendente', 'conflito')
     and not exists (select 1 from public.xml_entrega_tarefas v join public.xml_tarefas t on t.id = v.tarefa_id
                      where v.entrega_id = e.id and t.status = 'entregando');
  return null;
end $$;
drop trigger if exists xml_entregas_sem_tarefa on public.xml_entrega_tarefas;
create trigger xml_entregas_sem_tarefa after delete on public.xml_entrega_tarefas
  referencing old table as removidas for each statement execute function public.xml_entregas_sem_tarefa();

-- Interna: escritório ativo e tarefa da tentativa informada, já travados. As funções de entrega de um mesmo escritório
-- entram uma de cada vez (trava própria, que a fila de coleta nunca toma), e por isso não há espera cruzada entre elas.
create or replace function public.xml_entrega_travar(p_tarefa uuid, p_tentativa uuid) returns public.xml_tarefas
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_org uuid; v_tarefa public.xml_tarefas;
begin
  select t.org_id into v_org from public.xml_tarefas t where t.id = p_tarefa;
  if v_org is null or p_tentativa is null then return null; end if;
  perform pg_advisory_xact_lock(hashtextextended('entrega:' || v_org::text, 0));
  perform 1 from public.organizacoes o where o.id = v_org and o.ativo for share;
  if not found then return null; end if;
  select t.* into v_tarefa from public.xml_tarefas t where t.id = p_tarefa and t.tentativa_id = p_tentativa for update;
  return v_tarefa;
end $$;

-- Interna: sem arquivo pendente nem em conflito, a tarefa recebe o resultado guardado da coleta.
create or replace function public.xml_entrega_fechar(p_tarefa uuid) returns void
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
  v_superados text[];
  c_superado constant text := 'Um arquivo desta execução foi substituído por uma coleta mais nova da mesma competência.';
begin
  if exists (select 1 from public.xml_entrega_tarefas v join public.xml_entregas e on e.id = v.entrega_id
              where v.tarefa_id = p_tarefa and e.estado in ('pendente', 'conflito')) then return; end if;
  select array_agg(distinct e.servico) into v_superados
    from public.xml_entrega_tarefas v join public.xml_entregas e on e.id = v.entrega_id
   where v.tarefa_id = p_tarefa and e.estado = 'cancelada';
  update public.xml_tarefas t
     set status = case when v_superados is null then t.entrega_desfecho->>'status' else 'erro' end,
         mensagem = case when v_superados is null then t.entrega_desfecho->>'mensagem' else c_superado end,
         detalhes = (t.entrega_desfecho->'detalhes') || coalesce((
           select jsonb_object_agg(s, coalesce(t.entrega_desfecho->'detalhes'->s, '{}'::jsonb)
                    || jsonb_build_object('situacao', 'superado', 'mensagem', c_superado)) from unnest(v_superados) s), '{}'::jsonb),
         concluido_em = clock_timestamp()
   where t.id = p_tarefa and t.status = 'entregando';
end $$;

-- Fim da coleta: guarda o resultado, cria as entregas e libera a vaga, tudo na mesma transação. Repetir não duplica.
-- Aceita a tentativa com o prazo vencido se ela ainda for a da tarefa: recusar faria consultar a origem de novo.
create or replace function public.xml_entrega_registrar(p_tarefa uuid, p_tentativa uuid, p_campos jsonb, p_arquivos jsonb)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_tarefa public.xml_tarefas; v_competencia date; v_detalhes jsonb;
begin
  if jsonb_typeof(p_campos) is distinct from 'object' or jsonb_typeof(p_arquivos) is distinct from 'array'
     or (p_campos - array['status','mensagem','detalhes','pasta','qtd_xml']) <> '{}'::jsonb
     or coalesce(p_campos->>'status', 'concluido') not in ('concluido', 'sem_notas', 'erro', 'fora_do_ar', 'certificado', 'senha_invalida') then
    raise exception 'Campos inválidos no registro da entrega.' using errcode = '22023';
  end if;
  if exists (select 1 from jsonb_to_recordset(p_arquivos) a(servico text, caminho text, md5 text)
              where coalesce(a.servico, '') = '' or coalesce(a.caminho, '') = '' or a.md5 is null)
     or (select count(*) <> count(distinct a.caminho) from jsonb_to_recordset(p_arquivos) a(caminho text)) then
    raise exception 'Lista de arquivos inválida no registro da entrega.' using errcode = '22023';
  end if;

  v_tarefa := public.xml_entrega_travar(p_tarefa, p_tentativa);
  -- já registrada e só a resposta se perdeu: vale mesmo com o escritório suspenso nesse meio tempo (nada é enviado aqui)
  if exists (select 1 from public.xml_tarefas t where t.id = p_tarefa and t.tentativa_id = p_tentativa
                and t.entrega_desfecho is not null and t.status not in ('processando', 'cancelado')) then return true; end if;
  if v_tarefa.id is null then return false; end if;
  if v_tarefa.status <> 'processando' then return false; end if;
  select a.data_inicio into v_competencia from public.xml_agendamentos a where a.id = v_tarefa.agendamento_id;

  -- conteúdo novo no mesmo caminho: o anterior que ainda não chegou ao Drive não vai mais
  update public.xml_entregas e set estado = 'cancelada', motivo = 'substituida'
    from jsonb_to_recordset(p_arquivos) a(caminho text, md5 text)
   where e.org_id = v_tarefa.org_id and e.caminho = a.caminho and e.md5 <> a.md5 and e.estado in ('pendente', 'conflito');

  insert into public.xml_entregas as e (org_id, ie, competencia, servico, caminho, md5, tamanho)
  select v_tarefa.org_id, v_tarefa.ie, v_competencia, a.servico, a.caminho, a.md5, a.tamanho
    from jsonb_to_recordset(p_arquivos) a(servico text, caminho text, md5 text, tamanho bigint) order by a.caminho
  on conflict (org_id, caminho, md5) do update
     -- a confirmação do Drive vale por 1 hora: depois disso o arquivo pode ter sido apagado lá, e é conferido de novo
     set estado = case when e.confirmada_em > clock_timestamp() - interval '1 hour' then 'confirmada' else 'pendente' end,
         confirmada_em = case when e.confirmada_em > clock_timestamp() - interval '1 hour' then e.confirmada_em end,
         ie = excluded.ie, competencia = excluded.competencia, servico = excluded.servico,
         tamanho = excluded.tamanho, motivo = '', md5_observado = null;

  insert into public.xml_entrega_tarefas (entrega_id, tarefa_id)
  select e.id, p_tarefa from public.xml_entregas e join jsonb_to_recordset(p_arquivos) a(caminho text, md5 text)
      on e.org_id = v_tarefa.org_id and e.caminho = a.caminho and e.md5 = a.md5
  on conflict do nothing;

  v_detalhes := coalesce(p_campos->'detalhes', '{}'::jsonb);
  update public.xml_tarefas t
     set status = 'entregando', reserva_ate = null, concluido_em = null,
         entrega_desfecho = jsonb_build_object('status', coalesce(p_campos->>'status', 'concluido'),
           'mensagem', coalesce(p_campos->>'mensagem', ''), 'detalhes', v_detalhes),
         mensagem = coalesce(p_campos->>'mensagem', ''), pasta = coalesce(p_campos->>'pasta', t.pasta),
         qtd_xml = coalesce((p_campos->>'qtd_xml')::integer, t.qtd_xml),
         detalhes = v_detalhes || coalesce((
           select jsonb_object_agg(s.servico, coalesce(v_detalhes->s.servico, '{}'::jsonb)
                    || '{"situacao": "aguardando_drive", "mensagem": ""}'::jsonb)
             from (select distinct a.servico from jsonb_to_recordset(p_arquivos) a(servico text)) s), '{}'::jsonb)
   where t.id = p_tarefa;
  perform public.xml_entrega_fechar(p_tarefa); -- nada a enviar, ou tudo confirmado há pouco
  return true;
end $$;

-- Pergunta feita antes de cada arquivo: escritório ativo e tarefa ainda em entrega. Sem "true", nada é publicado.
create or replace function public.xml_entrega_autorizar(p_tarefa uuid, p_tentativa uuid)
returns boolean language plpgsql stable security definer set search_path = pg_catalog, pg_temp as $$
begin
  return exists (select 1 from public.xml_tarefas t join public.organizacoes o on o.id = t.org_id and o.ativo
                  where t.id = p_tarefa and t.tentativa_id = p_tentativa and t.status = 'entregando');
end $$;

-- O que o Drive informou para o arquivo. Conteúdo igual confirma; diferente vira conflito, sem sobrescrever. Resolvido
-- o último arquivo, fecha todas as tarefas que o exigiam. Devolve true só com o conteúdo confirmado.
create or replace function public.xml_entrega_confirmar(p_tarefa uuid, p_tentativa uuid, p_caminho text, p_md5 text)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_tarefa public.xml_tarefas; v_entrega public.xml_entregas; v_outra record;
begin
  v_tarefa := public.xml_entrega_travar(p_tarefa, p_tentativa);
  if v_tarefa.id is null then return false; end if;
  select e.* into v_entrega from public.xml_entrega_tarefas v join public.xml_entregas e on e.id = v.entrega_id
   where v.tarefa_id = p_tarefa and e.caminho = p_caminho for update of e;
  if v_entrega.id is null then return false; end if;
  if v_tarefa.status = 'entregando' and v_entrega.estado = 'cancelada' then
    perform public.xml_entrega_fechar(p_tarefa); -- substituído por coleta mais nova
    return false;
  end if;
  if v_tarefa.status <> 'entregando' then
    return v_entrega.estado = 'confirmada' and v_entrega.md5 = p_md5; -- resposta anterior perdida
  end if;
  if v_entrega.md5 is distinct from p_md5 then
    update public.xml_entregas e set estado = 'conflito', confirmada_em = null, motivo = 'conteudo_diferente_no_drive',
           md5_observado = p_md5 where e.id = v_entrega.id;
    return false;
  end if;
  update public.xml_entregas e set estado = 'confirmada', confirmada_em = coalesce(e.confirmada_em, clock_timestamp()),
         motivo = '', md5_observado = null where e.id = v_entrega.id;
  for v_outra in select t.id from public.xml_entrega_tarefas v join public.xml_tarefas t on t.id = v.tarefa_id
                  where v.entrega_id = v_entrega.id and t.status = 'entregando' order by t.id for update of t loop
    -- o serviço que terminou já aparece com o resultado da coleta, sem esperar os outros
    update public.xml_tarefas t set detalhes = jsonb_set(t.detalhes, array[v_entrega.servico],
             coalesce(t.entrega_desfecho->'detalhes'->v_entrega.servico, '{}'::jsonb))
     where t.id = v_outra.id and not exists (
       select 1 from public.xml_entrega_tarefas v join public.xml_entregas e on e.id = v.entrega_id
        where v.tarefa_id = t.id and e.servico = v_entrega.servico and e.estado in ('pendente', 'conflito', 'cancelada'));
    perform public.xml_entrega_fechar(v_outra.id);
  end loop;
  return true;
end $$;

-- Aviso que a equipe vê enquanto a entrega não termina. Com o caminho, o arquivo local não serve mais (ausente ou
-- alterado): fica em conflito e nunca é dado como entregue.
create or replace function public.xml_entrega_anotar(p_tarefa uuid, p_tentativa uuid, p_mensagem text, p_caminho text default null)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_tarefa public.xml_tarefas; v_detalhes jsonb;
begin
  v_tarefa := public.xml_entrega_travar(p_tarefa, p_tentativa);
  if v_tarefa.id is null or v_tarefa.status <> 'entregando' then return false; end if;
  update public.xml_entregas e set estado = 'conflito', motivo = 'arquivo_local_indisponivel'
    from public.xml_entrega_tarefas v
   where v.tarefa_id = p_tarefa and e.id = v.entrega_id and e.caminho = p_caminho and e.estado = 'pendente';
  select v_tarefa.detalhes || coalesce(jsonb_object_agg(s.servico,
           coalesce(v_tarefa.detalhes->s.servico, '{}'::jsonb) || jsonb_build_object('mensagem', left(p_mensagem, 500))), '{}'::jsonb)
    into v_detalhes
    from (select distinct e.servico from public.xml_entrega_tarefas v join public.xml_entregas e on e.id = v.entrega_id
           where v.tarefa_id = p_tarefa and e.estado in ('pendente', 'conflito')
             and (p_caminho is null or e.caminho = p_caminho)) s;
  update public.xml_tarefas t set mensagem = left(p_mensagem, 500), detalhes = v_detalhes
   where t.id = p_tarefa and (t.mensagem, t.detalhes) is distinct from (left(p_mensagem, 500), v_detalhes);
  perform public.xml_entrega_fechar(p_tarefa); -- substituído por coleta mais nova: nada mais a esperar
  return true;
end $$;

-- Cancelar alcança também o que está sendo entregue. O que o Drive já confirmou não é apagado.
create or replace function public.xml_cancelar_agendamento(p_id uuid) returns integer
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare n integer; v_org uuid;
begin
  select a.org_id into v_org from public.xml_agendamentos a
   where a.id = p_id and (a.org_id = (select public.minha_org()) or public.sou_admin());
  if v_org is null then return 0; end if;
  perform pg_advisory_xact_lock(hashtextextended('entrega:' || v_org::text, 0));
  update public.xml_tarefas t set status = 'cancelado', concluido_em = now(), mensagem = 'Cancelado pelo usuário.'
   where t.agendamento_id = p_id and t.org_id = v_org and t.status in ('pendente', 'entregando');
  get diagnostics n = row_count;
  update public.xml_entregas e set estado = 'cancelada', motivo = 'pedido_cancelado'
   where e.estado in ('pendente', 'conflito')
     and exists (select 1 from public.xml_entrega_tarefas v join public.xml_tarefas t on t.id = v.tarefa_id
                  where v.entrega_id = e.id and t.agendamento_id = p_id)
     and not exists (select 1 from public.xml_entrega_tarefas v join public.xml_tarefas t on t.id = v.tarefa_id
                      where v.entrega_id = e.id and t.status = 'entregando');
  return n;
end $$;

-- Coleta nova da mesma empresa, serviço e competência espera os arquivos anteriores chegarem ao Drive.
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
     where t.status = 'pendente' and a.origem = 'sefaz' and a.executar_em <= now()
     and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
       and t.nfse_empresa_id is null and a.data_inicio = g.data_inicio and a.data_fim = g.data_fim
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
           tentar_novamente_em = null
      from lote l where t.id = l.id returning t.id, t.tentativa_id
  )
  select l.id, l.ie, l.cnpj, l.nome, l.codigo, l.tipos, l.data_inicio, l.data_fim,
         l.login, l.senha_cifrada, l.org_id, l.org_nome, r.tentativa_id
    from lote l join retiradas r on r.id = l.id
   order by l.executar_em, l.criado_em, l.id;
end $$;

-- Pedido em entrega também conta como repetido nos 30 minutos.
create or replace function public.xml_agendar_periodo(p_org uuid, p_criado_por uuid, p_inicio date, p_fim date,
  p_executar timestamptz, p_origem text, p_nome text, p_empresas jsonb, p_certificado uuid default null)
returns uuid[] language plpgsql security invoker set search_path = public as $$
declare v_mes date; v_ag uuid; v_ids uuid[]:='{}'; v_item record; v_total int; v_inseridas int;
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
  for v_mes in select d::date from generate_series(p_inicio,p_fim,interval '1 month') d loop
    if exists (select 1 from public.xml_agendamentos g
                where g.org_id = p_org and g.origem = p_origem and g.competencia = v_mes and g.criado_em > now() - interval '30 minutes'
                  and exists (select 1 from public.xml_tarefas t where t.agendamento_id = g.id and t.status in ('pendente', 'processando', 'entregando'))
                  and not exists (select 1 from jsonb_to_recordset(p_empresas) x(id uuid, tipos text[])
                                   where not exists (select 1 from public.xml_tarefas t
                                                      where t.agendamento_id = g.id and t.status in ('pendente', 'processando', 'entregando')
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

-- 'entregue': a entrega terminou e só a resposta se perdeu; o robô pode apagar o pedido local.
-- 'suspensa': a suspensão cancelou a coleta e o escritório já foi liberado. O robô não coleta mais, mas ainda pode registrar o
-- que esta tentativa, ou a que venceu antes da suspensão, já tinha terminado.
create or replace function public.xml_tarefa_motivo_recusa(p_tarefa uuid, p_tentativa uuid)
returns text language plpgsql stable security definer set search_path = pg_catalog, pg_temp as $$
begin
  return (select case
           when t.id is null then 'inexistente'
           when t.status = 'cancelado' and t.suspensa_em is not null then case
             when t.tentativa_id is not null and t.tentativa_id is distinct from p_tentativa then 'tentativa'
             when t.entrega_desfecho is not null then 'entregue'
             when exists (select 1 from public.organizacoes o where o.id = t.org_id and o.ativo) then 'suspensa'
             else 'escritorio_inativo' end
           when t.status = 'cancelado' then 'cancelada'
           -- C10-P2-03: o escritório suspenso vem antes da tentativa. A reserva de um suspenso fica vencida até a
           -- reativação (C-2), e a entrega precisa saber que deve segurar o pedido, não descartá-lo.
           when not exists (select 1 from public.organizacoes o where o.id = t.org_id and o.ativo) then 'escritorio_inativo'
           when t.status = 'entregando' and t.tentativa_id = p_tentativa then null
           when t.entrega_desfecho is not null and t.tentativa_id = p_tentativa then 'entregue'
           when t.status <> 'processando' or p_tentativa is null or t.tentativa_id is distinct from p_tentativa
                or t.reserva_ate is null or t.reserva_ate <= clock_timestamp() then 'tentativa'
         end
    from (select 1) um left join public.xml_tarefas t on t.id = p_tarefa);
end $$;

-- O faturamento e a indicação de MEI valem quando a coleta termina, sem esperar o Drive, e uma vez só.
create or replace function public.xml_mei_nfse_da_tarefa() returns trigger
language plpgsql security definer set search_path = public as $$
declare
  v_cnpj text; v_comp date; v_mes jsonb; v_data date; v_inicio timestamptz;
begin
  if new.nfse_empresa_id is null or new.status not in ('entregando', 'concluido', 'sem_notas')
     or old.status = 'entregando' -- já gravado no registro da entrega: a hora é a da consulta, não a do Drive
    
     or not (new.detalhes ? 'mei_nfse') then return new; end if;
  select e.cnpj, a.competencia into v_cnpj, v_comp
    from public.xml_nfse_empresas e join public.xml_agendamentos a on a.id = new.agendamento_id
    where e.id = new.nfse_empresa_id and e.org_id = new.org_id and a.org_id = new.org_id and a.origem = 'nfse';
  if v_cnpj is null then raise exception 'Vínculo NFS-e inválido'; end if;
  -- Dados são guardados mesmo antes da marcação manual; só entram na carteira quando o CNPJ é acompanhado.
  v_inicio := coalesce(new.iniciado_em, new.criado_em);
  for v_mes in select value from jsonb_array_elements(new.detalhes->'mei_nfse'->'meses') loop
    v_data := (v_mes->>'competencia')::date;
    if extract(day from v_data) <> 1 or extract(year from v_data) <> extract(year from v_comp) or v_data > v_comp then
      raise exception 'Competência NFS-e fora do agendamento';
    end if;
    insert into public.xml_mei_nfse_meses as m (org_id, cnpj, competencia, valor, quantidade, tarefa_id, iniciado_em, consultado_em)
    values (new.org_id, v_cnpj, v_data, (v_mes->>'valor')::numeric, (v_mes->>'quantidade')::integer,
            new.id, v_inicio, coalesce(new.concluido_em, now()))
    on conflict (org_id, cnpj, competencia) do update set
      valor = excluded.valor, quantidade = excluded.quantidade, tarefa_id = excluded.tarefa_id,
      iniciado_em = excluded.iniciado_em, consultado_em = excluded.consultado_em
    where excluded.iniciado_em >= m.iniciado_em; -- retorno atrasado não sobrescreve uma consulta mais nova
  end loop;
  return new;
end $$;

create or replace function public.xml_mei_indicacao_xml() returns trigger
language plpgsql security invoker set search_path=public as $$
begin
  if new.status in ('entregando','concluido','sem_notas') and new.detalhes @> '{"mei_nfse":{"detectado_no_xml":true}}'::jsonb
    and not coalesce(old.detalhes @> '{"mei_nfse":{"detectado_no_xml":true}}'::jsonb,false)
    and new.ie ~ '^[0-9]{14}$' then perform public.xml_mei_enfileirar(new.org_id,new.ie,'indicacao'); end if;
  return new;
end $$;

revoke all on function public.xml_entregas_sem_tarefa() from public, anon, authenticated, service_role;
revoke all on function public.xml_entrega_travar(uuid, uuid) from public, anon, authenticated, service_role;
revoke all on function public.xml_entrega_fechar(uuid) from public, anon, authenticated, service_role;
revoke all on function public.xml_entrega_registrar(uuid, uuid, jsonb, jsonb) from public, anon, authenticated;
revoke all on function public.xml_entrega_autorizar(uuid, uuid) from public, anon, authenticated;
revoke all on function public.xml_entrega_confirmar(uuid, uuid, text, text) from public, anon, authenticated;
revoke all on function public.xml_entrega_anotar(uuid, uuid, text, text) from public, anon, authenticated;
grant execute on function public.xml_entrega_registrar(uuid, uuid, jsonb, jsonb) to service_role;
grant execute on function public.xml_entrega_autorizar(uuid, uuid) to service_role;
grant execute on function public.xml_entrega_confirmar(uuid, uuid, text, text) to service_role;
grant execute on function public.xml_entrega_anotar(uuid, uuid, text, text) to service_role;

notify pgrst, 'reload schema';
commit;
