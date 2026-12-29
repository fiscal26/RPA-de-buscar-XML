-- Spec 04, item 11 (E4b, P07): o serviço que terminou vai para a pasta sem esperar os outros do pedido. Nada é registrado nem encerrado aqui:
-- o fim da coleta registra e confere o pedido inteiro, como sempre.
begin;
set local lock_timeout = '5s';

-- A tentativa que publicou a linha antes do fim da coleta. No fim dela, o que o escritório já tirou da pasta não volta.
alter table public.xml_publicacoes add column if not exists coleta uuid;

create or replace function public.xml_pasta_decidir(p_org uuid, p_reserva uuid, p_tarefa uuid, p_tentativa uuid, p_pasta uuid,
  p_competencia date, p_versao integer, p_arquivos jsonb, p_conferencias jsonb default '{}'::jsonb, p_ausentes jsonb default '{}'::jsonb,
  p_sem_original jsonb default '[]'::jsonb,  -- arquivos que o escritório apagou e cujo original não existe mais: não há como devolver as notas
  p_avisos jsonb default '{}'::jsonb)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
  v_nfse constant boolean := extract(day from p_competencia) in (2, 3);
  v_saem jsonb; v_tarefa public.xml_tarefas; v_antes text[]; v_depois text[]; v_ficam uuid[]; v_antecipada boolean;
  c_nota constant text := '^(nota|evento|xml):';  -- não sai da pasta. Aviso resolvido e lote derivado saem
begin
  if jsonb_typeof(p_arquivos) is distinct from 'array' or jsonb_typeof(p_conferencias) is distinct from 'object'
     or jsonb_typeof(p_ausentes) is distinct from 'object' or jsonb_typeof(p_sem_original) is distinct from 'array'
     or jsonb_typeof(p_avisos) is distinct from 'object' then
    raise exception 'Decisão da pasta inválida.' using errcode = '22023';
  end if;
  select coalesce(jsonb_object_agg(x->>'sai', x->>'motivo') filter (where x ? 'sai'), '{}'), coalesce(jsonb_agg(x order by n) filter (where not x ? 'sai'), '[]')
    into v_saem, p_arquivos from jsonb_array_elements(p_arquivos) with ordinality y(x, n);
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
  perform 1 from public.xml_pastas_entrega p where p.id = p_pasta and p.org_id = p_org;
  if not found then return false; end if;
  insert into public.xml_pasta_meses (pasta_id, competencia) values (p_pasta, p_competencia) on conflict do nothing;
  update public.xml_pasta_meses m set versao = m.versao + 1, ausentes = p_ausentes, avisos = p_avisos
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
  if v_nfse and exists (select 1 from public.xml_publicacoes a where a.pasta_id = p_pasta and a.competencia = p_competencia
        and a.estado = 'publicada' and a.id <> all(v_ficam) and coalesce(v_saem->>a.id::text, '') not in ('cancelada', 'sem_notas')
        and not exists (select 1 from jsonb_array_elements(p_arquivos) x where x->>'substitui' = a.id::text)) then
    raise exception 'A decisão tiraria da pasta um arquivo da NFS-e sem motivo.' using errcode = '23514';
  end if;
  select coalesce(array_agg(i->>'id'), '{}') into v_antes from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) i
   where a.pasta_id = p_pasta and a.competencia = p_competencia and a.estado = 'publicada' and i->>'id' ~ c_nota and not p_sem_original ? a.id::text;

  update public.xml_publicacoes a set estado = 'retirar', motivo = coalesce(v_saem->>a.id::text, '')
   where a.pasta_id = p_pasta and a.competencia = p_competencia and a.estado = 'publicada' and a.id <> all(v_ficam);
  insert into public.xml_publicacoes (pasta_id, competencia, subpasta, nome, servico, origem, caminho, solto, md5, tamanho, itens, texto, drive_id, substitui, coleta)
  select p_pasta, p_competencia, coalesce(x.subpasta, ''), x.nome, x.servico, x.origem, x.caminho, x.solto, x.md5, x.tamanho, x.itens, x.texto,
         coalesce(s.drive_id, x.drive_id), s.id, case when v_antecipada then p_tentativa end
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
  if not v_antes <@ v_depois then
    raise exception 'A decisão tiraria da pasta uma nota já entregue.' using errcode = '23514';
  end if;

  -- só o recálculo aplica as escolhas, todas de uma vez: o pedido em curso pode nem tratar daquelas notas
  update public.xml_pasta_conferencias c set aplicada = true
   where p_tarefa is null and c.pasta_id = p_pasta and c.competencia = p_competencia and c.vale is not null and not c.aplicada;
  insert into public.xml_pasta_conferencias as c (pasta_id, competencia, item, versoes)
  select p_pasta, p_competencia, k.key, k.value from jsonb_each(p_conferencias) k
  on conflict (pasta_id, competencia, item) do update set versoes = excluded.versoes, vale = null, aplicada = false, criado_em = now()
   -- versão que ninguém conferiu ainda, ou a escolhida se perdeu: volta a esperar
   where c.versoes <> excluded.versoes or exists (
     select 1 from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) i
      where a.pasta_id = p_pasta and p_sem_original ? a.id::text and i->>'id' = c.item);
  return true;
end $$;

-- Diz na tela como está o serviço antecipado. Sem mensagem: chegou à pasta. Com mensagem: o que falta para ir. Vazia: o texto da coleta volta.
-- Só mexe no que a tela mostra como à espera do Drive.
create or replace function public.xml_entrega_antecipada(p_tarefa uuid, p_tentativa uuid, p_servicos text[], p_mensagem text default null)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_tarefa public.xml_tarefas;
begin
  v_tarefa := public.xml_entrega_travar(p_tarefa, p_tentativa);
  if v_tarefa.id is null or v_tarefa.status <> 'processando' then return false; end if;
  update public.xml_tarefas t set detalhes = t.detalhes || coalesce((
      select jsonb_object_agg(d.servico, d.valor - 'mensagem_da_coleta' || jsonb_strip_nulls(jsonb_build_object(
               'situacao', case when p_mensagem is null then 'concluido' end,
               'mensagem', coalesce(left(nullif(p_mensagem, ''), 500), d.da_coleta),
               'mensagem_da_coleta', case when p_mensagem <> '' then d.da_coleta end)))
        from (select s.servico, t.detalhes->s.servico as valor,
                     coalesce(t.detalhes->s.servico->>'mensagem_da_coleta', t.detalhes->s.servico->>'mensagem') as da_coleta
                from unnest(p_servicos) s(servico)) d
       where d.valor->>'situacao' = 'aguardando_drive'), '{}'::jsonb)
   where t.id = p_tarefa;
  return true;
end $$;
revoke all on function public.xml_entrega_antecipada(uuid, uuid, text[], text) from public, anon, authenticated, service_role;
grant execute on function public.xml_entrega_antecipada(uuid, uuid, text[], text) to service_role;

notify pgrst, 'reload schema';
commit;
