-- Spec 03, etapa 7b: a NFS-e também sai pela pasta nova. O mês da NFS-e tem dois dias próprios em xml_pasta_meses: o dia 2 é o que fica
-- em Empresas (lotes, planilha e aviso) e o dia 3 é o de Consulta NFS-e (uma nota por arquivo, só para consulta; PO-78-34 e 41).
-- O pedido registra um arquivo por mês, entrega.json, com o lugar de cada um. Só alcança escritório com a rota nfse_nacional.
-- Aplicar depois do robô e do servidor/drive.sh que conhecem essa rota.
begin;

-- ------------------------------------------------------------------------------------------------ rota
alter table public.organizacoes drop constraint if exists organizacoes_drive_rotas_check;
alter table public.organizacoes add constraint organizacoes_drive_rotas_check check (drive_rotas is null or coalesce(
  jsonb_typeof(drive_rotas) = 'object' and drive_rotas <> '{}'::jsonb and drive_rotas - array['sefaz_pb', 'nfse_nacional'] = '{}'::jsonb
  and coalesce(drive_rotas->'sefaz_pb', '"nova"') in ('"preparando"', '"nova"', '"pausada"')
  and coalesce(drive_rotas->'nfse_nacional', '"nova"') in ('"preparando"', '"nova"', '"pausada"'), false));

create or replace function public.xml_drive_rota_mudar() returns trigger
language plpgsql set search_path = pg_catalog, pg_temp as $$
declare v_origem text; v_de text; v_para text;
begin
  foreach v_origem in array array['sefaz_pb', 'nfse_nacional'] loop
    v_de := case when tg_op = 'UPDATE' then coalesce(old.drive_rotas->>v_origem, '') else '' end;
    v_para := coalesce(new.drive_rotas->>v_origem, '');
    -- depois de "nova" não há volta para a cópia periódica: ela recolocaria na pasta o que saiu dela
    if v_de <> v_para and (v_de, v_para) not in (('', 'preparando'), ('preparando', ''), ('preparando', 'nova'), ('nova', 'pausada'), ('pausada', 'nova')) then
      raise exception 'Rota do Drive: de "%" para "%" não é permitido.', v_de, v_para;
    end if;
  end loop;
  -- as duas dividem a pasta da empresa e o mesmo publicador. Pausar a do ATF para também a NFS-e
  if v_de <> v_para and v_para = 'nova' and new.drive_rotas->>'sefaz_pb' is distinct from 'nova' then
    raise exception 'Rota do Drive: a da NFS-e só pode ser ligada com a do ATF em "nova".';
  end if;
  return new;
end $$;

-- A rota da pasta deste pedido: vazia (como antes), preparando, nova ou pausada. Nulo: a tentativa não é mais a da tarefa.
create or replace function public.xml_entrega_rota(p_tarefa uuid, p_tentativa uuid) returns text
language plpgsql stable security definer set search_path = pg_catalog, pg_temp as $$
begin
  return (select case when a.origem <> 'nfse' then coalesce(o.drive_rotas->>'sefaz_pb', '')
                      when o.drive_rotas->>'nfse_nacional' = 'nova' and o.drive_rotas->>'sefaz_pb' is distinct from 'nova' then 'pausada'
                      else coalesce(o.drive_rotas->>'nfse_nacional', '') end
            from public.xml_tarefas t join public.xml_agendamentos a on a.id = t.agendamento_id join public.organizacoes o on o.id = t.org_id
           where t.id = p_tarefa and t.tentativa_id = p_tentativa);
end $$;

-- ------------------------------------------------------------------------------------------------ a pasta da NFS-e
alter table public.xml_pasta_meses drop constraint if exists xml_pasta_meses_competencia_check;
alter table public.xml_pasta_meses add constraint xml_pasta_meses_competencia_check check (extract(day from competencia) in (1, 2, 3)
  or (extract(month from competencia) = 12 and extract(day from competencia) = 31));  -- 31/12: o Dossiê MEI do ano
-- Empresa sem inscrição estadual: a pasta é reconhecida pelo CNPJ até a inscrição aparecer
alter table public.xml_pastas_entrega drop constraint if exists xml_pastas_entrega_ie_check;
alter table public.xml_pastas_entrega add constraint xml_pastas_entrega_ie_check check (ie ~ '^([0-9]{9}|[0-9]{14})$');
-- O CNPJ da NFS-e que vai para esta pasta
alter table public.xml_pastas_entrega add column if not exists nfse_cnpj text check (nfse_cnpj ~ '^[0-9]{14}$');
create unique index if not exists xml_pastas_entrega_nfse_idx on public.xml_pastas_entrega (org_id, nfse_cnpj);

-- Interna: em qual pasta entra a NFS-e do CNPJ. As candidatas são as inscrições do cadastro, e não as pastas que já existem: com duas
-- inscrições e uma só confirmada, a outra pode ser a certa. motivo: vazio (achou), sem_pasta (falta confirmar a de "ie") ou
-- nfse_codigo (o código da NFS-e não aponta uma inscrição só).
create or replace function public.xml_pasta_da_nfse(p_org uuid, p_cnpj text, out pasta uuid, out ie text, out motivo text)
language plpgsql stable security definer set search_path = pg_catalog, pg_temp as $$
declare v_codigo text; v_todas integer; v_servem integer; v_outro text;
begin
  motivo := '';
  select p.id, p.ie into pasta, ie from public.xml_pastas_entrega p where p.org_id = p_org and p.nfse_cnpj = p_cnpj;
  if pasta is not null then return; end if;
  v_codigo := coalesce((select lower(btrim(n.codigo)) from public.xml_nfse_empresas n where n.org_id = p_org and n.cnpj = p_cnpj), '');
  with candidatas as (
    select e.ie, p.id, p.nfse_cnpj, v_codigo = '' or lower(coalesce(p.codigo, btrim(e.codigo))) = v_codigo as serve
      from public.xml_empresas e left join public.xml_pastas_entrega p on p.org_id = e.org_id and p.ie = e.ie
     where e.org_id = p_org and e.cnpj = p_cnpj)
  select count(*), count(*) filter (where c.serve), min(c.ie) filter (where c.serve), min(c.id::text) filter (where c.serve), min(c.nfse_cnpj) filter (where c.serve)
    into v_todas, v_servem, ie, pasta, v_outro from candidatas c;
  if v_todas = 0 then
    ie := p_cnpj; motivo := 'sem_pasta';
  elsif v_servem <> 1 or v_outro is not null then
    pasta := null; ie := p_cnpj; motivo := 'nfse_codigo';
  elsif pasta is null then
    motivo := 'sem_pasta';
  end if;
end $$;

-- Pastas com mudança começada e não terminada, para retomar depois de uma queda, de um cancelamento ou da reativação, e
-- pastas em que a LotiVisse escolheu a versão que vale. As da NFS-e só com a rota dela aberta.
create or replace function public.xml_pastas_pendentes() returns table (org_id uuid, ie text, competencia date)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select distinct p.org_id, p.ie, a.competencia
    from (select b.pasta_id, b.competencia from public.xml_publicacoes b where b.estado in ('criar', 'retirar')
          union all select c.pasta_id, c.competencia from public.xml_pasta_conferencias c where c.vale is not null and not c.aplicada) a
    join public.xml_pastas_entrega p on p.id = a.pasta_id
    join public.organizacoes o on o.id = p.org_id and o.ativo and o.drive_rotas->>'sefaz_pb' = 'nova'
   where not extract(day from a.competencia) in (2, 3) or o.drive_rotas->>'nfse_nacional' = 'nova' order by 1, 2, 3;
$$;

-- Como a pasta está. Com um CNPJ em p_ie, é a pasta da NFS-e, que na primeira entrega fica ligada a ele. Nulo: reserva perdida.
-- {"bloqueio"}: sem_pasta (falta o código e o apelido confirmados) ou nfse_codigo.
create or replace function public.xml_pasta_ler(p_org uuid, p_reserva uuid, p_ie text, p_competencia date, p_tarefa uuid default null) returns jsonb
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_pasta public.xml_pastas_entrega; v_nfse record;
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return null; end if;
  if p_ie ~ '^[0-9]{14}$' then
    select * into v_nfse from public.xml_pasta_da_nfse(p_org, p_ie);
    if v_nfse.motivo <> '' then return jsonb_build_object('bloqueio', v_nfse.motivo); end if;
    update public.xml_pastas_entrega p set nfse_cnpj = p_ie where p.id = v_nfse.pasta and p.nfse_cnpj is null;
    select p.* into v_pasta from public.xml_pastas_entrega p where p.id = v_nfse.pasta;
  else
    select p.* into v_pasta from public.xml_pastas_entrega p where p.org_id = p_org and p.ie = p_ie;
  end if;
  if v_pasta.id is null then return '{"bloqueio": "sem_pasta"}'::jsonb; end if;
  return jsonb_build_object('pasta_id', v_pasta.id, 'nome', v_pasta.nome,
    'ja_refeitos', coalesce((select jsonb_agg(distinct s.servico) from public.xml_tarefas t join public.xml_agendamentos a on a.id = t.agendamento_id
      join public.xml_tarefas n on n.org_id = t.org_id and n.ie = t.ie and n.criado_em > t.suspensa_em and n.status <> 'cancelado' and n.entrega_desfecho is not null
      join public.xml_agendamentos b on b.id = n.agendamento_id and b.data_inicio = a.data_inicio
      cross join unnest(public.xml_tipos_expandidos(n.tipos)) s(servico) where t.id = p_tarefa), '[]'::jsonb),
    'versao', coalesce((select m.versao from public.xml_pasta_meses m where m.pasta_id = v_pasta.id and m.competencia = p_competencia), 0),
    'ausentes', coalesce((select m.ausentes from public.xml_pasta_meses m where m.pasta_id = v_pasta.id and m.competencia = p_competencia), '{}'::jsonb),
    'avisos', coalesce((select m.avisos from public.xml_pasta_meses m where m.pasta_id = v_pasta.id and m.competencia = p_competencia), '{}'::jsonb),
    -- a primeira entrega do mês leva o que o acervo já tinha, menos o que só veio em pedido cancelado ou excluído
    'cancelados', coalesce((select jsonb_agg(e.caminho || '|' || e.md5) from public.xml_entregas e
      where e.org_id = p_org and e.ie = p_ie and e.competencia = p_competencia and e.estado = 'cancelada' and e.motivo in ('pedido_cancelado', 'sem_tarefa') and not e.ja_entregue), '[]'::jsonb),
    'arquivos', coalesce((select jsonb_agg(to_jsonb(a) order by a.ordem) from public.xml_publicacoes a
                           where a.pasta_id = v_pasta.id and a.competencia = p_competencia and a.estado <> 'retirada'), '[]'::jsonb),
    'conferencias', coalesce((select jsonb_object_agg(c.item, jsonb_build_object('vale', c.vale, 'aplicada', c.aplicada, 'versoes', c.versoes))
      from public.xml_pasta_conferencias c where c.pasta_id = v_pasta.id and c.competencia = p_competencia), '{}'::jsonb),
    'pastas', coalesce((select jsonb_object_agg(d.caminho, d.drive_id) from public.xml_pastas_drive d
      where d.org_id = p_org and (d.caminho in ('.', 'Empresas', 'Consulta NFS-e') or starts_with(d.caminho || '/', 'Empresas/' || v_pasta.nome || '/')
        or starts_with(d.caminho || '/', 'Consulta NFS-e/' || v_pasta.nome || '/'))), '{}'::jsonb));
end $$;

-- Grava a decisão antes de qualquer efeito no Drive. p_arquivos é a pasta inteira como deve ficar: {"id"} para o que
-- continua, os campos do arquivo para o que entra. O que ficou de fora será retirado, depois que os novos estiverem lá.
-- Na NFS-e, o que sai vem com o motivo, {"sai": id, "motivo"}: arquivo que só falta no servidor fica na pasta.
-- Sem tarefa (p_tarefa nulo) só vale para recalcular a pasta depois que a LotiVisse escolheu uma versão.
-- Falso: reserva ou tarefa perdida, decisão feita sobre versão velha ou mudança anterior ainda não terminada.
create or replace function public.xml_pasta_decidir(p_org uuid, p_reserva uuid, p_tarefa uuid, p_tentativa uuid, p_pasta uuid,
  p_competencia date, p_versao integer, p_arquivos jsonb, p_conferencias jsonb default '{}'::jsonb, p_ausentes jsonb default '{}'::jsonb,
  p_sem_original jsonb default '[]'::jsonb,  -- arquivos que o escritório apagou e cujo original não existe mais: não há como devolver as notas
  p_avisos jsonb default '{}'::jsonb)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
  v_nfse constant boolean := extract(day from p_competencia) in (2, 3);
  v_saem jsonb; v_tarefa public.xml_tarefas; v_antes text[]; v_depois text[]; v_ficam uuid[];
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
    if v_tarefa.id is null or v_tarefa.org_id <> p_org or v_tarefa.status <> 'entregando' then return false; end if;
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
  insert into public.xml_publicacoes (pasta_id, competencia, subpasta, nome, servico, origem, caminho, solto, md5, tamanho, itens, texto, drive_id, substitui)
  select p_pasta, p_competencia, coalesce(x.subpasta, ''), x.nome, x.servico, x.origem, x.caminho, x.solto, x.md5, x.tamanho, x.itens, x.texto,
         coalesce(s.drive_id, x.drive_id), s.id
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

-- Pergunta feita antes de cada efeito no Drive. Retirar só depois que tudo o que entra já está lá.
create or replace function public.xml_publicacao_autorizar(p_org uuid, p_reserva uuid, p_id uuid) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  return exists (select 1 from public.xml_publicacoes a join public.xml_pastas_entrega p on p.id = a.pasta_id
                  join public.organizacoes o on o.id = p.org_id
                  where a.id = p_id and p.org_id = p_org and (not extract(day from a.competencia) in (2, 3) or o.drive_rotas->>'nfse_nacional' = 'nova')
                    and (a.estado = 'criar' or (a.estado = 'retirar' and not exists (
                    select 1 from public.xml_publicacoes b where b.pasta_id = a.pasta_id and b.competencia = a.competencia
                       and b.estado = 'criar'))));
end $$;

-- p_motivo vazio: foi para a lixeira, e vale o motivo da decisão. Preenchido: não é mais nosso (alterado, movido ou apagado pelo escritório) e ficou lá.
create or replace function public.xml_publicacao_retirada(p_org uuid, p_reserva uuid, p_id uuid, p_motivo text default '') returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if not public.xml_publicacao_autorizar(p_org, p_reserva, p_id) then
    return exists (select 1 from public.xml_publicacoes a join public.xml_pastas_entrega p on p.id = a.pasta_id
                    where a.id = p_id and p.org_id = p_org and a.estado = 'retirada');  -- resposta anterior perdida
  end if;
  update public.xml_publicacoes a set estado = 'retirada', retirada_em = clock_timestamp(), motivo = coalesce(nullif(p_motivo, ''), a.motivo), itens = '[]'
   where a.id = p_id and a.estado = 'retirar';
  return found;
end $$;

-- ------------------------------------------------------------------------------------------------ registro da entrega
-- Interna: os serviços da tarefa a que os arquivos pertencem. O da NFS-e (nfse_mes) é o mês inteiro: responde por todos os pedidos.
create or replace function public.xml_entrega_servicos(p_tarefa uuid, p_servicos text[]) returns text[]
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select coalesce(array_agg(distinct x.servico), '{}') from unnest(p_servicos) s(nome) cross join lateral
    unnest(case when s.nome = 'nfse_mes' then (select t.tipos from public.xml_tarefas t where t.id = p_tarefa) else array[s.nome] end) x(servico);
$$;

-- O conteúdo de cada arquivo que esta tarefa espera agora: {caminho: [md5]}. Lido antes do disco, tudo o que está aqui já está nele.
create or replace function public.xml_entrega_esperados(p_tarefa uuid, p_tentativa uuid) returns jsonb
language plpgsql stable security definer set search_path = pg_catalog, pg_temp as $$
begin
  return coalesce((select jsonb_object_agg(x.caminho, x.md5s) from (
    select e.caminho, jsonb_agg(e.md5 order by e.md5) as md5s from public.xml_tarefas t
      join public.xml_entrega_tarefas v on v.tarefa_id = t.id join public.xml_entregas e on e.id = v.entrega_id
     where t.id = p_tarefa and t.tentativa_id = p_tentativa and e.estado <> 'cancelada' group by e.caminho) x), '{}'::jsonb);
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
  if v_superados is not null then v_superados := public.xml_entrega_servicos(p_tarefa, v_superados); end if;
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
-- O arquivo pode dizer de que competência é ("AAAA-MM"): um pedido de NFS-e também leva os meses que mudaram.
create or replace function public.xml_entrega_registrar(p_tarefa uuid, p_tentativa uuid, p_campos jsonb, p_arquivos jsonb)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_tarefa public.xml_tarefas; v_competencia date; v_detalhes jsonb; v_com_rota boolean; v_confirmadas timestamptz;
begin
  if jsonb_typeof(p_campos) is distinct from 'object' or jsonb_typeof(p_arquivos) is distinct from 'array'
     or (p_campos - array['status','mensagem','detalhes','pasta','qtd_xml']) <> '{}'::jsonb
     or coalesce(p_campos->>'status', 'concluido') not in ('concluido', 'sem_notas', 'erro', 'fora_do_ar', 'certificado', 'senha_invalida', 'cancelado') then
    raise exception 'Campos inválidos no registro da entrega.' using errcode = '22023';
  end if;
  if exists (select 1 from jsonb_to_recordset(p_arquivos) a(servico text, caminho text, md5 text, competencia text)
              where a.competencia !~ '^[0-9]{4}-(0[1-9]|1[0-2])$' or coalesce(a.servico, '') = '' or coalesce(a.caminho, '') = '' or a.md5 is null)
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
  select v_tarefa.org_id, v_tarefa.ie, coalesce((a.competencia || '-01')::date, v_competencia), a.servico, a.caminho, a.md5, a.tamanho
    from jsonb_to_recordset(p_arquivos) a(servico text, caminho text, md5 text, tamanho bigint, competencia text) order by a.caminho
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
             from unnest(public.xml_entrega_servicos(p_tarefa, array(select a.servico from jsonb_to_recordset(p_arquivos) a(servico text)))) s(servico)), '{}'::jsonb)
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
    from unnest(public.xml_entrega_servicos(p_tarefa, array(select e.servico from public.xml_entrega_tarefas v join public.xml_entregas e on e.id = v.entrega_id
           where v.tarefa_id = p_tarefa and e.estado in ('pendente', 'conflito')
             and (p_caminho is null or e.caminho = p_caminho)))) s(servico);
  update public.xml_tarefas t set mensagem = left(p_mensagem, 500), detalhes = v_detalhes
   where t.id = p_tarefa and (t.mensagem, t.detalhes) is distinct from (left(p_mensagem, 500), v_detalhes);
  perform public.xml_entrega_fechar(p_tarefa); -- substituído por coleta mais nova: nada mais a esperar
  return true;
end $$;

-- A pasta terminou: encerra todos os arquivos do pedido juntos. Um a um, encerraria outro pedido que divide um arquivo com este e
-- ainda não terminou. p_arquivos: caminho -> {"estado", "md5"}. estado: confirmada (está na pasta), so_na_vps (não foi inteiro para a
-- pasta) ou ausente (sumiu da VPS antes do envio: não há o que tentar de novo; o pedido abre mão dele e termina com erro, para a
-- competência ser pedida outra vez). md5: o do pedido e o que foi lido; se o arquivo foi refeito e registrado de novo no meio, nada é
-- encerrado e o robô repete. Todo arquivo ainda em aberto precisa vir em p_arquivos. Repetir depois de perder a resposta devolve o mesmo
-- resultado. NFS-e que ficou registrada e a rota voltou a ser a antiga: encerra sem pasta, e a cópia periódica leva os arquivos.
create or replace function public.xml_entrega_encerrar(p_tarefa uuid, p_tentativa uuid, p_arquivos jsonb)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
  v_tarefa public.xml_tarefas; v_mes date; v_perdidas uuid[]; v_servicos text[]; v_nfse boolean; v_rota text;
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
  select a.data_inicio, a.origem = 'nfse' into v_mes, v_nfse from public.xml_agendamentos a where a.id = v_tarefa.agendamento_id;
  v_rota := public.xml_entrega_rota(p_tarefa, p_tentativa);
  if v_rota <> 'nova' and not (v_nfse and v_rota = '') then return false; end if;
  -- conferido aqui também: pasta com mudança pela metade não encerra pedido nenhum
  if exists (select 1 from public.xml_publicacoes b join public.xml_pastas_entrega p on p.id = b.pasta_id
              where p.org_id = v_tarefa.org_id and case when v_nfse then p.nfse_cnpj else p.ie end = v_tarefa.ie and b.estado in ('criar', 'retirar')
                and case when v_nfse then extract(day from b.competencia) in (2, 3) and date_trunc('month', b.competencia)::date in (
                           select e.competencia from public.xml_entrega_tarefas v join public.xml_entregas e on e.id = v.entrega_id where v.tarefa_id = p_tarefa)
                         else b.competencia in (v_mes, make_date(extract(year from v_mes)::integer, 12, 31)) end) then return false; end if;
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
    v_servicos := public.xml_entrega_servicos(p_tarefa, v_servicos);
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

-- ------------------------------------------------------------------------------------------------ portal
-- Interna: a empresa tem pedido em andamento ou esperando a pasta, da SEFAZ ou da NFS-e que entra nela. Na tarefa da NFS-e, "ie" é o CNPJ.
create or replace function public.xml_pasta_pedidos(p_org uuid, p_ie text) returns integer
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select count(*)::integer from public.xml_tarefas t
   where t.org_id = p_org and (t.ie = p_ie or t.ie = (select p.nfse_cnpj from public.xml_pastas_entrega p where p.org_id = p_org and p.ie = p_ie)) and t.status in ('pendente', 'processando', 'entregando');
$$;

-- Interna: a identidade da pasta (inscrição ou, sem ela, o CNPJ da NFS-e) está no cadastro do escritório.
create or replace function public.xml_pasta_no_cadastro(p_org uuid, p_ie text) returns boolean
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select exists (select 1 from public.xml_empresas e where e.org_id = p_org and e.ie = p_ie)
      or exists (select 1 from public.xml_nfse_empresas n where n.org_id = p_org and n.cnpj = p_ie);
$$;

-- Empresas dos escritórios com rota do Drive, com a pasta de cada uma. Inclui a que saiu do cadastro e tem pasta com entrega ou
-- pedido em aberto: sem ela na tela, ninguém a desbloquearia. A LotiVisse vê todas; o escritório, as dele. Com a rota da NFS-e, a empresa
-- que só tem NFS-e aparece pelo CNPJ.
create or replace function public.xml_pastas_portal() returns table (
  org_id uuid, escritorio text, ie text, cnpj text, empresa text, no_cadastro boolean, codigo_cadastro text, codigo text, apelido text,
  nome_pasta text, renomear_de text, confirmada_nome text, confirmada_em timestamptz, entregue boolean, esperando integer, codigo_de text,
  codigo_de_removida boolean, pode_mudar boolean)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with quem as (select public.sou_admin() as admin, public.minha_org() as org),
  orgs as (select o.id, o.nome, q.admin, o.drive_rotas ? 'nfse_nacional' as nfse from quem q join public.organizacoes o on q.admin or o.id = q.org
            where o.drive_rotas ?| array['sefaz_pb', 'nfse_nacional']),
  -- uma leitura só dos pedidos, e não uma por empresa: no dia da ativação nenhuma tem pasta
  pedidos as materialized (
    select t.org_id, t.ie, count(*)::integer as n, max(t.nome) as nome from public.xml_tarefas t join orgs o on o.id = t.org_id
     where t.status = 'entregando' and (o.nfse or t.ie ~ '^[0-9]{9}$') group by t.org_id, t.ie),
  notas as materialized (  -- a pasta em que entra a NFS-e de cada CNPJ
    select c.org_id, c.cnpj, r.ie, r.motivo from (
      select n.org_id, n.cnpj from public.xml_nfse_empresas n join orgs o on o.id = n.org_id and o.nfse
      union select t.org_id, t.ie from pedidos t where t.ie ~ '^[0-9]{14}$') c cross join lateral public.xml_pasta_da_nfse(c.org_id, c.cnpj) r),
  esperando as (
    select t.org_id, coalesce(n.ie, t.ie) as ie, sum(t.n)::integer as n, max(t.nome) as nome
      from pedidos t left join notas n on n.org_id = t.org_id and n.cnpj = t.ie group by 1, 2),
  identidades as (
    select e.org_id, e.ie from public.xml_empresas e join orgs o on o.id = e.org_id
    union select n.org_id, n.ie from notas n
    union select p.org_id, p.ie from public.xml_pastas_entrega p join orgs o on o.id = p.org_id
           where exists (select 1 from public.xml_pasta_meses m where m.pasta_id = p.id)
    union select t.org_id, t.ie from esperando t)
  select i.org_id, o.nome, i.ie, coalesce(e.cnpj, x.cnpj, ''), coalesce(e.nome, x.nome, p.apelido, t.nome, ''), e.id is not null or x.id is not null,
         c.codigo, p.codigo, p.apelido, p.nome, coalesce(p.renomear_de, ''), p.confirmada_nome, p.confirmada_em, m.tem, coalesce(t.n, 0), r.nome,
         coalesce(r.removida, false), (o.admin or not m.tem) and n.motivo is distinct from 'nfse_codigo'
    from identidades i join orgs o on o.id = i.org_id
    left join public.xml_empresas e on e.org_id = i.org_id and e.ie = i.ie
    left join public.xml_nfse_empresas x on x.org_id = i.org_id and x.cnpj = i.ie
    left join notas n on n.org_id = i.org_id and n.cnpj = i.ie and n.ie = i.ie
    left join public.xml_pastas_entrega p on p.org_id = i.org_id and p.ie = i.ie
    cross join lateral (select coalesce(e.codigo, x.codigo, '') as codigo) c
    cross join lateral (select exists (select 1 from public.xml_pasta_meses y where y.pasta_id = p.id) as tem) m
    left join esperando t on p.id is null and t.org_id = i.org_id and t.ie = i.ie
    -- de quem é a pasta que já usa o código do cadastro desta empresa (PO-78-35). A que nasceu pelo CNPJ dela não é de outra
    left join lateral (select y.nome, not z.tem as removida
                         from public.xml_pastas_entrega y cross join lateral (select public.xml_pasta_no_cadastro(y.org_id, y.ie) as tem) z
                        where p.id is null and y.org_id = i.org_id and y.ie is distinct from e.cnpj and lower(y.codigo) = lower(btrim(c.codigo))
                          and (z.tem or public.xml_pasta_pedidos(y.org_id, y.ie) > 0 or exists (select 1 from public.xml_pasta_meses w where w.pasta_id = y.id))) r on true
   order by o.nome, 5, i.ie;
$$;

-- Em qual pasta entra a NFS-e de cada CNPJ, para a mesma tela. ie: a linha dela (o próprio CNPJ, sem inscrição que sirva). ligada: já
-- houve entrega nessa pasta. problema: 'codigo' quando o código da NFS-e não aponta uma inscrição só. codigo: o do cadastro da NFS-e, que vem da planilha.
create or replace function public.xml_pastas_nfse_portal() returns table (org_id uuid, cnpj text, ie text, ligada boolean, problema text, codigo text)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with quem as (select public.sou_admin() as admin, public.minha_org() as org)
  select c.org_id, c.cnpj, r.ie, exists (select 1 from public.xml_pastas_entrega p where p.id = r.pasta and p.nfse_cnpj = c.cnpj),
         case when r.motivo = 'nfse_codigo' then 'codigo' else '' end,
         coalesce((select btrim(n.codigo) from public.xml_nfse_empresas n where n.org_id = c.org_id and n.cnpj = c.cnpj), '')
    from (select n.org_id, n.cnpj from public.xml_nfse_empresas n
          union select t.org_id, t.ie from public.xml_tarefas t where t.status = 'entregando' and t.ie ~ '^[0-9]{14}$'
          union select p.org_id, p.nfse_cnpj from public.xml_pastas_entrega p where p.nfse_cnpj is not null) c
    join quem q on q.admin or c.org_id = q.org
    join public.organizacoes o on o.id = c.org_id and o.drive_rotas ? 'nfse_nacional'
    cross join lateral public.xml_pasta_da_nfse(c.org_id, c.cnpj) r
   order by 1, 2;
$$;

-- Confirma ou muda o código e o apelido da pasta. p_visto: o nome que a tela mostrava ("" se não havia). p_assumir: a empresa mudou de
-- inscrição estadual, e a LotiVisse passa para ela a pasta da inscrição antiga. A pasta que nasceu pelo CNPJ, sem inscrição, passa sozinha
-- para a inscrição confirmada aqui: continua uma só. Devolve 'ok' ou por que não: sem_empresa, invalido,
-- mudou (outra pessoa mudou antes), so_lotivisse (já houve entrega), ocupado (o robô está com a pasta agora), codigo_repetido,
-- codigo_de_removida (a LotiVisse pode assumir), nome_repetido ou aguarda_renomear (outra pasta ainda tem esse nome no Drive).
create or replace function public.xml_pasta_nomear(p_org uuid, p_ie text, p_codigo text, p_apelido text, p_visto text, p_assumir boolean default false)
returns text language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
  v_admin boolean := public.sou_admin(); v_pasta public.xml_pastas_entrega; v_outra public.xml_pastas_entrega; v_entregue boolean; v_quem public.perfis; v_nome_de_quem text;
  v_codigo text := normalize(btrim(p_codigo), nfc); v_apelido text := normalize(btrim(p_apelido), nfc); v_nome text := v_codigo || '-' || v_apelido;
begin
  if not v_admin and p_org is distinct from public.minha_org() then return 'sem_empresa'; end if;
  perform pg_advisory_xact_lock(hashtextextended('entrega:' || p_org::text, 0));
  perform 1 from public.organizacoes o where o.id = p_org and case when p_ie ~ '^[0-9]{14}$' then o.drive_rotas ? 'nfse_nacional' else o.drive_rotas ?| array['sefaz_pb', 'nfse_nacional'] end;
  if not found then return 'sem_empresa'; end if;
  select p.* into v_pasta from public.xml_pastas_entrega p where p.org_id = p_org and p.ie = p_ie for update;
  if v_pasta.id is null and public.xml_pasta_pedidos(p_org, p_ie) = 0
     and not public.xml_pasta_no_cadastro(p_org, p_ie) then return 'sem_empresa'; end if;
  -- pelo CNPJ só a empresa sem inscrição: com ela, a NFS-e vai para a pasta da inscrição
  if v_pasta.id is null and p_ie ~ '^[0-9]{14}$' and (select r.ie <> p_ie or r.motivo <> 'sem_pasta' from public.xml_pasta_da_nfse(p_org, p_ie) r) then return 'sem_empresa'; end if;
  if coalesce(v_pasta.nome, '') is distinct from p_visto then return 'mudou'; end if;
  if v_nome = v_pasta.nome and v_codigo = v_pasta.codigo then return 'ok'; end if;
  if v_pasta.id is null then  -- a que nasceu pelo CNPJ desta empresa, se é a do código ou se a inscrição é a única
    select p.* into v_pasta from public.xml_empresas e join public.xml_pastas_entrega p on p.org_id = e.org_id and p.ie = e.cnpj and p.ie ~ '^[0-9]{14}$'
     where e.org_id = p_org and e.ie = p_ie and (lower(p.codigo) = lower(v_codigo)
       or (select count(*) from public.xml_empresas y where y.org_id = p_org and y.cnpj = e.cnpj) = 1) for update of p;
  end if;

  -- a empresa que saiu do cadastro sem entrega nem pedido não segura o código nem o nome
  delete from public.xml_pastas_entrega p where p.org_id = p_org and p.ie <> p_ie and (lower(p.codigo) = lower(v_codigo) or lower(p.nome) = lower(v_nome))
     and not exists (select 1 from public.xml_pasta_meses m where m.pasta_id = p.id)
     and p.id is distinct from v_pasta.id and not public.xml_pasta_no_cadastro(p_org, p.ie) and public.xml_pasta_pedidos(p_org, p.ie) = 0;
  select p.* into v_outra from public.xml_pastas_entrega p where p.org_id = p_org and p.ie <> p_ie and p.id is distinct from v_pasta.id and lower(p.codigo) = lower(v_codigo) for update;
  if v_outra.id is not null then
    if not v_admin or v_pasta.id is not null or public.xml_pasta_pedidos(p_org, v_outra.ie) > 0
       or public.xml_pasta_no_cadastro(p_org, v_outra.ie) then return 'codigo_repetido'; end if;
    if not coalesce(p_assumir, false) then return 'codigo_de_removida'; end if;
    v_pasta := v_outra;
  end if;
  v_entregue := exists (select 1 from public.xml_pasta_meses m where m.pasta_id = v_pasta.id);
  if v_entregue and not v_admin and (v_nome, v_codigo) is distinct from (v_pasta.nome, v_pasta.codigo) then return 'so_lotivisse'; end if;
  -- sem pasta, o robô para antes de qualquer efeito: a primeira confirmação não precisa esperar por ele
  if v_pasta.id is not null and exists (select 1 from public.xml_publicadores r where r.org_id = p_org and r.ate > clock_timestamp()) then return 'ocupado'; end if;
  if exists (select 1 from public.xml_pastas_entrega p where p.org_id = p_org and p.id is distinct from v_pasta.id and lower(p.nome) = lower(v_nome)) then
    return 'nome_repetido';
  end if;
  if exists (select 1 from public.xml_pastas_entrega p where p.org_id = p_org and p.id is distinct from v_pasta.id and p.renomear_de <> ''
                and (lower(p.renomear_de) = lower(v_nome) or starts_with(lower(p.renomear_de), lower(v_codigo) || '-'))) then return 'aguarda_renomear'; end if;

  select q.* into v_quem from public.perfis q where q.id = auth.uid();
  -- o escritório vê este nome: quem é da LotiVisse e não tem nome no perfil não expõe o e-mail
  v_nome_de_quem := coalesce(nullif(v_quem.nome, ''), case when v_admin then 'LotiVisse' else v_quem.email end, '');
  if v_pasta.id is null then
    insert into public.xml_pastas_entrega (org_id, ie, codigo, apelido, confirmada_por, confirmada_nome, nfse_cnpj)
    values (p_org, p_ie, v_codigo, v_apelido, v_quem.id, v_nome_de_quem, substring(p_ie from '^[0-9]{14}$'));
    return 'ok';
  end if;
  update public.xml_pastas_entrega p set ie = p_ie, codigo = v_codigo, apelido = v_apelido, confirmada_por = v_quem.id,
         confirmada_nome = v_nome_de_quem, confirmada_em = clock_timestamp(),
         -- o nome que a pasta tem hoje no Drive, se não é o novo
         renomear_de = case when v_entregue and coalesce(nullif(p.renomear_de, ''), p.nome) <> v_nome then coalesce(nullif(p.renomear_de, ''), p.nome) else '' end
   where p.id = v_pasta.id;
  -- as pastas já criadas continuam as mesmas, pelo identificador
  update public.xml_pastas_drive d set caminho = 'Empresas/' || v_nome || substr(d.caminho, length('Empresas/' || v_pasta.nome) + 1)
   where d.org_id = p_org and starts_with(d.caminho || '/', 'Empresas/' || v_pasta.nome || '/');
  update public.xml_pastas_drive d set caminho = 'Consulta NFS-e/' || v_nome || substr(d.caminho, length('Consulta NFS-e/' || v_pasta.nome) + 1)
   where d.org_id = p_org and starts_with(d.caminho || '/', 'Consulta NFS-e/' || v_pasta.nome || '/');
  return 'ok';
exception when check_violation or not_null_violation then return 'invalido';
end $$;

-- A NFS-e foi ligada à inscrição errada: depois de corrigir o código no cadastro, a LotiVisse desfaz a ligação, e a próxima entrega vai para a
-- pasta certa. O que já foi entregue não é movido. Devolve 'ok', 'sem_ligacao', 'mesmo_lugar' (o cadastro ainda aponta para esta pasta) ou
-- 'ocupado' (o robô está com a pasta, ou há mudança da NFS-e pela metade nela: terminaria na pasta errada).
create or replace function public.xml_pasta_desligar_nfse(p_org uuid, p_cnpj text) returns text
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_pasta public.xml_pastas_entrega; v_destino uuid;
begin
  if not public.sou_admin() then raise exception 'Só a LotiVisse desfaz a ligação da NFS-e.' using errcode = '42501'; end if;
  perform pg_advisory_xact_lock(hashtextextended('entrega:' || p_org::text, 0));
  select p.* into v_pasta from public.xml_pastas_entrega p where p.org_id = p_org and p.nfse_cnpj = p_cnpj and p.ie <> p_cnpj for update;
  if v_pasta.id is null then return 'sem_ligacao'; end if;
  if exists (select 1 from public.xml_publicadores r where r.org_id = p_org and r.ate > clock_timestamp())
     or exists (select 1 from public.xml_publicacoes a where a.pasta_id = v_pasta.id and extract(day from a.competencia) in (2, 3) and a.estado in ('criar', 'retirar')) then
    return 'ocupado';
  end if;
  update public.xml_pastas_entrega p set nfse_cnpj = null where p.id = v_pasta.id;
  select r.pasta into v_destino from public.xml_pasta_da_nfse(p_org, p_cnpj) r;
  if v_destino = v_pasta.id then
    update public.xml_pastas_entrega p set nfse_cnpj = p_cnpj where p.id = v_pasta.id;
    return 'mesmo_lugar';
  end if;
  return 'ok';
end $$;

do $$
declare f regprocedure;
begin
  for f in select p.oid::regprocedure from pg_catalog.pg_proc p where p.pronamespace = 'public'::regnamespace
            and p.proname in ('xml_pasta_da_nfse', 'xml_pasta_no_cadastro', 'xml_entrega_servicos', 'xml_entrega_fechar', 'xml_pasta_pedidos', 'xml_pasta_decidir',
              'xml_entrega_esperados', 'xml_pastas_portal', 'xml_pastas_nfse_portal', 'xml_pasta_nomear', 'xml_pasta_desligar_nfse') loop
    execute format('revoke all on function %s from public, anon, authenticated, service_role', f);
    if f::text ~ 'xml_pasta_decidir|xml_entrega_esperados' then
      execute format('grant execute on function %s to service_role', f);
    elsif f::text ~ 'xml_pastas_portal|xml_pastas_nfse_portal|xml_pasta_nomear|xml_pasta_desligar_nfse' then
      execute format('grant execute on function %s to authenticated', f);
    end if;
  end loop;
end $$;

notify pgrst, 'reload schema';
commit;
