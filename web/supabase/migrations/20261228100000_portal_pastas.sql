-- Spec 03, passo 5: o portal confirma o nome da pasta de cada empresa, mostra as que estão sem pasta e as notas que chegaram
-- em duas versões, e a LotiVisse diz qual vale. Só alcança escritório com rota do Drive: para os demais, nada muda.
begin;

alter table public.xml_pastas_entrega
  add column if not exists confirmada_por uuid references auth.users(id) on delete set null,
  add column if not exists confirmada_nome text not null default '',  -- continua se o usuário for removido
  add column if not exists confirmada_em timestamptz,  -- nula: confirmada antes desta tela
  -- O nome que a pasta ainda tem no Drive, depois de a LotiVisse corrigir aqui. O robô não move nem renomeia nada (D09): quem
  -- renomeia é uma pessoa. A pasta continua a mesma, reconhecida pelo identificador.
  add column if not exists renomear_de text not null default '',
  alter column confirmada_em set default now();
alter table public.xml_pasta_conferencias
  add column if not exists escolhida_por uuid references auth.users(id) on delete set null,
  add column if not exists escolhida_nome text not null default '',
  add column if not exists escolhida_em timestamptz;

-- Interna: a empresa tem pedido em andamento ou esperando a pasta.
create or replace function public.xml_pasta_pedidos(p_org uuid, p_ie text) returns integer
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select count(*)::integer from public.xml_tarefas t
   where t.org_id = p_org and t.ie = p_ie and t.nfse_empresa_id is null and t.status in ('pendente', 'processando', 'entregando');
$$;

-- Empresas dos escritórios com rota do Drive, com a pasta de cada uma. Inclui a que saiu do cadastro e tem pasta com entrega ou
-- pedido em aberto: sem ela na tela, ninguém a desbloquearia. A LotiVisse vê todas; o escritório, as dele.
create or replace function public.xml_pastas_portal() returns table (
  org_id uuid, escritorio text, ie text, cnpj text, empresa text, no_cadastro boolean, codigo_cadastro text, codigo text, apelido text,
  nome_pasta text, renomear_de text, confirmada_nome text, confirmada_em timestamptz, entregue boolean, esperando integer, codigo_de text,
  codigo_de_removida boolean, pode_mudar boolean)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with quem as (select public.sou_admin() as admin, public.minha_org() as org),
  orgs as (select o.id, o.nome, q.admin from quem q join public.organizacoes o on q.admin or o.id = q.org where o.drive_rotas ? 'sefaz_pb'),
  -- uma leitura só dos pedidos, e não uma por empresa: no dia da ativação nenhuma tem pasta
  esperando as materialized (
    select t.org_id, t.ie, count(*)::integer as n, max(t.nome) as nome from public.xml_tarefas t join orgs o on o.id = t.org_id
     where t.status = 'entregando' and t.nfse_empresa_id is null group by t.org_id, t.ie),
  identidades as (
    select e.org_id, e.ie from public.xml_empresas e join orgs o on o.id = e.org_id
    union select p.org_id, p.ie from public.xml_pastas_entrega p join orgs o on o.id = p.org_id
           where exists (select 1 from public.xml_pasta_meses m where m.pasta_id = p.id)
    union select t.org_id, t.ie from esperando t)
  select i.org_id, o.nome, i.ie, coalesce(e.cnpj, ''), coalesce(e.nome, p.apelido, t.nome, ''), e.id is not null, coalesce(e.codigo, ''),
         p.codigo, p.apelido, p.nome, coalesce(p.renomear_de, ''), p.confirmada_nome, p.confirmada_em, m.tem, coalesce(t.n, 0), r.nome,
         coalesce(r.removida, false), o.admin or not m.tem
    from identidades i join orgs o on o.id = i.org_id
    left join public.xml_empresas e on e.org_id = i.org_id and e.ie = i.ie
    left join public.xml_pastas_entrega p on p.org_id = i.org_id and p.ie = i.ie
    cross join lateral (select exists (select 1 from public.xml_pasta_meses x where x.pasta_id = p.id) as tem) m
    left join esperando t on p.id is null and t.org_id = i.org_id and t.ie = i.ie
    -- de quem é a pasta que já usa o código do cadastro desta empresa (PO-78-35)
    left join lateral (select x.nome, not c.tem as removida
                         from public.xml_pastas_entrega x
                        cross join lateral (select exists (select 1 from public.xml_empresas y where y.org_id = x.org_id and y.ie = x.ie) as tem) c
                        where p.id is null and x.org_id = i.org_id and lower(x.codigo) = lower(btrim(e.codigo))
                          and (c.tem or public.xml_pasta_pedidos(x.org_id, x.ie) > 0 or exists (select 1 from public.xml_pasta_meses y where y.pasta_id = x.id))) r on true
   order by o.nome, 5, i.ie;
$$;

-- Confirma ou muda o código e o apelido da pasta. p_visto: o nome que a tela mostrava ("" se não havia). p_assumir: a empresa mudou de
-- inscrição estadual, e a LotiVisse passa para ela a pasta da inscrição antiga. Devolve 'ok' ou por que não: sem_empresa, invalido,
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
  perform 1 from public.organizacoes o where o.id = p_org and o.drive_rotas ? 'sefaz_pb';
  if not found then return 'sem_empresa'; end if;
  select p.* into v_pasta from public.xml_pastas_entrega p where p.org_id = p_org and p.ie = p_ie for update;
  if v_pasta.id is null and public.xml_pasta_pedidos(p_org, p_ie) = 0
     and not exists (select 1 from public.xml_empresas e where e.org_id = p_org and e.ie = p_ie) then return 'sem_empresa'; end if;
  if coalesce(v_pasta.nome, '') is distinct from p_visto then return 'mudou'; end if;
  if v_nome = v_pasta.nome and v_codigo = v_pasta.codigo then return 'ok'; end if;

  -- a empresa que saiu do cadastro sem entrega nem pedido não segura o código nem o nome
  delete from public.xml_pastas_entrega p where p.org_id = p_org and p.ie <> p_ie and (lower(p.codigo) = lower(v_codigo) or lower(p.nome) = lower(v_nome))
     and not exists (select 1 from public.xml_pasta_meses m where m.pasta_id = p.id)
     and not exists (select 1 from public.xml_empresas e where e.org_id = p_org and e.ie = p.ie) and public.xml_pasta_pedidos(p_org, p.ie) = 0;
  select p.* into v_outra from public.xml_pastas_entrega p where p.org_id = p_org and p.ie <> p_ie and lower(p.codigo) = lower(v_codigo) for update;
  if v_outra.id is not null then
    if not v_admin or v_pasta.id is not null or public.xml_pasta_pedidos(p_org, v_outra.ie) > 0
       or exists (select 1 from public.xml_empresas e where e.org_id = p_org and e.ie = v_outra.ie) then return 'codigo_repetido'; end if;
    if not coalesce(p_assumir, false) then return 'codigo_de_removida'; end if;
    v_pasta := v_outra;
  end if;
  v_entregue := exists (select 1 from public.xml_pasta_meses m where m.pasta_id = v_pasta.id);
  if v_entregue and not v_admin then return 'so_lotivisse'; end if;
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
    insert into public.xml_pastas_entrega (org_id, ie, codigo, apelido, confirmada_por, confirmada_nome)
    values (p_org, p_ie, v_codigo, v_apelido, v_quem.id, v_nome_de_quem);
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
  return 'ok';
exception when check_violation or not_null_violation then return 'invalido';
end $$;

-- A LotiVisse já renomeou a pasta no Drive: o nome antigo fica livre. p_visto: o nome antigo que a tela mostrava.
create or replace function public.xml_pasta_renomeada(p_org uuid, p_ie text, p_visto text) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if not public.sou_admin() then raise exception 'Só a LotiVisse confirma a troca do nome no Drive.' using errcode = '42501'; end if;
  update public.xml_pastas_entrega p set renomear_de = '' where p.org_id = p_org and p.ie = p_ie and p.renomear_de = p_visto and p_visto <> '';
  return found;
end $$;

-- As notas em duas versões que a pasta tem. O caminho no servidor não sai daqui: só o nome do arquivo.
create or replace function public.xml_conferencias_portal() returns table (
  pasta_id uuid, org_id uuid, escritorio text, ie text, empresa text, competencia date, item text, versoes jsonb, na_pasta text,
  vale text, aplicada boolean, escolhida_nome text, escolhida_em timestamptz, criado_em timestamptz, pode_escolher boolean)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with quem as (select public.sou_admin() as admin, public.minha_org() as org)
  select p.id, p.org_id, o.nome, p.ie, coalesce(e.nome, p.nome), c.competencia, c.item,
         (select jsonb_agg((v - 'caminho' - 'origem' - 'conteudo') || jsonb_build_object('arquivo', regexp_replace(v->>'caminho', '^.*/', '')) order by n)
            from jsonb_array_elements(c.versoes) with ordinality x(v, n)),
         (select v->>'versao' from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) i cross join jsonb_array_elements(c.versoes) v
           where a.pasta_id = c.pasta_id and a.competencia = c.competencia and a.estado = 'publicada' and i->>'id' = c.item
             and (i->'conteudo', i->'qualidade', i->'situacao', i->'recebido_em') is not distinct from (v->'conteudo', v->'qualidade', v->'situacao', v->'recebido_em') limit 1),
         c.vale, c.aplicada, case when c.vale is not null then c.escolhida_nome end, case when c.vale is not null then c.escolhida_em end, c.criado_em, q.admin
    from quem q join public.organizacoes o on q.admin or o.id = q.org
    join public.xml_pastas_entrega p on p.org_id = o.id
    join public.xml_pasta_conferencias c on c.pasta_id = p.id
    left join public.xml_empresas e on e.org_id = p.org_id and e.ie = p.ie
   order by c.aplicada, c.criado_em desc, c.item;
$$;

-- A escolha leva as versões que a pessoa viu. Se chegou outra nesse meio tempo, ou a escolhida se perdeu, é recusada. p_visto: a escolha
-- que a tela mostrava ("" se não havia); se outra pessoa mudou antes, também é recusada. Nulo não confere.
drop function if exists public.xml_pasta_escolher_versao(uuid, date, text, text);
create or replace function public.xml_pasta_escolher_versao(p_pasta uuid, p_competencia date, p_item text, p_versao text, p_vistas text[],
  p_visto text default null) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_org uuid; v_versoes jsonb; v_vale text; v_quem public.perfis;
begin
  if not public.sou_admin() then raise exception 'Só a LotiVisse escolhe a versão que vale.' using errcode = '42501'; end if;
  select p.org_id into v_org from public.xml_pastas_entrega p where p.id = p_pasta;
  if v_org is null then return false; end if;
  perform pg_advisory_xact_lock(hashtextextended('entrega:' || v_org::text, 0));
  select c.versoes, coalesce(c.vale, '') into v_versoes, v_vale from public.xml_pasta_conferencias c where c.pasta_id = p_pasta and c.competencia = p_competencia and c.item = p_item;
  if not exists (select 1 from jsonb_array_elements(v_versoes) v where v->>'versao' = p_versao and not coalesce((v->>'indisponivel')::boolean, false))
     or exists (select v->>'versao' from jsonb_array_elements(v_versoes) v except select unnest(p_vistas))
     or p_visto <> v_vale then return false; end if;
  -- A versão da pasta muda antes: a decisão que estiver sendo calculada agora ainda não conhece a escolha. Nesta ordem,
  -- igual à da exclusão do escritório, não há espera cruzada com ela.
  update public.xml_pasta_meses m set versao = m.versao + 1 where m.pasta_id = p_pasta and m.competencia = p_competencia;
  select q.* into v_quem from public.perfis q where q.id = auth.uid();
  update public.xml_pasta_conferencias c set vale = p_versao, aplicada = false, escolhida_por = v_quem.id,
         escolhida_nome = coalesce(nullif(v_quem.nome, ''), 'LotiVisse'), escolhida_em = clock_timestamp()
   where c.pasta_id = p_pasta and c.competencia = p_competencia and c.item = p_item;
  return found;
end $$;

-- O robô não achou o original da versão escolhida: ela sai da lista de opções, e a nota volta a esperar a LotiVisse.
create or replace function public.xml_pasta_versao_perdida(p_org uuid, p_reserva uuid, p_pasta uuid, p_competencia date, p_item text, p_versao text)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  update public.xml_pasta_conferencias c set vale = null, aplicada = false, criado_em = now(), versoes = (
      select jsonb_agg(case when v->>'versao' = p_versao then v || '{"indisponivel": true}' else v end order by n)
        from jsonb_array_elements(c.versoes) with ordinality x(v, n))
   where c.pasta_id = p_pasta and c.competencia = p_competencia and c.item = p_item and c.vale = p_versao and not c.aplicada
     and exists (select 1 from public.xml_pastas_entrega p where p.id = p_pasta and p.org_id = p_org);
  return found;
end $$;

-- A versão que tinha perdido o original chegou de novo: volta a poder ser escolhida. Não mexe na escolha que já houver.
create or replace function public.xml_pasta_versao_voltou(p_org uuid, p_reserva uuid, p_pasta uuid, p_competencia date, p_item text, p_versao jsonb)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  update public.xml_pasta_conferencias c set criado_em = case when c.vale is null then now() else c.criado_em end, versoes = (
      select jsonb_agg(case when v->>'versao' = p_versao->>'versao' then (v || p_versao) - 'indisponivel' else v end order by n)
        from jsonb_array_elements(c.versoes) with ordinality x(v, n))
   where c.pasta_id = p_pasta and c.competencia = p_competencia and c.item = p_item
     and c.versoes @> jsonb_build_array(jsonb_build_object('versao', p_versao->>'versao', 'indisponivel', true))
     and exists (select 1 from public.xml_pastas_entrega p where p.id = p_pasta and p.org_id = p_org);
  return found;
end $$;

-- Para a coleta: as notas da empresa e do mês em que a LotiVisse já disse qual versão vale.
create or replace function public.xml_conferencias_decididas(p_org uuid, p_ie text, p_competencia date) returns jsonb
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select coalesce(jsonb_object_agg(c.item, jsonb_build_object('vale', c.vale, 'versoes', c.versoes)), '{}'::jsonb)
    from public.xml_pasta_conferencias c join public.xml_pastas_entrega p on p.id = c.pasta_id
   where p.org_id = p_org and p.ie = p_ie and c.competencia = p_competencia and c.vale is not null;
$$;

do $$
declare f regprocedure;
begin
  for f in select p.oid::regprocedure from pg_catalog.pg_proc p where p.pronamespace = 'public'::regnamespace
            and p.proname in ('xml_pasta_pedidos', 'xml_pastas_portal', 'xml_pasta_nomear', 'xml_pasta_renomeada', 'xml_conferencias_portal',
              'xml_pasta_escolher_versao', 'xml_pasta_versao_perdida', 'xml_pasta_versao_voltou', 'xml_conferencias_decididas') loop
    execute format('revoke all on function %s from public, anon, authenticated, service_role', f);
    if f::text !~ 'xml_pasta_pedidos' then
      execute format('grant execute on function %s to %I', f, case when f::text ~ 'versao_perdida|versao_voltou|decididas' then 'service_role' else 'authenticated' end);
    end if;
  end loop;
end $$;

notify pgrst, 'reload schema';
commit;
