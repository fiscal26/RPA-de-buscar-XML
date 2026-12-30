-- PO-78-47: procurar na SEFAZ uma nota que não consta no acervo. NF-e emitidas e NFC-e pela série e o número; recebidas, só pela chave.
begin;

do $$ begin
  if to_regprocedure('public.xml_monitor_entrega(uuid,text,text)') is null then
    raise exception 'Rode antes a migração 20261231160000_monitores_portal.sql.';
  end if;
end $$;

-- Não apagar linhas: é por elas que o robô sabe que a nota foi procurada pelo número, e que ela não serve de começo nem de fim da numeração da série.
create table if not exists public.xml_monitor_buscas (
  id           uuid primary key default gen_random_uuid(),
  org_id       uuid not null references public.organizacoes(id) on delete cascade,
  origem       text not null check (origem in ('nfe_recebidas', 'nfe_emitidas', 'nfce_monitor')),
  cnpj         text not null check (cnpj ~ '^[0-9]{14}$'),
  serie        text check (serie ~ '^[0-9]{3}$'),
  numero       integer check (numero between 1 and 999999999),
  chave        text check (chave ~ '^[0-9]{44}$'),
  pedida_em    timestamptz not null default clock_timestamp(),
  pedida_por   uuid references public.perfis(id) on delete set null,
  pedida_nome  text not null default '',
  tentativas   integer not null default 0,   -- vezes em que a SEFAZ não respondeu sobre esta nota
  encerrada_em timestamptz,
  desfecho     text not null default '' check (desfecho in ('', 'nao_existe', 'sem_chave', 'prazo', 'sem_acesso', 'cancelada', 'denegada', 'recusada', 'ilegivel', 'sem_resposta', 'parou')),
  motivo       text not null default '',     -- o que a SEFAZ escreveu, para a LotiVisse conferir
  check ((encerrada_em is null) = (desfecho = '')),
  check (case when origem = 'nfe_recebidas' then chave is not null and serie is null and numero is null
              else chave is null and serie is not null and numero is not null end)
);
create unique index if not exists xml_monitor_buscas_aberta_idx on public.xml_monitor_buscas (org_id, origem, cnpj, coalesce(chave, serie || numero::text)) where encerrada_em is null;
create index if not exists xml_monitor_buscas_empresa_idx on public.xml_monitor_buscas (org_id, origem, cnpj, pedida_em desc);
alter table public.xml_monitor_buscas enable row level security;
revoke all on public.xml_monitor_buscas from public, anon, authenticated, service_role;
create index if not exists xml_nfce_notas_numero_idx on public.xml_nfce_notas (org_id, cnpj, serie, numero);
create index if not exists xml_nfe_emit_notas_numero_idx on public.xml_nfe_emit_notas (org_id, cnpj, serie, numero);

-- A chave da nota procurada, se ela já está no acervo da empresa. "Achada" não é gravado: é isto
create or replace function public.xml_monitor_busca_nota(p_org uuid, p_origem text, p_cnpj text, p_serie text, p_numero integer, p_chave text) returns text
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select case p_origem
    when 'nfe_recebidas' then (select v.chave from public.xml_nfe_notas_empresas v where v.org_id = p_org and v.cnpj = p_cnpj and v.chave = p_chave)
    when 'nfe_emitidas' then (select min(n.chave) from public.xml_nfe_emit_notas n where n.org_id = p_org and n.cnpj = p_cnpj and n.serie = p_serie and n.numero = p_numero)
    when 'nfce_monitor' then (select min(n.chave) from public.xml_nfce_notas n where n.org_id = p_org and n.cnpj = p_cnpj and n.serie = p_serie and n.numero = p_numero) end;
$$;

-- As notas procuradas que estão fora da faixa que o robô já percorreu na série. Contadas como as outras, a nº 5 faria a busca para trás parar antes
-- da hora, e a nº 2.600 faria o robô pular tudo o que vem antes dela. Quando a numeração chega na nota, ela sai daqui sozinha
create or replace function public.xml_monitor_avulsas(p_org uuid, p_origem text, p_cnpj text) returns table (serie text, numero integer)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with faixas as (
    select s.serie, coalesce(s.menor_consultado, substr(s.chave_referencia, 26, 9)::integer) as de, s.maior_numero as ate
      from public.xml_nfce_series s join public.xml_nfce_monitor m on m.id = s.monitor_id where p_origem = 'nfce_monitor' and m.org_id = p_org and m.cnpj = p_cnpj
    union all
    select s.serie, coalesce(s.menor_consultado, substr(s.chave_referencia, 26, 9)::integer), s.maior_numero
      from public.xml_nfe_emit_series s join public.xml_nfe_emit_monitor m on m.id = s.monitor_id where p_origem = 'nfe_emitidas' and m.org_id = p_org and m.cnpj = p_cnpj)
  select distinct b.serie, b.numero from public.xml_monitor_buscas b
   where b.org_id = p_org and b.origem = p_origem and b.cnpj = p_cnpj and b.numero is not null
     and not exists (select 1 from faixas f where f.serie = b.serie and b.numero between f.de and f.ate)
     and public.xml_monitor_busca_nota(b.org_id, b.origem, b.cnpj, b.serie, b.numero, b.chave) is not null;
$$;

create or replace function public.xml_monitor_busca_espera(p_origem text) returns interval language sql immutable set search_path = pg_catalog, pg_temp as $$
  -- entre duas consultas da mesma empresa: a SEFAZ exige 1 hora nas recebidas; nas outras, a cota é de 150 a cada 15 minutos (PO-78-19)
  select case when p_origem = 'nfe_recebidas' then interval '61 minutes' else interval '15 minutes' end;
$$;

-- Devolve 'ok', 'ja_pedida', 'ja_consta', 'sem_empresa', 'suspenso', 'invalido', 'propria', 'sem_certificado', 'sem_referencia' ou 'limite'
create or replace function public.xml_monitor_buscar(p_org uuid, p_origem text, p_cnpj text, p_serie text default null, p_numero integer default null, p_chave text default null)
returns text language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_admin boolean := public.sou_admin(); v_tabela text; m record; v_quem public.perfis;
begin
  v_tabela := case p_origem when 'nfe_recebidas' then 'xml_nfe_monitor' when 'nfe_emitidas' then 'xml_nfe_emit_monitor' when 'nfce_monitor' then 'xml_nfce_monitor' end;
  if auth.uid() is null or v_tabela is null or not v_admin and p_org is distinct from public.minha_org() then return 'sem_empresa'; end if;
  perform 1 from public.organizacoes o where o.id = p_org and o.ativo for share;  -- a suspensão no mesmo instante vê a busca, ou a busca vê a suspensão
  if not found then return 'suspenso'; end if;
  execute format('select m.id, m.status, m.ultima_consulta from public.%I m where m.org_id = $1 and m.cnpj = $2 and m.ativo for update', v_tabela) into m using p_org, p_cnpj;
  if m.id is null then return 'sem_empresa'; end if;
  if p_origem = 'nfe_recebidas' then
    p_serie := null; p_numero := null;
    if p_chave is null or p_chave !~ '^[0-9]{44}$' or substr(p_chave, 21, 2) <> '55' then return 'invalido'; end if;
    if substr(p_chave, 7, 14) = p_cnpj then return 'propria'; end if;  -- a SEFAZ não entrega ao emitente por este caminho
  else
    p_chave := null;
    if p_serie is null or p_serie !~ '^[0-9]{3}$' or p_numero is null or p_numero not between 1 and 999999999 then return 'invalido'; end if;
  end if;
  if public.xml_monitor_busca_nota(p_org, p_origem, p_cnpj, p_serie, p_numero, p_chave) is not null then return 'ja_consta'; end if;
  if not exists (select 1 from public.xml_nfse_certificados c where c.org_id = p_org and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(p_cnpj, 8)
                    and (c.validade is null or c.validade > now())) then return 'sem_certificado'; end if;
  if p_origem = 'nfce_monitor' and not exists (select 1 from public.xml_nfce_series s where s.monitor_id = m.id)
     or p_origem = 'nfe_emitidas' and not exists (select 1 from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa) then return 'sem_referencia'; end if;
  if (select count(*) from public.xml_monitor_buscas b where b.org_id = p_org and b.origem = p_origem and b.cnpj = p_cnpj and b.pedida_em > clock_timestamp() - interval '24 hours') >= 20 then
    return case when exists (select 1 from public.xml_monitor_buscas b where b.org_id = p_org and b.origem = p_origem and b.cnpj = p_cnpj and b.encerrada_em is null
                               and coalesce(b.chave, b.serie || b.numero::text) = coalesce(p_chave, p_serie || p_numero::text)) then 'ja_pedida' else 'limite' end;
  end if;
  select q.* into v_quem from public.perfis q where q.id = auth.uid();
  insert into public.xml_monitor_buscas (org_id, origem, cnpj, serie, numero, chave, pedida_por, pedida_nome)
  values (p_org, p_origem, p_cnpj, p_serie, p_numero, p_chave, v_quem.id, coalesce(nullif(v_quem.nome, ''), case when v_admin then 'LotiVisse' else 'usuário do escritório' end))
  on conflict do nothing;
  if not found then return 'ja_pedida'; end if;
  -- Em erro, o monitor espera o que a SEFAZ pediu; em consulta, o gatilho abaixo cuida. Nunca atrasa o que já estava marcado
  execute format($q$update public.%I m set proxima_consulta = least(m.proxima_consulta, greatest(now(), coalesce(m.ultima_consulta + $2, now()))),
                        status = case when m.status in ('certificado', 'referencia') then 'fila' else m.status end
                  where m.id = $1 and m.status not in ('processando', 'erro')$q$, v_tabela) using m.id, public.xml_monitor_busca_espera(p_origem);
  return 'ok';
end $$;

-- A busca pedida enquanto o robô já consultava a empresa não espera o dia seguinte. Só ela: a que a SEFAZ não respondeu volta na consulta normal, senão
-- a mesma pergunta se repetiria sem parar. E só se o robô não pediu espera, que é o limite de consultas da SEFAZ
create or replace function public.xml_monitor_busca_adiantar() returns trigger
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if new.proxima_consulta = public.xml_nfe_proxima(new.org_id, now())
     and exists (select 1 from public.xml_monitor_buscas b where b.org_id = new.org_id and b.origem = tg_argv[0] and b.cnpj = new.cnpj and b.encerrada_em is null
                    and b.pedida_em > old.iniciado_em and public.xml_monitor_busca_nota(b.org_id, b.origem, b.cnpj, b.serie, b.numero, b.chave) is null) then
    new.proxima_consulta := least(new.proxima_consulta, now() + public.xml_monitor_busca_espera(tg_argv[0]));
  end if;
  return new;
end $$;

-- Escritório suspenso ou empresa fora do monitor: a busca para e só volta com pedido novo (PO-78-38)
create or replace function public.xml_monitor_buscas_parar() returns trigger
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if tg_table_name = 'organizacoes' then
    update public.xml_monitor_buscas b set encerrada_em = clock_timestamp(), desfecho = 'parou' where b.org_id = new.id and b.encerrada_em is null;
  else
    update public.xml_monitor_buscas b set encerrada_em = clock_timestamp(), desfecho = 'parou'
     where b.org_id = old.org_id and b.origem = tg_argv[0] and b.cnpj = old.cnpj and b.encerrada_em is null;
  end if;
  return null;
end $$;
drop trigger if exists xml_monitor_buscas_parar on public.organizacoes;
create trigger xml_monitor_buscas_parar after update of ativo on public.organizacoes for each row when (old.ativo and not new.ativo) execute function public.xml_monitor_buscas_parar();
do $$
declare t record;
begin
  for t in select * from (values ('xml_nfe_monitor', 'nfe_recebidas'), ('xml_nfe_emit_monitor', 'nfe_emitidas'), ('xml_nfce_monitor', 'nfce_monitor')) x(tabela, origem) loop
    execute format('drop trigger if exists xml_monitor_busca_adiantar on public.%I', t.tabela);
    execute format('create trigger xml_monitor_busca_adiantar before update of status on public.%I for each row when (old.status = ''processando'' and new.status = ''ok'')
                      execute function public.xml_monitor_busca_adiantar(%L)', t.tabela, t.origem);
    execute format('drop trigger if exists xml_monitor_buscas_parar on public.%I', t.tabela);
    execute format('create trigger xml_monitor_buscas_parar after update of ativo on public.%I for each row when (old.ativo and not new.ativo)
                      execute function public.xml_monitor_buscas_parar(%L)', t.tabela, t.origem);
    execute format('drop trigger if exists xml_monitor_buscas_sair on public.%I', t.tabela);
    execute format('create trigger xml_monitor_buscas_sair after delete on public.%I for each row execute function public.xml_monitor_buscas_parar(%L)', t.tabela, t.origem);
  end loop;
end $$;

-- Para a tela da empresa: a nota procurada, em qualquer mês (`na_lista`: a tela lista a recebida só na empresa que a trouxe primeiro); quem mais do escritório tem a recebida; as últimas buscas; e as notas avulsas
create or replace function public.xml_monitor_procurar(p_org uuid, p_origem text, p_cnpj text, p_serie text default null, p_numero integer default null, p_chave text default null)
returns jsonb language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select jsonb_build_object(
    'notas', coalesce((select jsonb_agg(to_jsonb(x) order by x.serie) from (
        select n.chave, n.serie, n.numero::text, n.emissao, n.situacao, true as na_lista from public.xml_nfce_notas n
         where p_origem = 'nfce_monitor' and n.org_id = p_org and n.cnpj = p_cnpj and n.numero = p_numero and (p_serie is null or n.serie = p_serie)
        union all
        select n.chave, n.serie, n.numero::text, n.emissao, n.situacao, true from public.xml_nfe_emit_notas n
         where p_origem = 'nfe_emitidas' and n.org_id = p_org and n.cnpj = p_cnpj and n.numero = p_numero and (p_serie is null or n.serie = p_serie)
        union all
        select n.chave, n.serie, n.numero, n.emissao, n.situacao, n.cnpj = p_cnpj from public.xml_nfe_notas_empresas v join public.xml_nfe_notas n on n.org_id = v.org_id and n.chave = v.chave
         where p_origem = 'nfe_recebidas' and v.org_id = p_org and v.cnpj = p_cnpj and v.chave = p_chave) x), '[]'::jsonb),
    'outras', coalesce((select jsonb_agg(m.nome order by m.nome) from public.xml_nfe_notas_empresas v join public.xml_nfe_monitor m on m.org_id = v.org_id and m.cnpj = v.cnpj
         where p_origem = 'nfe_recebidas' and v.org_id = p_org and v.cnpj <> p_cnpj and v.chave = p_chave), '[]'::jsonb),
    'avulsas', coalesce((select jsonb_agg(to_jsonb(a) order by a.serie, a.numero) from public.xml_monitor_avulsas(p_org, p_origem, p_cnpj) a), '[]'::jsonb),
    'buscas', coalesce((select jsonb_agg(jsonb_build_object('id', b.id, 'serie', b.serie, 'numero', b.numero, 'chave', b.chave, 'pedida_em', b.pedida_em, 'pedida_nome', b.pedida_nome,
                  'tentativas', b.tentativas, 'encerrada_em', b.encerrada_em, 'resultado', case when b.nota is not null then 'achada' else b.desfecho end, 'nota', b.nota,
                  'na_lista', p_origem <> 'nfe_recebidas' or exists (select 1 from public.xml_nfe_notas n where n.org_id = p_org and n.chave = b.nota and n.cnpj = p_cnpj),
                  'emissao', case p_origem when 'nfe_recebidas' then (select n.emissao from public.xml_nfe_notas n where n.org_id = p_org and n.chave = b.nota)
                                           when 'nfe_emitidas' then (select n.emissao from public.xml_nfe_emit_notas n where n.org_id = p_org and n.chave = b.nota)
                                           else (select n.emissao from public.xml_nfce_notas n where n.org_id = p_org and n.chave = b.nota) end) order by b.pedida_em desc)
         from (select k.*, public.xml_monitor_busca_nota(k.org_id, k.origem, k.cnpj, k.serie, k.numero, k.chave) as nota from public.xml_monitor_buscas k
                where k.org_id = p_org and k.origem = p_origem and k.cnpj = p_cnpj order by k.pedida_em desc limit 20) b), '[]'::jsonb))
   where public.sou_admin() or p_org = public.minha_org();
$$;

-- Interna: a empresa da consulta em andamento, só para a tentativa vigente e com o escritório ativo
create or replace function public.xml_monitor_busca_vigente(p_origem text, p_id uuid, p_tentativa uuid) returns table (org_id uuid, cnpj text)
language plpgsql stable security definer set search_path = pg_catalog, pg_temp as $$
begin
  return query execute format($q$select m.org_id, m.cnpj from public.%I m join public.organizacoes o on o.id = m.org_id and o.ativo
      where m.id = $1 and m.tentativa_id = $2 and m.ativo and m.status = 'processando' and m.iniciado_em > clock_timestamp() - interval '90 minutes'$q$,
    case p_origem when 'nfe_recebidas' then 'xml_nfe_monitor' when 'nfe_emitidas' then 'xml_nfe_emit_monitor' else 'xml_nfce_monitor' end) using p_id, p_tentativa;
end $$;

create or replace function public.xml_monitor_buscas_abertas(p_origem text, p_id uuid, p_tentativa uuid) returns jsonb
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select coalesce(jsonb_agg(jsonb_build_object('id', b.id, 'serie', b.serie, 'numero', b.numero, 'chave', b.chave) order by b.tentativas, b.pedida_em), '[]'::jsonb)
    from public.xml_monitor_busca_vigente(p_origem, p_id, p_tentativa) m
    join public.xml_monitor_buscas b on b.org_id = m.org_id and b.cnpj = m.cnpj and b.origem = p_origem and b.encerrada_em is null
   where public.xml_monitor_busca_nota(b.org_id, b.origem, b.cnpj, b.serie, b.numero, b.chave) is null;
$$;

-- O robô só diz o que não achou. 'inconclusiva': a SEFAZ não respondeu; depois da terceira vez, a busca acaba
create or replace function public.xml_monitor_buscas_responder(p_origem text, p_id uuid, p_tentativa uuid, p_respostas jsonb) returns integer
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_quantas integer;
begin
  update public.xml_monitor_buscas b set tentativas = b.tentativas + (r.desfecho = 'inconclusiva')::integer, motivo = left(coalesce(r.motivo, ''), 300),
         encerrada_em = case when r.desfecho <> 'inconclusiva' or b.tentativas >= 2 then clock_timestamp() end,
         desfecho = case when r.desfecho <> 'inconclusiva' then r.desfecho when b.tentativas >= 2 then 'sem_resposta' else '' end
    from public.xml_monitor_busca_vigente(p_origem, p_id, p_tentativa) m, jsonb_to_recordset(coalesce(p_respostas, '[]'::jsonb)) as r(id uuid, desfecho text, motivo text)
   where b.id = r.id and b.org_id = m.org_id and b.cnpj = m.cnpj and b.origem = p_origem and b.encerrada_em is null
     and r.desfecho in ('nao_existe', 'sem_chave', 'prazo', 'sem_acesso', 'cancelada', 'denegada', 'recusada', 'ilegivel', 'inconclusiva');
  get diagnostics v_quantas = row_count;
  return v_quantas;
end $$;

-- As duas filas por numeração, iguais às anteriores, sem as notas avulsas entre os números conhecidos e na conta do mês anterior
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
         mensagem = 'Sem certificado A1 vigente desta empresa ou da mesma raiz. Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8) and (c.validade is null or c.validade > now()));

  update public.xml_nfce_monitor m set status = 'referencia', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Informe uma NFC-e de cada série para o robô começar a busca.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfce_series s where s.monitor_id = m.id);

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfce_monitor m
     where m.ativo and m.status not in ('processando', 'certificado', 'referencia') and m.proxima_consulta <= now()
       and exists (select 1 from public.organizacoes o where o.id = m.org_id and o.ativo)
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfce_monitor set status = 'processando', iniciado_em = clock_timestamp(), robo = p_robo, tentativa_id = gen_random_uuid()
   where xml_nfce_monitor.id = any(v_ids);

  -- Selecionar antes de montar o JSON evita que as mesmas 200 falhas
  -- escondam o restante da fila. Cada empresa tem sua própria cota.
  update public.xml_nfce_notas a set oferta_em = x.iniciado_em
    from (select m.org_id, m.iniciado_em, fila.chave
            from public.xml_nfce_monitor m
            cross join lateral (
              select n.chave from public.xml_nfce_notas n
               where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada' and (n.reler or not n.pdf_sefaz or n.xml_importacao is null and m.xml_referencia is not null)
               order by n.oferta_em asc nulls first, n.reler desc, n.emissao asc nulls last, n.chave
               limit 30
            ) fila where m.id = any(v_ids)) x
   where a.org_id = x.org_id and a.chave = x.chave;

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.uf, m.cuf, m.danfe, m.reconsultar, m.xml_referencia, o.nome,
         c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('serie', s.serie, 'chave_referencia', s.chave_referencia,
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos, 'vagos_estado', s.vagos_estado,
                                     'mes_anterior', exists (select 1 from public.xml_nfce_notas h
                                       where h.org_id = m.org_id and h.cnpj = m.cnpj and h.serie = s.serie
                                         and h.numero <= substring(s.chave_referencia, 26, 9)::int
                                         and h.serie || h.numero::text <> all (av.lista)
                                         and substring(h.chave, 3, 4) < substring(s.chave_referencia, 3, 4)))
                                     order by s.serie)
                     from public.xml_nfce_series s where s.monitor_id = m.id), '[]'::jsonb),
         -- números já encontrados, por série: não são procurados de novo
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfce_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj
                        and n.serie || n.numero::text <> all (av.lista) group by n.serie) k), '{}'::jsonb),
         -- notas autorizadas que ainda esperam o PDF da SEFAZ (ou que o cliente pediu para ler de novo)
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie) order by d.reler desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.reler, n.emissao from public.xml_nfce_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada'
                              and (n.reler or not n.pdf_sefaz or n.xml_importacao is null and m.xml_referencia is not null)
                            and n.oferta_em = m.iniciado_em) d), '[]'::jsonb),
         -- Descobertas ainda sem situação confirmada têm prioridade, independentemente da competência.
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.recente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima,
                                  coalesce(coalesce(n.autorizacao, n.emissao) >= now() - interval '48 hours', false) as recente
                             from public.xml_nfce_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and coalesce(n.situacao_em, '-infinity') < coalesce(m.reconsultar_em, 'infinity')  -- já conferida neste pedido: não repete
                                             and coalesce(to_char(n.emissao at time zone 'America/Fortaleza', 'YYMM'), substring(n.chave, 3, 4))
                                             between to_char((now() at time zone 'America/Fortaleza') - interval '2 months', 'YYMM')
                                                 and to_char(now() at time zone 'America/Fortaleza', 'YYMM'))
                                            or (coalesce(n.autorizacao, n.emissao) >= now() - interval '48 hours'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours')
                                            -- a do mês anterior, mais uma vez: cancelamento depois das 48 horas
                                            or (coalesce(n.situacao_em, '-infinity') < (select public.xml_conferir_desde(now()))  -- calculada uma vez, não por nota
                                                and coalesce(to_char(n.emissao at time zone 'America/Fortaleza', 'YYMM'), substring(n.chave, 3, 4))
                                                  = to_char((now() at time zone 'America/Fortaleza') - interval '1 month', 'YYMM')))))
                            order by pendente desc, recente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfce_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8) and (c.validade is null or c.validade > now())
       order by (c.validade is not null) desc, (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
    cross join lateral (select coalesce(array_agg(a.serie || a.numero::text), '{}') as lista from public.xml_monitor_avulsas(m.org_id, 'nfce_monitor', m.cnpj) a) av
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
         mensagem = 'Sem certificado A1 vigente desta empresa ou da mesma raiz. Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8) and (c.validade is null or c.validade > now()));

  update public.xml_nfe_emit_monitor m set status = 'referencia', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Falta nota de referência: informe a chave (ou o XML) de uma NF-e emitida de cada série.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa);

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfe_emit_monitor m
     where m.ativo and m.status not in ('processando', 'certificado', 'referencia') and m.proxima_consulta <= now()
       and exists (select 1 from public.organizacoes o where o.id = m.org_id and o.ativo)
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfe_emit_monitor set status = 'processando', iniciado_em = clock_timestamp(), robo = p_robo,
         tentativa_id = gen_random_uuid()
   where xml_nfe_emit_monitor.id = any(v_ids);

  -- Selecionar antes de montar o JSON evita que as mesmas 200 falhas
  -- escondam o restante da fila. Cada empresa tem sua própria cota.
  update public.xml_nfe_emit_notas a set oferta_em = x.iniciado_em
    from (select m.org_id, m.iniciado_em, fila.chave
            from public.xml_nfe_emit_monitor m
            cross join lateral (
              select n.chave from public.xml_nfe_emit_notas n
               where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada' and not n.arquivos
               order by n.oferta_em asc nulls first, (n.xml is not null) desc, n.emissao asc nulls last, n.chave
               limit 30
            ) fila where m.id = any(v_ids)) x
   where a.org_id = x.org_id and a.chave = x.chave;

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.uf, m.cuf, m.baixar_xml, m.reconsultar, o.nome,
         c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('serie', s.serie, 'chave_referencia', s.chave_referencia,
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos, 'vagos_estado', s.vagos_estado,
                                     'mes_anterior', exists (select 1 from public.xml_nfe_emit_notas h
                                       where h.org_id = m.org_id and h.cnpj = m.cnpj and h.serie = s.serie
                                         and h.numero <= substring(s.chave_referencia, 26, 9)::int
                                         and h.serie || h.numero::text <> all (av.lista)
                                         and substring(h.chave, 3, 4) < substring(s.chave_referencia, 3, 4)))
                                     order by s.serie)
                     from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa), '[]'::jsonb),
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfe_emit_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj
                        and n.serie || n.numero::text <> all (av.lista) group by n.serie) k), '{}'::jsonb),
         -- autorizadas que ainda não estão na pasta, de qualquer data: o Meu Danfe busca a nota na Receita mesmo
         -- depois dos 180 dias da consulta completa da SEFAZ. Primeiro as com XML enviado pelo escritório.
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie, 'xml', d.xml)
                                    order by d.tem_xml desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.emissao, n.xml, n.xml is not null as tem_xml
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada' and not n.arquivos
                            and n.oferta_em = m.iniciado_em) d), '[]'::jsonb),
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.recente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima,
                                  coalesce(coalesce(n.autorizacao, n.emissao) >= now() - interval '48 hours', false) as recente
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and coalesce(n.situacao_em, '-infinity') < coalesce(m.reconsultar_em, 'infinity')  -- já conferida neste pedido: não repete
                                             and coalesce(to_char(n.emissao at time zone 'America/Fortaleza', 'YYMM'), substring(n.chave, 3, 4))
                                             between to_char((now() at time zone 'America/Fortaleza') - interval '2 months', 'YYMM')
                                                 and to_char(now() at time zone 'America/Fortaleza', 'YYMM'))
                                            or (coalesce(n.autorizacao, n.emissao) >= now() - interval '48 hours'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours')
                                            -- a do mês anterior, mais uma vez: cancelamento depois das 48 horas
                                            or (coalesce(n.situacao_em, '-infinity') < (select public.xml_conferir_desde(now()))  -- calculada uma vez, não por nota
                                                and coalesce(to_char(n.emissao at time zone 'America/Fortaleza', 'YYMM'), substring(n.chave, 3, 4))
                                                  = to_char((now() at time zone 'America/Fortaleza') - interval '1 month', 'YYMM')))))
                            order by pendente desc, recente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfe_emit_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8) and (c.validade is null or c.validade > now())
       order by (c.validade is not null) desc, (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
    cross join lateral (select coalesce(array_agg(a.serie || a.numero::text), '{}') as lista from public.xml_monitor_avulsas(m.org_id, 'nfe_emitidas', m.cnpj) a) av
   where m.id = any(v_ids);
end $$;

do $$
declare f text;
begin
  foreach f in array array['xml_monitor_busca_nota(uuid, text, text, text, integer, text)', 'xml_monitor_avulsas(uuid, text, text)', 'xml_monitor_busca_espera(text)', 'xml_monitor_busca_adiantar()',
    'xml_monitor_buscas_parar()', 'xml_monitor_busca_vigente(text, uuid, uuid)'] loop
    execute format('revoke all on function public.%s from public, anon, authenticated, service_role', f);
  end loop;
  foreach f in array array['xml_monitor_buscas_abertas(text, uuid, uuid)', 'xml_monitor_buscas_responder(text, uuid, uuid, jsonb)', 'xml_nfce_pegar_monitor(text, integer)', 'xml_nfe_emit_pegar_monitor(text, integer)'] loop
    execute format('revoke all on function public.%s from public, anon, authenticated, service_role', f);
    execute format('grant execute on function public.%s to service_role', f);
  end loop;
  foreach f in array array['xml_monitor_buscar(uuid, text, text, text, integer, text)', 'xml_monitor_procurar(uuid, text, text, text, integer, text)'] loop
    execute format('revoke all on function public.%s from public, anon, authenticated, service_role', f);
    execute format('grant execute on function public.%s to authenticated', f);
  end loop;
end $$;

notify pgrst, 'reload schema';
commit;
