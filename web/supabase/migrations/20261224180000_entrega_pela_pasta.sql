-- Spec 03, passo 4: o banco diz por onde sai a entrega de cada pedido do ATF e encerra o pedido inteiro de uma vez.
-- Na rota "nova" quem entrega é o publicador da pasta (20261224170000), que agora também leva certidões, faturas, PDF de
-- CT-e, Dossiê MEI e o Aviso do Sistema. Por isso ela já pode ser ligada, em um escritório de cada vez.
-- Aplicar depois da 20261224170000 e antes do robô. Sem escritório com rota, nada muda.
begin;

-- so_na_vps: o arquivo não foi para a pasta do escritório, ou só uma parte dele foi (não abriu, nota em conferência). A
-- entrega terminou, mas a cópia da VPS é a única: a limpeza de 60 dias não pode apagá-la (PO-78-24 e PO-78-25).
alter table public.xml_entregas drop constraint if exists xml_entregas_estado_check;
alter table public.xml_entregas add constraint xml_entregas_estado_check
  check (estado in ('pendente', 'confirmada', 'conflito', 'cancelada', 'so_na_vps'));

create or replace function public.xml_drive_rota_mudar() returns trigger
language plpgsql set search_path = pg_catalog, pg_temp as $$
declare
  v_de text := case when tg_op = 'UPDATE' then coalesce(old.drive_rotas->>'sefaz_pb', '') else '' end;
  v_para text := coalesce(new.drive_rotas->>'sefaz_pb', '');
begin
  -- depois de "nova" não há volta para a cópia periódica: ela recolocaria na pasta o que saiu dela
  if v_de = v_para or (v_de, v_para) in (('', 'preparando'), ('preparando', ''), ('preparando', 'nova'), ('nova', 'pausada'), ('pausada', 'nova')) then
    return new;
  end if;
  raise exception 'Rota do Drive: de "%" para "%" não é permitido.', v_de, v_para;
end $$;

-- A rota da pasta deste pedido: vazia (como antes), preparando, nova ou pausada. Nulo: a tentativa não é mais a da tarefa.
create or replace function public.xml_entrega_rota(p_tarefa uuid, p_tentativa uuid) returns text
language plpgsql stable security definer set search_path = pg_catalog, pg_temp as $$
begin
  return (select case when t.nfse_empresa_id is null then coalesce(o.drive_rotas->>'sefaz_pb', '') else '' end
            from public.xml_tarefas t join public.organizacoes o on o.id = t.org_id
           where t.id = p_tarefa and t.tentativa_id = p_tentativa);
end $$;

-- Pergunta da entrega por tarefa antes de cada arquivo. Com rota, quem escreve na pasta é outro: nem um robô antigo publica.
create or replace function public.xml_entrega_autorizar(p_tarefa uuid, p_tentativa uuid)
returns boolean language plpgsql stable security definer set search_path = pg_catalog, pg_temp as $$
begin
  return exists (select 1 from public.xml_tarefas t join public.organizacoes o on o.id = t.org_id and o.ativo
                  where t.id = p_tarefa and t.tentativa_id = p_tentativa and t.status = 'entregando')
     and public.xml_entrega_rota(p_tarefa, p_tentativa) = '';
end $$;

-- Fim da coleta: guarda o resultado, cria as entregas e libera a vaga, tudo na mesma transação. Repetir não duplica.
-- Aceita a tentativa com o prazo vencido se ela ainda for a da tarefa: recusar faria consultar a origem de novo.
create or replace function public.xml_entrega_registrar(p_tarefa uuid, p_tentativa uuid, p_campos jsonb, p_arquivos jsonb)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_tarefa public.xml_tarefas; v_competencia date; v_detalhes jsonb; v_com_rota boolean; v_confirmadas timestamptz;
begin
  if jsonb_typeof(p_campos) is distinct from 'object' or jsonb_typeof(p_arquivos) is distinct from 'array'
     or (p_campos - array['status','mensagem','detalhes','pasta','qtd_xml']) <> '{}'::jsonb
     or coalesce(p_campos->>'status', 'concluido') not in ('concluido', 'sem_notas', 'erro', 'fora_do_ar', 'certificado', 'senha_invalida', 'cancelado') then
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
                and t.entrega_desfecho is not null and t.status <> 'processando'
                and (t.status <> 'cancelado' or t.suspensa_em is not null)) then return true; end if;
  if v_tarefa.id is null then  -- terminou de coletar com a reserva vencida, e a suspensão veio antes de outra tentativa
    update public.xml_tarefas t set tentativa_id = p_tentativa
     where t.id = p_tarefa and t.status = 'cancelado' and t.suspensa_em is not null and t.tentativa_id is null
       and exists (select 1 from public.organizacoes o where o.id = t.org_id and o.ativo)
    returning t.* into v_tarefa;
    if v_tarefa.id is null then return false; end if;
  end if;
  if v_tarefa.status <> 'processando' and (v_tarefa.status <> 'cancelado' or v_tarefa.suspensa_em is null) then return false; end if;
  -- 'cancelado': a suspensão interrompeu a coleta, e só os serviços que tinham terminado são entregues (PO-78-38)
  if p_campos->>'status' = 'cancelado' then
    if v_tarefa.status <> 'cancelado' then
      raise exception 'Campos inválidos no registro da entrega.' using errcode = '22023';
    end if;
    p_campos := p_campos || jsonb_build_object('mensagem', v_tarefa.mensagem);
  end if;
  select a.data_inicio into v_competencia from public.xml_agendamentos a where a.id = v_tarefa.agendamento_id;
  v_com_rota := public.xml_entrega_rota(p_tarefa, p_tentativa) <> '';
  -- A confirmação do Drive vale por 1 hora: depois disso o arquivo pode ter sido apagado lá, e é conferido de novo. Com
  -- rota ela não vale nunca: repetir o pedido devolve o que o escritório apagou, mesmo minutos depois.
  v_confirmadas := case when v_com_rota then 'infinity' else clock_timestamp() - interval '1 hour' end;

  -- registro que esperou uma suspensão: o arquivo que um pedido mais novo já refez no mesmo lugar é o dele
  if v_tarefa.suspensa_em is not null then
    select coalesce(jsonb_agg(a.valor), '[]'::jsonb) into p_arquivos from jsonb_array_elements(p_arquivos) a(valor)
     where not exists (select 1 from public.xml_entregas e join public.xml_entrega_tarefas v on v.entrega_id = e.id
                         join public.xml_tarefas n on n.id = v.tarefa_id and n.criado_em > v_tarefa.suspensa_em
                        where e.org_id = v_tarefa.org_id and e.caminho = a.valor->>'caminho' and e.md5 <> a.valor->>'md5' and e.estado <> 'cancelada');
  end if;

  -- conteúdo novo no mesmo caminho: o anterior que ainda não chegou ao Drive não vai mais
  update public.xml_entregas e set estado = 'cancelada', motivo = 'substituida'
    from jsonb_to_recordset(p_arquivos) a(caminho text, md5 text)
   where e.org_id = v_tarefa.org_id and e.caminho = a.caminho and e.md5 <> a.md5 and e.estado in ('pendente', 'conflito');

  insert into public.xml_entregas as e (org_id, ie, competencia, servico, caminho, md5, tamanho)
  select v_tarefa.org_id, v_tarefa.ie, v_competencia, a.servico, a.caminho, a.md5, a.tamanho
    from jsonb_to_recordset(p_arquivos) a(servico text, caminho text, md5 text, tamanho bigint) order by a.caminho
  on conflict (org_id, caminho, md5) do update
     set estado = case when e.confirmada_em > v_confirmadas then 'confirmada' else 'pendente' end,
         confirmada_em = case when e.confirmada_em > v_confirmadas then e.confirmada_em end,
         ja_entregue = e.ja_entregue or e.confirmada_em is not null,
         ie = excluded.ie, competencia = excluded.competencia, servico = excluded.servico,
         tamanho = excluded.tamanho, motivo = '', md5_observado = null;

  insert into public.xml_entrega_tarefas (entrega_id, tarefa_id)
  select e.id, p_tarefa from public.xml_entregas e join jsonb_to_recordset(p_arquivos) a(caminho text, md5 text)
      on e.org_id = v_tarefa.org_id and e.caminho = a.caminho and e.md5 = a.md5
  on conflict do nothing;

  if v_com_rota then  -- na pasta, documento refeito é atualizado no lugar: o pedido anterior passa a esperar o conteúdo novo
    with trocadas as (
      delete from public.xml_entrega_tarefas v using public.xml_entregas e, jsonb_to_recordset(p_arquivos) a(caminho text, md5 text), public.xml_tarefas t
       where e.id = v.entrega_id and e.org_id = v_tarefa.org_id and e.caminho = a.caminho and e.md5 <> a.md5
         and e.estado = 'cancelada' and e.motivo = 'substituida' and t.id = v.tarefa_id and t.status = 'entregando' and t.id <> p_tarefa
      returning v.tarefa_id, a.caminho, a.md5)
    insert into public.xml_entrega_tarefas (entrega_id, tarefa_id)
    select distinct n.id, x.tarefa_id from trocadas x join public.xml_entregas n
        on n.org_id = v_tarefa.org_id and n.caminho = x.caminho and n.md5 = x.md5
    on conflict do nothing;
  end if;

  v_detalhes := coalesce(p_campos->'detalhes', '{}'::jsonb);
  update public.xml_tarefas t
     set status = 'entregando', reserva_ate = null, concluido_em = null, parada_tentativa = null, parada_ate = null,
         entrega_desfecho = jsonb_build_object('status', coalesce(p_campos->>'status', 'concluido'),
           'mensagem', coalesce(p_campos->>'mensagem', ''), 'detalhes', v_detalhes),
         mensagem = coalesce(p_campos->>'mensagem', ''), pasta = coalesce(p_campos->>'pasta', t.pasta),
         qtd_xml = coalesce((p_campos->>'qtd_xml')::integer, t.qtd_xml),
         detalhes = v_detalhes || coalesce((
           -- o serviço que trouxe só uma parte continua dizendo, durante a espera, o que faltou
           select jsonb_object_agg(s.servico, coalesce(v_detalhes->s.servico, '{}'::jsonb)
                    || jsonb_build_object('situacao', 'aguardando_drive', 'mensagem',
                         case when v_detalhes->s.servico->>'situacao' = 'erro' then coalesce(v_detalhes->s.servico->>'mensagem', '') else '' end))
             from (select distinct a.servico from jsonb_to_recordset(p_arquivos) a(servico text)) s), '{}'::jsonb)
   where t.id = p_tarefa;
  perform public.xml_entrega_fechar(p_tarefa); -- nada a enviar, ou tudo confirmado há pouco
  return true;
end $$;

-- Aviso que a equipe vê enquanto a entrega não termina. Com o caminho, o arquivo local não serve mais (ausente ou
-- alterado): fica em conflito e nunca é dado como entregue. O serviço que trouxe só uma parte continua dizendo o que faltou.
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
           coalesce(v_tarefa.detalhes->s.servico, '{}'::jsonb) || jsonb_build_object('mensagem', left(concat_ws(' ',
             case when v_tarefa.entrega_desfecho->'detalhes'->s.servico->>'situacao' = 'erro'
                  then nullif(v_tarefa.entrega_desfecho->'detalhes'->s.servico->>'mensagem', '') end, p_mensagem), 500))), '{}'::jsonb)
    into v_detalhes
    from (select distinct e.servico from public.xml_entrega_tarefas v join public.xml_entregas e on e.id = v.entrega_id
           where v.tarefa_id = p_tarefa and e.estado in ('pendente', 'conflito')
             and (p_caminho is null or e.caminho = p_caminho)) s;
  update public.xml_tarefas t set mensagem = left(p_mensagem, 500), detalhes = v_detalhes
   where t.id = p_tarefa and (t.mensagem, t.detalhes) is distinct from (left(p_mensagem, 500), v_detalhes);
  perform public.xml_entrega_fechar(p_tarefa); -- substituído por coleta mais nova: nada mais a esperar
  return true;
end $$;

-- A pasta da competência e, se houver, a do Dossiê MEI terminaram: encerra todos os arquivos do pedido juntos. Um a um,
-- encerraria outro pedido que divide um arquivo com este e ainda não terminou. p_arquivos: caminho -> {"estado", "md5"}.
-- estado: confirmada (está na pasta), so_na_vps (não foi inteiro para a pasta) ou ausente (sumiu da VPS antes do envio: não há
-- o que tentar de novo; o pedido abre mão dele e termina com erro, para a competência ser pedida outra vez). md5: o do pedido
-- e o que foi lido; se o arquivo foi refeito e registrado de novo no meio, nada é encerrado e o robô repete. Todo arquivo ainda
-- em aberto precisa vir em p_arquivos. Repetir depois de perder a resposta devolve o mesmo resultado.
create or replace function public.xml_entrega_encerrar(p_tarefa uuid, p_tentativa uuid, p_arquivos jsonb)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
  v_tarefa public.xml_tarefas; v_mes date; v_perdidas uuid[]; v_servicos text[];
  c_perdido constant text := 'Um arquivo coletado se perdeu antes de chegar ao Drive. Peça esta competência de novo.';
begin
  if jsonb_typeof(p_arquivos) is distinct from 'object' then
    raise exception 'Lista de arquivos inválida no fim da entrega.' using errcode = '22023';
  end if;
  if exists (select 1 from jsonb_each(p_arquivos) a where jsonb_typeof(a.value->'md5') is distinct from 'array'
                or coalesce(a.value->>'estado', '') not in ('confirmada', 'so_na_vps', 'ausente')) then
    raise exception 'Lista de arquivos inválida no fim da entrega.' using errcode = '22023';
  end if;
  v_tarefa := public.xml_entrega_travar(p_tarefa, p_tentativa);
  if v_tarefa.id is null then return false; end if;
  if v_tarefa.status <> 'entregando' then
    return v_tarefa.status <> 'cancelado' and v_tarefa.entrega_desfecho is not null;
  end if;
  if public.xml_entrega_rota(p_tarefa, p_tentativa) <> 'nova' then return false; end if;
  select a.data_inicio into v_mes from public.xml_agendamentos a where a.id = v_tarefa.agendamento_id;
  -- conferido aqui também: pasta com mudança pela metade não encerra pedido nenhum
  if exists (select 1 from public.xml_publicacoes b join public.xml_pastas_entrega p on p.id = b.pasta_id
              where p.org_id = v_tarefa.org_id and p.ie = v_tarefa.ie and b.estado in ('criar', 'retirar')
                and b.competencia in (v_mes, make_date(extract(year from v_mes)::integer, 12, 31))) then return false; end if;
  if exists (select 1 from public.xml_entrega_tarefas v join public.xml_entregas e on e.id = v.entrega_id
              where v.tarefa_id = p_tarefa and e.estado <> 'cancelada'
                and case when p_arquivos->e.caminho->>'estado' = 'ausente' then false
                         when p_arquivos ? e.caminho then not p_arquivos->e.caminho->'md5' ? e.md5
                         else e.estado in ('pendente', 'conflito') end) then return false; end if;
  update public.xml_entregas e
     set estado = p_arquivos->e.caminho->>'estado', motivo = '', md5_observado = null,
         confirmada_em = case when p_arquivos->e.caminho->>'estado' = 'confirmada' then coalesce(e.confirmada_em, clock_timestamp()) end
    from public.xml_entrega_tarefas v
   where v.tarefa_id = p_tarefa and e.id = v.entrega_id and e.estado <> 'cancelada'
     and p_arquivos->e.caminho->>'estado' in ('confirmada', 'so_na_vps');

  -- o que sumiu e nenhum outro pedido levou; se outro pedido ainda espera o arquivo, ele continua sendo só daquele
  select array_agg(e.id), array_agg(distinct e.servico) into v_perdidas, v_servicos
    from public.xml_entrega_tarefas v join public.xml_entregas e on e.id = v.entrega_id
   where v.tarefa_id = p_tarefa and e.estado in ('pendente', 'conflito') and p_arquivos->e.caminho->>'estado' = 'ausente';
  if v_perdidas is not null then
    update public.xml_tarefas t set entrega_desfecho = t.entrega_desfecho || jsonb_build_object('status', 'erro', 'mensagem', c_perdido,
        'detalhes', (t.entrega_desfecho->'detalhes') || (
          select jsonb_object_agg(s, coalesce(t.entrega_desfecho->'detalhes'->s, '{}'::jsonb) || jsonb_build_object('situacao', 'erro',
                   'mensagem', left(concat_ws(' ', case when t.entrega_desfecho->'detalhes'->s->>'situacao' = 'erro'
                                              then nullif(t.entrega_desfecho->'detalhes'->s->>'mensagem', '') end, c_perdido), 500)))
            from unnest(v_servicos) s))
     where t.id = p_tarefa;
    delete from public.xml_entrega_tarefas v where v.tarefa_id = p_tarefa and v.entrega_id = any(v_perdidas);
    update public.xml_entregas e set motivo = 'arquivo_local_indisponivel'  -- não foi alguém que cancelou o pedido
     where e.id = any(v_perdidas) and e.estado = 'cancelada';
  end if;
  perform public.xml_entrega_fechar(p_tarefa);
  return true;
end $$;

do $$
declare f regprocedure;
begin
  for f in select p.oid::regprocedure from pg_catalog.pg_proc p where p.pronamespace = 'public'::regnamespace
            and p.proname in ('xml_entrega_rota', 'xml_entrega_autorizar', 'xml_entrega_registrar', 'xml_entrega_anotar', 'xml_entrega_encerrar') loop
    execute format('revoke all on function %s from public, anon, authenticated', f);
    execute format('grant execute on function %s to service_role', f);
  end loop;
end $$;

notify pgrst, 'reload schema';
commit;
