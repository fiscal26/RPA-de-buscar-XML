-- Spec 03, passo 2: a pasta que o escritório vê no Drive (código-apelido / MMAAAA), o que está nela e o que vai mudar.
-- O robô decide (robo/selecao.py); o banco guarda a decisão antes do primeiro efeito no Drive e recusa a que repetiria ou
-- perderia uma nota. Só vale para escritório com a rota nova, que ainda não pode ser ligada: nada muda para ninguém.
-- O arquivo já esteve no Drive alguma vez: pedido de novo e cancelado, ele continua sendo do escritório.
alter table public.xml_entregas add column if not exists ja_entregue boolean not null default false;

create table if not exists public.xml_pastas_entrega (
  id        uuid primary key default gen_random_uuid(),
  org_id    uuid not null references public.organizacoes(id) on delete cascade,
  ie        text not null check (ie ~ '^[0-9]{9}$'),  -- identidade: empresa apagada e recriada reencontra a pasta
  codigo    text not null,                            -- na Domínio; 0007 e 7 são códigos diferentes
  apelido   text not null,                            -- na Domínio; não acompanha a razão social (D08)
  nome      text generated always as (codigo || '-' || apelido) stored,
  criado_em timestamptz not null default now(),
  unique (org_id, ie),
  check (length(codigo) between 1 and 20 and length(apelido) between 1 and 60),
  -- o que o Windows recusa em nome de pasta, espaço nas pontas e ponto no fim
  check (codigo || apelido !~ '[<>:"/\\|?*[:cntrl:]]' and codigo = btrim(codigo) and apelido = btrim(apelido) and apelido !~ '\.$'),
  check (codigo is nfc normalized and apelido is nfc normalized)
);
-- Código repetido é erro de cadastro (PO-78-35): a segunda empresa não ganha pasta até alguém corrigir (V05)
create unique index if not exists xml_pastas_entrega_codigo_idx on public.xml_pastas_entrega (org_id, lower(codigo));
create unique index if not exists xml_pastas_entrega_nome_idx on public.xml_pastas_entrega (org_id, lower(nome));

create table if not exists public.xml_pasta_meses (
  pasta_id    uuid not null references public.xml_pastas_entrega(id) on delete cascade,
  competencia date not null check (extract(day from competencia) = 1 or (extract(month from competencia) = 12 and extract(day from competencia) = 31)),  -- 31/12: o Dossiê MEI do ano
  versao      integer not null default 0,           -- decisão calculada sobre uma versão velha é recusada
  ausentes    jsonb not null default '{}'::jsonb,   -- por serviço: notas já entregues que não vieram no último lote
  avisos      jsonb not null default '{}'::jsonb,   -- por serviço: arquivos do último lote que não abriram ou não entraram inteiros
  primary key (pasta_id, competencia)
);

-- Um arquivo da pasta. Uma linha por conteúdo: a troca é uma linha nova que substitui a anterior.
create table if not exists public.xml_publicacoes (
  id            uuid primary key default gen_random_uuid(),
  ordem         bigint generated always as identity,  -- ordem de chegada
  pasta_id      uuid not null,
  competencia   date not null,
  subpasta      text not null default '',                          -- dentro da competência, como "Conferir XML"
  nome          text not null check (nome <> '' and nome !~ '[<>:"/\\|?*[:cntrl:]]'),
  servico       text not null check (servico <> ''),
  origem        text not null check (origem ~ '^[0-9a-f]{64}$'),  -- sha256 do arquivo do fisco no acervo
  caminho       text not null check (caminho <> ''),              -- onde ele está no acervo
  solto         boolean not null,                                 -- um XML tirado da origem, e não o arquivo inteiro
  md5           text not null check (md5 ~ '^[0-9a-f]{32}$'),     -- o que o Drive informa para conferir os bytes
  tamanho       bigint not null check (tamanho >= 0),
  itens         jsonb not null check (jsonb_typeof(itens) = 'array'),
  texto         text,                                             -- o conteúdo do aviso, que não está no acervo
  drive_id      text not null check (drive_id <> ''),             -- reservado antes de criar: repetir não cria outro
  substitui     uuid references public.xml_publicacoes(id),       -- mesmo arquivo do Drive, conteúdo novo
  estado        text not null default 'criar' check (estado in ('criar', 'publicada', 'retirar', 'retirada')),
  motivo        text not null default '',
  criado_em     timestamptz not null default now(),
  publicada_em  timestamptz,
  retirada_em   timestamptz,
  check (estado = 'retirada' or jsonb_array_length(itens) > 0),    -- a lista de notas só serve enquanto está na pasta
  constraint xml_publicacoes_subpasta_check check (subpasta = '' or subpasta ~ '^[^<>:"/\\|?*[:cntrl:][:space:].][^<>:"/\\|?*[:cntrl:]]*(/[^<>:"/\\|?*[:cntrl:][:space:].][^<>:"/\\|?*[:cntrl:]]*)*$'),
  foreign key (pasta_id, competencia) references public.xml_pasta_meses (pasta_id, competencia) on delete cascade
);
create unique index if not exists xml_publicacoes_nome_idx on public.xml_publicacoes (pasta_id, competencia, lower(subpasta), lower(nome))
  where estado in ('criar', 'publicada');
create unique index if not exists xml_publicacoes_drive_vivo_idx on public.xml_publicacoes (drive_id) where estado in ('criar', 'publicada');
create index if not exists xml_publicacoes_drive_idx on public.xml_publicacoes (drive_id);
create index if not exists xml_publicacoes_mes_idx on public.xml_publicacoes (pasta_id, competencia);
create index if not exists xml_publicacoes_substitui_idx on public.xml_publicacoes (substitui);
create index if not exists xml_publicacoes_pendentes_idx on public.xml_publicacoes (pasta_id, competencia)
  where estado in ('criar', 'retirar');

-- As pastas criadas no Drive, pelo identificador: uma queda não cria a segunda, e renomear lá não a perde de vista
create table if not exists public.xml_pastas_drive (
  org_id   uuid not null references public.organizacoes(id) on delete cascade,
  caminho  text not null check (caminho <> ''),  -- a partir da pasta do escritório ("."): Empresas/7-Padaria/112026
  drive_id text not null check (drive_id <> ''),
  primary key (org_id, caminho)
);

-- A mesma nota em duas versões (PO-78-33): a que estava na pasta fica, até a LotiVisse dizer qual vale
create table if not exists public.xml_pasta_conferencias (
  pasta_id    uuid not null,
  competencia date not null,
  item        text not null,
  versoes     jsonb not null check (jsonb_typeof(versoes) = 'array' and jsonb_array_length(versoes) > 1),
  vale        text,                                   -- a versão escolhida, das que estão em versoes
  aplicada    boolean not null default false,         -- a pasta já foi recalculada com a escolha
  criado_em   timestamptz not null default now(),
  primary key (pasta_id, competencia, item),
  foreign key (pasta_id, competencia) references public.xml_pasta_meses (pasta_id, competencia) on delete cascade
);

-- Um publicador por escritório. O prazo é maior que o do envio de um arquivo e se renova a cada pergunta ao banco.
create table if not exists public.xml_publicadores (
  org_id  uuid primary key references public.organizacoes(id) on delete cascade,
  reserva uuid not null,
  ate     timestamptz not null
);

-- Só as funções abaixo leem e escrevem. O portal ganha a leitura dele junto com as telas.
do $$
declare t text;
begin
  foreach t in array array['xml_pastas_entrega', 'xml_pasta_meses', 'xml_publicacoes', 'xml_pasta_conferencias', 'xml_pastas_drive', 'xml_publicadores'] loop
    execute format('alter table public.%I enable row level security', t);
    execute format('revoke all on public.%I from public, anon, authenticated, service_role', t);
  end loop;
end $$;

-- Interna: entra na mesma fila das entregas do escritório e confere, com ele travado, se está ativo e com a rota aberta.
create or replace function public.xml_publicador_abrir(p_org uuid) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  perform pg_advisory_xact_lock(hashtextextended('entrega:' || p_org::text, 0));
  perform 1 from public.organizacoes o where o.id = p_org and o.ativo and o.drive_rotas->>'sefaz_pb' = 'nova' for share;
  return found;
end $$;

-- Interna: a reserva ainda é desta execução. Renova o prazo.
create or replace function public.xml_publicador_travar(p_org uuid, p_reserva uuid) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if not public.xml_publicador_abrir(p_org) then return false; end if;
  update public.xml_publicadores p set ate = clock_timestamp() + interval '15 minutes'
   where p.org_id = p_org and p.reserva = p_reserva and p.ate > clock_timestamp();
  return found;
end $$;

create or replace function public.xml_publicador_reservar(p_org uuid) returns uuid
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_reserva uuid;
begin
  if not public.xml_publicador_abrir(p_org) then return null; end if;
  insert into public.xml_publicadores as p (org_id, reserva, ate)
  values (p_org, gen_random_uuid(), clock_timestamp() + interval '15 minutes')
  on conflict (org_id) do update set reserva = excluded.reserva, ate = excluded.ate where p.ate <= clock_timestamp()
  returning p.reserva into v_reserva;
  return v_reserva;
end $$;

create or replace function public.xml_publicador_soltar(p_org uuid, p_reserva uuid) returns void
language sql security definer set search_path = pg_catalog, pg_temp as $$
  delete from public.xml_publicadores p where p.org_id = p_org and p.reserva = p_reserva;
$$;

-- Pastas com mudança começada e não terminada, para retomar depois de uma queda, de um cancelamento ou da reativação, e
-- pastas em que a LotiVisse escolheu a versão que vale.
create or replace function public.xml_pastas_pendentes() returns table (org_id uuid, ie text, competencia date)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select distinct p.org_id, p.ie, a.competencia
    from (select b.pasta_id, b.competencia from public.xml_publicacoes b where b.estado in ('criar', 'retirar')
          union all select c.pasta_id, c.competencia from public.xml_pasta_conferencias c where c.vale is not null and not c.aplicada) a
    join public.xml_pastas_entrega p on p.id = a.pasta_id
    join public.organizacoes o on o.id = p.org_id and o.ativo and o.drive_rotas->>'sefaz_pb' = 'nova' order by 1, 2, 3;
$$;

-- Como a pasta está. "ja_refeitos": a entrega esperou uma suspensão, e um pedido mais novo do mesmo mês já trouxe estes serviços. Nulo: reserva perdida. {"bloqueio": "sem_pasta"}: falta o código e o apelido confirmados.
drop function if exists public.xml_pasta_ler(uuid, uuid, text, date);
create or replace function public.xml_pasta_ler(p_org uuid, p_reserva uuid, p_ie text, p_competencia date, p_tarefa uuid default null) returns jsonb
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_pasta public.xml_pastas_entrega;
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return null; end if;
  select p.* into v_pasta from public.xml_pastas_entrega p where p.org_id = p_org and p.ie = p_ie;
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
      where d.org_id = p_org and (d.caminho in ('.', 'Empresas') or starts_with(d.caminho || '/', 'Empresas/' || v_pasta.nome || '/'))), '{}'::jsonb));
end $$;

-- Identificador de uma pasta no Drive. Grava p_novo se não há nenhum, ou se o que há é p_antigo (apagada pelo escritório).
-- Devolve o que vale: quem perdeu a disputa usa a pasta do outro. Nulo: reserva perdida.
create or replace function public.xml_pasta_drive(p_org uuid, p_reserva uuid, p_caminho text, p_novo text, p_antigo text default null)
returns text language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_id text;
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return null; end if;
  insert into public.xml_pastas_drive as d (org_id, caminho, drive_id) values (p_org, p_caminho, p_novo)
  on conflict (org_id, caminho) do update set drive_id = case when d.drive_id = p_antigo then excluded.drive_id else d.drive_id end
  returning d.drive_id into v_id;
  return v_id;
end $$;

-- Grava a decisão antes de qualquer efeito no Drive. p_arquivos é a pasta inteira como deve ficar: {"id"} para o que
-- continua, os campos do arquivo para o que entra. O que ficou de fora será retirado, depois que os novos estiverem lá.
-- Sem tarefa (p_tarefa nulo) só vale para recalcular a pasta depois que a LotiVisse escolheu uma versão.
-- Falso: reserva ou tarefa perdida, decisão feita sobre versão velha ou mudança anterior ainda não terminada.
create or replace function public.xml_pasta_decidir(p_org uuid, p_reserva uuid, p_tarefa uuid, p_tentativa uuid, p_pasta uuid,
  p_competencia date, p_versao integer, p_arquivos jsonb, p_conferencias jsonb default '{}'::jsonb, p_ausentes jsonb default '{}'::jsonb,
  p_sem_original jsonb default '[]'::jsonb,  -- arquivos que o escritório apagou e cujo original não existe mais: não há como devolver as notas
  p_avisos jsonb default '{}'::jsonb)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
  v_tarefa public.xml_tarefas; v_antes text[]; v_depois text[]; v_ficam uuid[];
  c_nota constant text := '^(nota|evento|xml):';  -- não sai da pasta. Aviso resolvido e lote derivado saem
begin
  if jsonb_typeof(p_arquivos) is distinct from 'array' or jsonb_typeof(p_conferencias) is distinct from 'object'
     or jsonb_typeof(p_ausentes) is distinct from 'object' or jsonb_typeof(p_sem_original) is distinct from 'array'
     or jsonb_typeof(p_avisos) is distinct from 'object' then
    raise exception 'Decisão da pasta inválida.' using errcode = '22023';
  end if;
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  if p_tarefa is null then
    perform 1 from public.xml_pasta_conferencias c
      where c.pasta_id = p_pasta and c.competencia = p_competencia and c.vale is not null and not c.aplicada;
    if not found then return false; end if;
  else
    v_tarefa := public.xml_entrega_travar(p_tarefa, p_tentativa);
    if v_tarefa.id is null or v_tarefa.org_id <> p_org or v_tarefa.status <> 'entregando' then return false; end if;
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
  select coalesce(array_agg(i->>'id'), '{}') into v_antes from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) i
   where a.pasta_id = p_pasta and a.competencia = p_competencia and a.estado = 'publicada' and i->>'id' ~ c_nota and not p_sem_original ? a.id::text;

  update public.xml_publicacoes a set estado = 'retirar'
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
                  where a.id = p_id and p.org_id = p_org and (a.estado = 'criar' or (a.estado = 'retirar' and not exists (
                    select 1 from public.xml_publicacoes b where b.pasta_id = a.pasta_id and b.competencia = a.competencia
                       and b.estado = 'criar'))));
end $$;

-- O Drive informou estes bytes para o arquivo. Repetir depois de perder a resposta devolve o mesmo resultado.
create or replace function public.xml_publicacao_confirmar(p_org uuid, p_reserva uuid, p_id uuid, p_md5 text) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_arquivo public.xml_publicacoes;
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  select a.* into v_arquivo from public.xml_publicacoes a join public.xml_pastas_entrega p on p.id = a.pasta_id
   where a.id = p_id and p.org_id = p_org;
  if v_arquivo.id is null or v_arquivo.estado not in ('criar', 'publicada') or v_arquivo.md5 is distinct from p_md5 then return false; end if;
  update public.xml_publicacoes a set estado = 'publicada', publicada_em = clock_timestamp(), motivo = ''
   where a.id = p_id and a.estado = 'criar';
  update public.xml_publicacoes a set estado = 'retirada', retirada_em = clock_timestamp(), motivo = 'substituida', itens = '[]'
   where a.id = v_arquivo.substitui and a.estado = 'retirar';
  return true;
end $$;

-- O escritório alterou, moveu ou apagou o arquivo antes de a versão nova ser confirmada: o dele fica como está e a nova entra
-- em um arquivo próprio. Vale para o que seria atualizado e para o que o robô acabou de criar.
create or replace function public.xml_publicacao_separar(p_org uuid, p_reserva uuid, p_id uuid, p_drive_id text, p_motivo text)
returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_arquivo public.xml_publicacoes;
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  select a.* into v_arquivo from public.xml_publicacoes a join public.xml_pastas_entrega p on p.id = a.pasta_id
   where a.id = p_id and p.org_id = p_org and a.estado = 'criar';
  if v_arquivo.id is null then return false; end if;
  if v_arquivo.drive_id = p_drive_id and v_arquivo.substitui is null then return true; end if;  -- resposta anterior perdida
  if exists (select 1 from public.xml_publicacoes a where a.drive_id = p_drive_id) then
    raise exception 'O identificador do Drive já é de outro arquivo.' using errcode = '23514';
  end if;
  update public.xml_publicacoes a set drive_id = p_drive_id, substitui = null where a.id = p_id;
  update public.xml_publicacoes a set estado = 'retirada', retirada_em = clock_timestamp(), motivo = p_motivo, itens = '[]'
   where a.id = v_arquivo.substitui and a.estado = 'retirar';
  return true;
end $$;

-- p_motivo vazio: foi para a lixeira. Preenchido: não é mais nosso (alterado, movido ou apagado pelo escritório) e ficou lá.
create or replace function public.xml_publicacao_retirada(p_org uuid, p_reserva uuid, p_id uuid, p_motivo text default '') returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if not public.xml_publicacao_autorizar(p_org, p_reserva, p_id) then
    return exists (select 1 from public.xml_publicacoes a join public.xml_pastas_entrega p on p.id = a.pasta_id
                    where a.id = p_id and p.org_id = p_org and a.estado = 'retirada');  -- resposta anterior perdida
  end if;
  update public.xml_publicacoes a set estado = 'retirada', retirada_em = clock_timestamp(), motivo = coalesce(p_motivo, ''), itens = '[]'
   where a.id = p_id and a.estado = 'retirar';
  return found;
end $$;

-- A LotiVisse conferiu as versões da nota e disse qual vale. A pasta é recalculada na passada seguinte do robô.
create or replace function public.xml_pasta_escolher_versao(p_pasta uuid, p_competencia date, p_item text, p_versao text) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_org uuid;
begin
  if not public.sou_admin() then raise exception 'Só a LotiVisse escolhe a versão que vale.' using errcode = '42501'; end if;
  select p.org_id into v_org from public.xml_pastas_entrega p where p.id = p_pasta;
  perform pg_advisory_xact_lock(hashtextextended('entrega:' || v_org::text, 0));
  -- A versão da pasta muda antes: a decisão que estiver sendo calculada agora ainda não conhece a escolha. Nesta ordem,
  -- igual à da exclusão do escritório, não há espera cruzada com ela.
  update public.xml_pasta_meses m set versao = m.versao + 1 where m.pasta_id = p_pasta and m.competencia = p_competencia
     and exists (select 1 from public.xml_pasta_conferencias c where c.pasta_id = p_pasta and c.competencia = p_competencia
                    and c.item = p_item and c.versoes @> jsonb_build_array(jsonb_build_object('versao', p_versao)));
  if not found then return false; end if;
  update public.xml_pasta_conferencias c set vale = p_versao, aplicada = false
   where c.pasta_id = p_pasta and c.competencia = p_competencia and c.item = p_item;
  return true;
end $$;

do $$
declare f regprocedure;
begin
  for f in select p.oid::regprocedure from pg_catalog.pg_proc p where p.pronamespace = 'public'::regnamespace
            and p.proname in ('xml_publicador_abrir', 'xml_publicador_travar', 'xml_publicador_reservar', 'xml_publicador_soltar',
              'xml_pastas_pendentes', 'xml_pasta_ler', 'xml_pasta_decidir', 'xml_publicacao_autorizar', 'xml_publicacao_confirmar',
              'xml_publicacao_separar', 'xml_publicacao_retirada', 'xml_pasta_drive', 'xml_pasta_escolher_versao') loop
    execute format('revoke all on function %s from public, anon, authenticated, service_role', f);
    if f::text !~ 'xml_publicador_(abrir|travar)' then
      execute format('grant execute on function %s to %I', f, case when f::text ~ 'escolher_versao' then 'authenticated' else 'service_role' end);
    end if;
  end loop;
end $$;
