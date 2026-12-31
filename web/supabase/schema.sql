-- =====================================================================================
-- LotiVisse XML — estrutura do banco (Supabase / PostgreSQL)
--
-- Projeto próprio do Supabase (separado do portal de CND; só o domínio e a marca são os mesmos).
-- Como usar: no painel do Supabase, abra "SQL Editor", cole TODO este arquivo e clique em "Run".
-- Pode rodar de novo sem perder dados até o primeiro escritório ser ligado na entrega nova. Depois disso, o arquivo se recusa a rodar: aplique só
-- as migrações novas de supabase/migrations, em ordem (docs/ATIVACAO-V1.md).
--
-- Senhas do ATF: chegam aqui já cifradas pelo portal com a chave pública do robô
-- (coluna senha_cifrada, formato "v1:..."). Só o robô, no seu PC, tem a chave que abre.
-- Certificados A1 da NFS-e: o arquivo em "v2:..." e a senha em "v1:...", pela mesma chave.
--
-- Papéis:
--   admin   -> responsável pela plataforma (você): vê e gerencia todas as organizações
--   gestor  -> responsável pelo escritório cliente
--   usuario -> usa o portal do escritório
-- =====================================================================================

-- Num banco em uso, este arquivo pararia no meio e deixaria a entrega de todos os escritórios com funções antigas. Precisa ser o primeiro comando.
do $$
declare v_ha boolean;
begin
  if exists (select 1 from information_schema.columns where table_schema = 'public' and table_name = 'organizacoes' and column_name = 'drive_rotas') then
    execute 'select exists (select 1 from public.organizacoes where drive_rotas is not null)' into v_ha;
    if v_ha then
      raise exception 'Há escritório com a entrega nova em preparo ou ligada. Não rode o schema.sql inteiro: aplique só as migrações novas, em ordem. Nada foi alterado.';
    end if;
  end if;
  if to_regclass('public.xml_tarefas') is not null then
    execute 'select exists (select 1 from public.xml_tarefas where status = ''entregando'')' into v_ha;
    if v_ha then
      raise exception 'Há pedido em entrega ao Drive. Espere terminar, ou aplique só as migrações novas, em ordem. Nada foi alterado.';
    end if;
  end if;
end $$;

create extension if not exists pgcrypto;

-- ------------------------------------------------------------------------- clientes e login
create table if not exists public.organizacoes (
  id         uuid primary key default gen_random_uuid(),
  nome       text not null,
  documento  text not null default '',
  ativo      boolean not null default true,
  criado_em  timestamptz not null default now()
);

create table if not exists public.perfis (
  id         uuid primary key references auth.users(id) on delete cascade,
  org_id     uuid references public.organizacoes(id) on delete cascade,
  nome       text not null default '',
  email      text not null default '',
  papel      text not null default 'usuario' check (papel in ('admin', 'gestor', 'usuario')),
  ativo      boolean not null default true,
  criado_em  timestamptz not null default now(),
  check (papel = 'admin' or org_id is not null)
);

-- e-mail de alerta do Monitoramento MEI (cada pessoa pode desligar em Meu perfil)
alter table public.perfis add column if not exists alertas_mei boolean not null default true;

create or replace function public.minha_org() returns uuid
language sql stable security definer set search_path = public as $$
  select p.org_id from public.perfis p join public.organizacoes o on o.id = p.org_id
   where p.id = auth.uid() and p.ativo and o.ativo
$$;

create or replace function public.meu_papel() returns text
language sql stable security definer set search_path = public as $$
  select papel from public.perfis where id = auth.uid() and ativo
$$;

create or replace function public.sou_admin() returns boolean
language sql stable security definer set search_path = public as $$
  select coalesce(public.meu_papel() = 'admin', false)
$$;

-- ------------------------------------------------------------------------- XML
-- Acessos do contador ao ATF (colunas LOGIN e SENHA da planilha). Um login serve várias empresas.
create table if not exists public.xml_acessos (
  id             uuid primary key default gen_random_uuid(),
  org_id         uuid not null references public.organizacoes(id) on delete cascade,
  login          text not null check (length(login) between 1 and 60),
  senha_cifrada  text not null check (senha_cifrada like 'v1:%'),
  criado_em      timestamptz not null default now(),
  atualizado_em  timestamptz not null default now(),
  unique (org_id, login)
);

-- Empresas (uma por inscrição estadual), com os XML marcados na planilha
create table if not exists public.xml_empresas (
  id             uuid primary key default gen_random_uuid(),
  org_id         uuid not null references public.organizacoes(id) on delete cascade,
  ie             text not null check (ie ~ '^[0-9]{9}$'),
  cnpj           text not null default '' check (cnpj ~ '^([0-9]{11}|[0-9]{14})?$'),
  codigo         text not null default '',                  -- coluna ID da planilha
  filial         text not null default '',                  -- coluna ID_FILIAL
  nome           text not null check (length(nome) between 1 and 60),
  acesso_id      uuid references public.xml_acessos(id) on delete set null,
  tipos          text[] not null default '{}',
  criado_em      timestamptz not null default now(),
  atualizado_em  timestamptz not null default now(),
  unique (org_id, ie),
  constraint xml_empresas_tipos_check
    check (tipos <@ array['nfe_saida', 'nfe_entrada', 'nfce', 'cte', 'faturas', 'extrato', 'omissao', 'certidao', 'cartao', 'mei'])
);

-- Nome renomeado no portal: a planilha seguinte não troca de volta
alter table public.xml_empresas add column if not exists nome_fixo boolean not null default false;

-- Banco criado antes dos novos serviços (faturas, extrato, omissão, certidão, CT-e, cartão): troca a regra dos tipos
alter table public.xml_empresas drop constraint if exists xml_empresas_tipos_check;
alter table public.xml_empresas add constraint xml_empresas_tipos_check
  check (tipos <@ array['nfe_saida', 'nfe_entrada', 'nfce', 'cte', 'faturas', 'extrato', 'omissao', 'certidao', 'cartao', 'mei']);

-- Cada planilha enviada na área de agendamento (uma competência: do 1º ao último dia do mês)
create table if not exists public.xml_agendamentos (
  id            uuid primary key default gen_random_uuid(),
  org_id        uuid not null references public.organizacoes(id) on delete cascade,
  criado_por    uuid references auth.users(id) on delete set null,
  nome_arquivo  text not null default '',
  competencia   date not null check (extract(day from competencia) = 1),
  data_inicio   date generated always as (competencia) stored,
  data_fim      date generated always as ((competencia + interval '1 month' - interval '1 day')::date) stored,
  executar_em   timestamptz not null default now(),          -- quando o robô pode começar
  total         integer not null default 0,
  criado_em     timestamptz not null default now()
);

-- Uma tarefa por empresa do agendamento (o robô faz todos os XML marcados numa sessão do ATF)
create table if not exists public.xml_tarefas (
  id              uuid primary key default gen_random_uuid(),
  org_id          uuid not null references public.organizacoes(id) on delete cascade,
  agendamento_id  uuid not null references public.xml_agendamentos(id) on delete cascade,
  empresa_id      uuid references public.xml_empresas(id) on delete set null,
  ie              text not null,
  nome            text not null default '',
  codigo          text not null default '',
  tipos           text[] not null,                            -- o que estava marcado ao agendar
  status          text not null default 'pendente' check (status in (
                    'pendente', 'processando', 'concluido', 'sem_notas', 'senha_invalida', 'certificado',
                    'erro', 'fora_do_ar', 'cancelado')),
  mensagem        text not null default '',
  qtd_xml         integer not null default 0,
  detalhes        jsonb not null default '{}'::jsonb,          -- por tipo: salvos, repetidos, conferir
  pasta           text not null default '',                    -- nome da pasta no PC do robô
  robo            text,
  criado_em       timestamptz not null default now(),
  iniciado_em     timestamptz,
  concluido_em    timestamptz
);
create index if not exists xml_tarefas_fila_idx on public.xml_tarefas (criado_em) where status = 'pendente';
create index if not exists xml_tarefas_agendamento_idx on public.xml_tarefas (agendamento_id);
create index if not exists xml_agendamentos_org_idx on public.xml_agendamentos (org_id, criado_em desc);
create index if not exists xml_tarefas_org_idx on public.xml_tarefas (org_id, criado_em desc);
create index if not exists xml_tarefas_empresa_idx on public.xml_tarefas (empresa_id);
create index if not exists xml_empresas_acesso_idx on public.xml_empresas (acesso_id);

-- Robôs (o programa que roda no PC e baixa os XML)
create table if not exists public.xml_robos (
  id           text primary key,
  ultimo_sinal timestamptz not null default now(),
  versao       text not null default '',
  info         jsonb not null default '{}'::jsonb
);

-- ------------------------------------------------------------------------- Monitoramento MEI
-- Um mês do Dossiê MEI (Docs fiscais do ATF) por empresa: o robô grava o ano inteiro a cada consulta.
create table if not exists public.xml_mei_meses (
  org_id           uuid not null references public.organizacoes(id) on delete cascade,
  ie               text not null check (ie ~ '^[0-9]{9}$'),
  nome             text not null default '',
  competencia      date not null check (extract(day from competencia) = 1),  -- 1º dia do mês
  saidas           numeric(14,2),            -- notas de saída (faturamento pelas notas)
  entradas         numeric(14,2),            -- notas de entrada (compras)
  qtd_saidas       integer,
  qtd_entradas     integer,
  cartao           numeric(14,2),            -- vendas no cartão (à parte: podem estar ou não nas notas)
  qtd_cartao       integer,
  sem_movimento    boolean,
  simei            boolean,
  inicio_atividade date,
  itens            jsonb not null default '[]'::jsonb,  -- uma linha por tipo de documento (NFEs, NFCEs...)
  consultado_em    timestamptz,
  atualizado_em    timestamptz not null default now(),
  primary key (org_id, ie, competencia)
);

-- Lançamentos manuais do escritório: receita sem nota/cartão, compra que o ATF não mostra, correções
create table if not exists public.xml_mei_ajustes (
  id           uuid primary key default gen_random_uuid(),
  org_id       uuid not null references public.organizacoes(id) on delete cascade,
  ie           text not null check (ie ~ '^[0-9]{9}$'),
  competencia  date not null check (extract(day from competencia) = 1),
  tipo         text not null check (tipo in ('receita', 'compra')),
  descricao    text not null check (length(descricao) between 1 and 120),
  valor        numeric(14,2) not null check (valor <> 0),  -- negativo = correção para menos
  criado_por   uuid references auth.users(id) on delete set null,
  criado_em    timestamptz not null default now()
);
create index if not exists xml_mei_ajustes_idx on public.xml_mei_ajustes (org_id, ie, competencia);

-- Alertas de limite do MEI já enviados: cada nível sai uma vez por ano, por MEI e por medida
create table if not exists public.xml_mei_alertas (
  org_id       uuid not null references public.organizacoes(id) on delete cascade,
  ie           text not null,
  ano          integer not null,
  medida       text not null check (medida in ('faturamento', 'compras')),
  nivel        text not null check (nivel in ('ritmo', 'atencao', 'excedeu', 'excedeu20')),
  percentual   numeric(7,2),
  destinatarios integer not null default 0,
  enviado_em   timestamptz not null default now(),
  primary key (org_id, ie, ano, medida, nivel)
);

-- ------------------------------------------------------------------------- NFS-e (Portal Nacional)
-- Certificados A1 (e-CNPJ) das empresas, para a API oficial da NFS-e (ADN). O arquivo .pfx chega
-- cifrado pelo portal com a chave pública do robô ("v2:...": AES-256-GCM, com a chave AES em RSA-OAEP)
-- e a senha em "v1:...". Só o robô abre. Um certificado da matriz serve às filiais (mesma raiz do CNPJ).
create table if not exists public.xml_nfse_certificados (
  id             uuid primary key default gen_random_uuid(),
  org_id         uuid not null references public.organizacoes(id) on delete cascade,
  cnpj           text not null check (cnpj ~ '^[0-9]{14}$'),
  nome           text not null default '',
  validade       timestamptz,
  pfx_cifrado    text not null check (pfx_cifrado like 'v2:%'),
  senha_cifrada  text not null check (senha_cifrada like 'v1:%'),
  criado_por     uuid references auth.users(id) on delete set null,
  criado_em      timestamptz not null default now(),
  atualizado_em  timestamptz not null default now(),
  unique (org_id, cnpj)
);

-- Certificado do escritório (procurador): desde 01/11/2026 a API da NFS-e aceita consulta em nome de terceiros
-- com a procuração eletrônica da Receita (e-CAC). Com ele, o robô baixa as notas das empresas que deram procuração
-- ao escritório, sem o certificado de cada uma. Pode ser e-CNPJ do escritório ou e-CPF do contador.
alter table public.xml_nfse_certificados add column if not exists procurador boolean not null default false;
alter table public.xml_nfse_certificados drop constraint if exists xml_nfse_certificados_cnpj_check;
alter table public.xml_nfse_certificados add constraint xml_nfse_certificados_cnpj_check
  check (cnpj ~ '^([0-9]{11}|[0-9]{14})$' and (length(cnpj) = 14 or procurador));

-- Empresas da NFS-e (uma por CNPJ), separadas das empresas da SEFAZ (que são por inscrição estadual)
create table if not exists public.xml_nfse_empresas (
  id             uuid primary key default gen_random_uuid(),
  org_id         uuid not null references public.organizacoes(id) on delete cascade,
  cnpj           text not null check (cnpj ~ '^[0-9]{14}$'),
  codigo         text not null default '',
  nome           text not null check (length(nome) between 1 and 60),
  nome_fixo      boolean not null default false,
  tipos          text[] not null default '{}',
  criado_em      timestamptz not null default now(),
  atualizado_em  timestamptz not null default now(),
  unique (org_id, cnpj),
  constraint xml_nfse_empresas_tipos_check
    check (tipos <@ array['nfse_emitidas', 'nfse_recebidas', 'nfse_pdf', 'nfse_retencoes'])
);

-- De onde vem o agendamento: SEFAZ do estado (ATF) ou Portal Nacional da NFS-e
alter table public.xml_agendamentos add column if not exists origem text not null default 'sefaz';
alter table public.xml_agendamentos drop constraint if exists xml_agendamentos_origem_check;
alter table public.xml_agendamentos add constraint xml_agendamentos_origem_check check (origem in ('sefaz', 'nfse'));
-- NFS-e: certificado escolhido no agendamento (vazio = automático: o da empresa, o da matriz ou o do escritório)
alter table public.xml_agendamentos add column if not exists certificado_id uuid references public.xml_nfse_certificados(id) on delete set null;
alter table public.xml_tarefas add column if not exists nfse_empresa_id uuid references public.xml_nfse_empresas(id) on delete set null;
create index if not exists xml_tarefas_nfse_empresa_idx on public.xml_tarefas (nfse_empresa_id);
-- situação nova: certificado A1 ausente, vencido ou recusado
alter table public.xml_tarefas drop constraint if exists xml_tarefas_status_check;
alter table public.xml_tarefas add constraint xml_tarefas_status_check check (status in (
  'pendente', 'processando', 'concluido', 'sem_notas', 'senha_invalida', 'certificado', 'erro', 'fora_do_ar', 'cancelado'));

-- Tentativas de login e pedidos de senha nova: só o servidor do portal lê e grava (sem regra para usuários)
create table if not exists public.xml_tentativas (
  id         bigint generated always as identity primary key,
  tipo       text not null check (tipo in ('login', 'senha')),
  chave      text not null,                -- e-mail ou "ip:<endereço>"
  criado_em  timestamptz not null default now()
);
create index if not exists xml_tentativas_idx on public.xml_tentativas (tipo, chave, criado_em desc);

-- ------------------------------------------------------------------------- fila do robô
-- Lote de tarefas liberadas (executar_em já chegou) de UM login do contador e UMA competência:
-- o robô envia todas as consultas desse login e depois recolhe os XML em "Minhas Mensagens".
-- Prefere o login que o robô já está usando (p_login): aproveita a sessão aberta no ATF.
-- Vários robôs podem rodar juntos: "for update skip locked" evita que dois peguem a mesma tarefa.
drop function if exists public.xml_pegar_tarefa(text);
drop function if exists public.xml_pegar_tarefa(text, text);
drop function if exists public.xml_pegar_lote(text, text, integer);
create or replace function public.xml_pegar_lote(p_robo text, p_login text default '', p_max integer default 15)
returns table (id uuid, ie text, cnpj text, nome text, codigo text, tipos text[], data_inicio date, data_fim date,
               login_atf text, senha_cifrada text, org_nome text)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_acesso uuid;
  v_competencia date;
  v_ids uuid[];
begin
  -- tarefa "presa" (o robô caiu no meio) volta para a fila depois de 90 min
  update public.xml_tarefas set status = 'pendente', iniciado_em = null, robo = null
   where xml_tarefas.status = 'processando' and xml_tarefas.iniciado_em < now() - interval '90 minutes';

  -- empresa ou login apagado depois do agendamento: encerra com aviso
  update public.xml_tarefas t set status = 'erro', concluido_em = now(),
         mensagem = 'Empresa ou login do ATF removido do cadastro; envie a planilha de novo.'
   where t.status = 'pendente'
     and exists (select 1 from public.xml_agendamentos a where a.id = t.agendamento_id and a.origem = 'sefaz')
     and not exists (select 1 from public.xml_empresas e join public.xml_acessos c on c.id = e.acesso_id
                      where e.id = t.empresa_id);

  -- qual login e competência atender agora
  select e.acesso_id, a.competencia into v_acesso, v_competencia
    from public.xml_tarefas t
    join public.xml_agendamentos a on a.id = t.agendamento_id
    join public.xml_empresas e on e.id = t.empresa_id
    join public.xml_acessos c on c.id = e.acesso_id
   where t.status = 'pendente' and a.executar_em <= now()
   order by (c.login is not distinct from nullif(p_login, '')) desc, a.executar_em, t.criado_em
   limit 1;
  if v_acesso is null then return; end if;

  select array_agg(x.id) into v_ids from (
    select t.id
      from public.xml_tarefas t
      join public.xml_agendamentos a on a.id = t.agendamento_id
      join public.xml_empresas e on e.id = t.empresa_id
     where t.status = 'pendente' and a.executar_em <= now()
       and e.acesso_id = v_acesso and a.competencia = v_competencia
     order by a.executar_em, t.criado_em
     limit greatest(1, least(p_max, 50))
     for update of t skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_tarefas set status = 'processando', iniciado_em = now(), robo = p_robo where xml_tarefas.id = any(v_ids);

  return query
  select t.id, t.ie, e.cnpj, t.nome, t.codigo, t.tipos, a.data_inicio, a.data_fim, c.login, c.senha_cifrada, o.nome
    from public.xml_tarefas t
    join public.organizacoes o on o.id = t.org_id
    join public.xml_agendamentos a on a.id = t.agendamento_id
    join public.xml_empresas e on e.id = t.empresa_id
    join public.xml_acessos c on c.id = e.acesso_id
   where t.id = any(v_ids)
   order by t.criado_em;
end $$;

-- Fila da NFS-e: tarefas liberadas do Portal Nacional, cada uma com o certificado A1 da empresa
-- (o do próprio CNPJ ou, para filial, o da matriz). Não depende de login nem de sessão aberta.
drop function if exists public.xml_nfse_pegar_lote(text, integer);
create or replace function public.xml_nfse_pegar_lote(p_robo text, p_max integer default 10)
returns table (id uuid, cnpj text, nome text, codigo text, tipos text[], data_inicio date, data_fim date,
               certificado_cnpj text, pfx_cifrado text, senha_cifrada text, org_nome text, procurador boolean, mei boolean)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_ids uuid[];
begin
  update public.xml_tarefas set status = 'pendente', iniciado_em = null, robo = null
   where xml_tarefas.status = 'processando' and xml_tarefas.nfse_empresa_id is not null
     and xml_tarefas.iniciado_em < now() - interval '90 minutes';

  -- empresa apagada depois do agendamento
  update public.xml_tarefas t set status = 'erro', concluido_em = now(),
         mensagem = 'Empresa removida do cadastro da NFS-e; envie a planilha de novo.'
   where t.status = 'pendente' and t.nfse_empresa_id is null
     and exists (select 1 from public.xml_agendamentos a where a.id = t.agendamento_id and a.origem = 'nfse');

  -- sem certificado para o CNPJ, nem para a matriz, nem do escritório (procuração)
  update public.xml_tarefas t set status = 'certificado', concluido_em = now(),
         mensagem = 'Sem certificado A1 que sirva para este CNPJ (nem o escolhido no agendamento, nem o da matriz, nem o do escritório com procuração). Cadastre em Certificados e agende de novo.'
   where t.status = 'pendente'
     and exists (select 1 from public.xml_agendamentos a where a.id = t.agendamento_id and a.origem = 'nfse'
                  and a.executar_em <= now())
     and exists (select 1 from public.xml_nfse_empresas e
                   join public.xml_agendamentos a on a.id = t.agendamento_id
                  where e.id = t.nfse_empresa_id
                    and not exists (select 1 from public.xml_nfse_certificados c
                                     where c.org_id = e.org_id
                                       and (a.certificado_id is null or c.id = a.certificado_id)
                                       and ((length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8)) or c.procurador)));

  select array_agg(x.id) into v_ids from (
    select t.id
      from public.xml_tarefas t
      join public.xml_agendamentos a on a.id = t.agendamento_id
     where t.status = 'pendente' and a.origem = 'nfse' and a.executar_em <= now() and t.nfse_empresa_id is not null
     order by a.executar_em, t.criado_em
     limit greatest(1, least(p_max, 50))
     for update of t skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_tarefas set status = 'processando', iniciado_em = now(), robo = p_robo where xml_tarefas.id = any(v_ids);

  return query
  select t.id, e.cnpj, t.nome, t.codigo, t.tipos, a.data_inicio, a.data_fim, c.cnpj, c.pfx_cifrado, c.senha_cifrada, o.nome,
         c.procurador,
         -- MEI na planilha da SEFAZ (mesmo CNPJ, mesmo escritório): a NFS-e sai com o ano todo na primeira vez
         exists (select 1 from public.xml_empresas s where s.org_id = e.org_id and s.cnpj = e.cnpj and 'mei' = any(s.tipos))
    from public.xml_tarefas t
    join public.organizacoes o on o.id = t.org_id
    join public.xml_agendamentos a on a.id = t.agendamento_id
    join public.xml_nfse_empresas e on e.id = t.nfse_empresa_id
    cross join lateral (
      -- o da própria empresa, senão o da matriz (mesma raiz), senão o do escritório (procuração)
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada, (c.cnpj <> e.cnpj and not (length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8))) as procurador
        from public.xml_nfse_certificados c
       where c.org_id = e.org_id and (a.certificado_id is null or c.id = a.certificado_id)  -- o escolhido no agendamento
         and ((length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8)) or c.procurador)
       order by (c.cnpj = e.cnpj) desc, (length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8)) desc,
                (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where t.id = any(v_ids)
   order by t.criado_em;
end $$;

-- Cancelar as tarefas de um agendamento que ainda não começaram
create or replace function public.xml_cancelar_agendamento(p_id uuid) returns integer
language plpgsql security definer set search_path = public as $$
declare n integer;
begin
  update public.xml_tarefas set status = 'cancelado', concluido_em = now(), mensagem = 'Cancelado pelo usuário.'
   where agendamento_id = p_id and status = 'pendente'
     and (org_id = (select public.minha_org()) or public.sou_admin());
  get diagnostics n = row_count;
  return n;
end $$;

-- Grava meses do Dossiê MEI de uma empresa num escritório (upsert por mês).
create or replace function public.xml_mei_gravar(p_org uuid, p_ie text, p_nome text, p_meses jsonb, p_inicio_atividade date)
returns integer language plpgsql security definer set search_path = public as $$
declare v_mes text; v_d jsonb; n integer := 0;
begin
  for v_mes, v_d in select * from jsonb_each(coalesce(p_meses, '{}'::jsonb)) loop
    continue when v_mes !~ '^[0-9]{4}-(0[1-9]|1[0-2])$' or jsonb_typeof(v_d) <> 'object';
    insert into public.xml_mei_meses as m (org_id, ie, nome, competencia, saidas, entradas, qtd_saidas, qtd_entradas,
                                           cartao, qtd_cartao, sem_movimento, simei, inicio_atividade, itens, consultado_em)
    values (p_org, p_ie, coalesce(p_nome, ''), (v_mes || '-01')::date,
            nullif(v_d->>'saidas', '')::numeric, nullif(v_d->>'entradas', '')::numeric,
            nullif(v_d->>'qtd_saidas', '')::numeric::integer, nullif(v_d->>'qtd_entradas', '')::numeric::integer,
            nullif(v_d->'cartao'->>'valor', '')::numeric, nullif(v_d->'cartao'->>'qtd', '')::numeric::integer,
            (v_d->>'sem_movimento')::boolean, (v_d->>'simei')::boolean, p_inicio_atividade,
            case when jsonb_typeof(v_d->'itens') = 'array' then v_d->'itens' else '[]'::jsonb end,
            nullif(v_d->>'consultado_em', '')::timestamp at time zone 'America/Fortaleza')
    on conflict (org_id, ie, competencia) do update set
      nome = coalesce(nullif(excluded.nome, ''), m.nome), saidas = excluded.saidas, entradas = excluded.entradas,
      qtd_saidas = excluded.qtd_saidas, qtd_entradas = excluded.qtd_entradas, cartao = excluded.cartao,
      qtd_cartao = excluded.qtd_cartao, sem_movimento = excluded.sem_movimento, simei = excluded.simei,
      inicio_atividade = coalesce(excluded.inicio_atividade, m.inicio_atividade), itens = excluded.itens,
      consultado_em = coalesce(excluded.consultado_em, m.consultado_em), atualizado_em = now();
    n := n + 1;
  end loop;
  return n;
end $$;

-- Robô, ao terminar um Dossiê MEI: o escritório, a IE e o nome saem da tarefa (o robô não escolhe a organização).
create or replace function public.xml_mei_registrar(p_tarefa uuid, p_meses jsonb, p_inicio_atividade date default null)
returns integer language plpgsql security definer set search_path = public as $$
declare v_org uuid; v_ie text; v_nome text;
begin
  select org_id, ie, nome into v_org, v_ie, v_nome from public.xml_tarefas where id = p_tarefa;
  if v_org is null then raise exception 'tarefa % não encontrada', p_tarefa; end if;
  return public.xml_mei_gravar(v_org, v_ie, v_nome, p_meses, p_inicio_atividade);
end $$;

-- Robô, ao ligar: o histórico já salvo no PC vai para todos os escritórios que têm essa IE cadastrada.
-- Devolve quantos escritórios receberam (0 = IE sem cadastro no portal).
create or replace function public.xml_mei_registrar_ie(p_ie text, p_nome text, p_meses jsonb, p_inicio_atividade date default null)
returns integer language plpgsql security definer set search_path = public as $$
declare v_org uuid; v_nome text; n integer := 0;
begin
  -- só nos escritórios que marcam a empresa como MEI (quem tirou do monitoramento não recebe o histórico de volta)
  for v_org, v_nome in select org_id, nome from public.xml_empresas where ie = p_ie and 'mei' = any(tipos) loop
    perform public.xml_mei_gravar(v_org, p_ie, coalesce(v_nome, p_nome), p_meses, p_inicio_atividade);
    n := n + 1;
  end loop;
  return n;
end $$;

-- ------------------------------------------------------------------------- segurança (RLS)
-- Leitura pelo portal com a sessão do usuário; gravação pelo servidor do portal (chave secreta),
-- depois de conferir a organização de quem enviou, e pelo robô.
alter table public.organizacoes     enable row level security;
alter table public.perfis           enable row level security;
alter table public.xml_acessos      enable row level security;
alter table public.xml_empresas     enable row level security;
alter table public.xml_agendamentos enable row level security;
alter table public.xml_tarefas      enable row level security;
alter table public.xml_robos        enable row level security;
alter table public.xml_mei_meses    enable row level security;
alter table public.xml_mei_ajustes  enable row level security;
alter table public.xml_mei_alertas  enable row level security;
alter table public.xml_tentativas   enable row level security;
alter table public.xml_nfse_certificados enable row level security;
alter table public.xml_nfse_empresas     enable row level security;
revoke all on public.xml_tentativas from anon, authenticated;

drop policy if exists org_ler on public.organizacoes;
create policy org_ler on public.organizacoes for select to authenticated
  using ((select public.sou_admin()) or id = (select public.minha_org()));

drop policy if exists perfis_ler on public.perfis;
create policy perfis_ler on public.perfis for select to authenticated
  using ((select public.sou_admin()) or id = (select auth.uid())
         or (org_id = (select public.minha_org()) and (select public.meu_papel()) = 'gestor'));

drop policy if exists xml_acessos_ler on public.xml_acessos;
create policy xml_acessos_ler on public.xml_acessos for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));
-- a senha cifrada não sai para o navegador: só as colunas abaixo podem ser lidas pelo usuário
revoke select on public.xml_acessos from anon, authenticated;
grant select (id, org_id, login, criado_em, atualizado_em) on public.xml_acessos to authenticated;

drop policy if exists xml_empresas_ler on public.xml_empresas;
create policy xml_empresas_ler on public.xml_empresas for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));

drop policy if exists xml_agendamentos_ler on public.xml_agendamentos;
create policy xml_agendamentos_ler on public.xml_agendamentos for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));

drop policy if exists xml_tarefas_ler on public.xml_tarefas;
create policy xml_tarefas_ler on public.xml_tarefas for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));

drop policy if exists xml_robos_ler on public.xml_robos;
create policy xml_robos_ler on public.xml_robos for select to authenticated using ((select public.sou_admin()));

drop policy if exists xml_mei_meses_ler on public.xml_mei_meses;
create policy xml_mei_meses_ler on public.xml_mei_meses for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));

drop policy if exists xml_mei_ajustes_ler on public.xml_mei_ajustes;
create policy xml_mei_ajustes_ler on public.xml_mei_ajustes for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));

drop policy if exists xml_mei_alertas_ler on public.xml_mei_alertas;
create policy xml_mei_alertas_ler on public.xml_mei_alertas for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));

drop policy if exists xml_nfse_empresas_ler on public.xml_nfse_empresas;
create policy xml_nfse_empresas_ler on public.xml_nfse_empresas for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));

drop policy if exists xml_nfse_certificados_ler on public.xml_nfse_certificados;
create policy xml_nfse_certificados_ler on public.xml_nfse_certificados for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));
-- o certificado e a senha cifrados não saem para o navegador
revoke select on public.xml_nfse_certificados from anon, authenticated;
grant select (id, org_id, cnpj, nome, validade, procurador, criado_em, atualizado_em) on public.xml_nfse_certificados to authenticated;

-- funções: quem pode chamar
revoke all on function public.xml_pegar_lote(text, text, integer) from public, anon, authenticated;
grant execute on function public.xml_pegar_lote(text, text, integer) to service_role;
revoke all on function public.xml_nfse_pegar_lote(text, integer) from public, anon, authenticated;
grant execute on function public.xml_nfse_pegar_lote(text, integer) to service_role;
revoke all on function public.xml_mei_gravar(uuid, text, text, jsonb, date) from public, anon, authenticated;
revoke all on function public.xml_mei_registrar(uuid, jsonb, date) from public, anon, authenticated;
grant execute on function public.xml_mei_registrar(uuid, jsonb, date) to service_role;
revoke all on function public.xml_mei_registrar_ie(text, text, jsonb, date) from public, anon, authenticated;
grant execute on function public.xml_mei_registrar_ie(text, text, jsonb, date) to service_role;
revoke all on function public.xml_cancelar_agendamento(uuid) from public, anon;
grant execute on function public.xml_cancelar_agendamento(uuid) to authenticated;

-- ========================================================================= Monitor Fiscal (NF-e destinadas)
-- O robô consulta todo dia, no horário escolhido pelo escritório (padrão 11h), o Ambiente Nacional da NF-e (NFeDistribuicaoDFe) com o certificado A1 de cada
-- empresa monitorada e traz as notas em que ela é a destinatária (de qualquer estado), com o XML e o PDF.
create table if not exists public.xml_nfe_monitor (
  id               uuid primary key default gen_random_uuid(),
  org_id           uuid not null references public.organizacoes(id) on delete cascade,
  cnpj             text not null check (cnpj ~ '^[0-9]{14}$'),
  nome             text not null default '',
  codigo           text not null default '',
  ciencia          boolean not null default true,      -- manifesta "Ciência da Operação" para baixar o XML completo
  ativo            boolean not null default true,
  ultimo_nsu       bigint not null default 0,
  max_nsu          bigint not null default 0,
  status           text not null default 'fila' check (status in ('fila', 'processando', 'ok', 'erro', 'certificado')),
  mensagem         text not null default '',
  proxima_consulta timestamptz not null default now(),
  ultima_consulta  timestamptz,
  ultima_nota_em   timestamptz,                        -- quando a última nota nova foi encontrada
  iniciado_em      timestamptz,
  robo             text,
  adicionado_por   uuid references auth.users(id) on delete set null,
  criado_em        timestamptz not null default now(),
  unique (org_id, cnpj)
);
create index if not exists xml_nfe_monitor_fila_idx on public.xml_nfe_monitor (proxima_consulta) where ativo;

create table if not exists public.xml_nfe_notas (
  org_id          uuid not null references public.organizacoes(id) on delete cascade,
  chave           text not null check (chave ~ '^[0-9]{44}$'),
  cnpj            text not null,                       -- a empresa monitorada (destinatária)
  numero          text not null default '',
  serie           text not null default '',
  emitente_cnpj   text not null default '',
  emitente_nome   text not null default '',
  emitente_uf     text not null default '',
  valor           numeric(15,2),
  emissao         timestamptz,
  situacao        text not null default 'autorizada' check (situacao in ('autorizada', 'cancelada', 'denegada')),
  completa        boolean not null default false,      -- o XML completo já veio (senão, só o resumo)
  manifestada_em  timestamptz,
  pdf             boolean not null default false,
  encontrada_em   timestamptz not null default now(),
  primary key (org_id, chave)
);
create index if not exists xml_nfe_notas_empresa_idx on public.xml_nfe_notas (org_id, cnpj, emissao desc);
alter table public.xml_nfe_notas
  add column if not exists xml_consultado_em timestamptz,
  add column if not exists xml_fora_prazo boolean not null default false;

-- Horário da consulta diária, escolhido pelo escritório (padrão 11h, horário de Brasília)
alter table public.organizacoes add column if not exists monitor_hora time not null default '11:00';

-- Próxima consulta: hoje no horário do escritório, se ainda der (e se já passou 1 hora da última consulta,
-- regra do Ambiente Nacional); senão, amanhã no mesmo horário
drop function if exists public.xml_nfe_proxima_11h();
create or replace function public.xml_nfe_proxima(p_org uuid, p_ultima timestamptz default null) returns timestamptz
language sql stable security definer set search_path = public as $$
  select case when hoje > greatest(now(), coalesce(p_ultima + interval '1 hour', now())) then hoje else hoje + interval '1 day' end
    from (select ((date_trunc('day', now() at time zone 'America/Fortaleza')
                   + coalesce((select o.monitor_hora from public.organizacoes o where o.id = p_org), time '11:00'))
                  at time zone 'America/Fortaleza') as hoje) h
$$;

-- O escritório trocou o horário: as próximas consultas passam para o horário novo
create or replace function public.xml_nfe_reagendar(p_org uuid) returns integer
language plpgsql security definer set search_path = public as $$
declare n integer;
begin
  update public.xml_nfe_monitor set proxima_consulta = public.xml_nfe_proxima(org_id, ultima_consulta)
   where org_id = p_org and ativo and status <> 'processando';
  get diagnostics n = row_count;
  return n;
end $$;

-- Fila do robô: empresas cuja consulta venceu, com o certificado A1 dela (ou o da matriz, mesma raiz do CNPJ:
-- o Ambiente Nacional só entrega ao próprio interessado) e as notas que ainda esperam o XML completo
drop function if exists public.xml_nfe_pegar_monitor(text, integer);
create or replace function public.xml_nfe_pegar_monitor(p_robo text, p_max integer default 5)
returns table (id uuid, cnpj text, nome text, codigo text, ciencia boolean, ultimo_nsu bigint, org_nome text,
               certificado_cnpj text, pfx_cifrado text, senha_cifrada text, pendentes jsonb)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_ids uuid[];
begin
  update public.xml_nfe_monitor set status = 'fila', iniciado_em = null, robo = null
   where status = 'processando' and iniciado_em < now() - interval '90 minutes';

  update public.xml_nfe_monitor m set status = 'certificado', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Sem certificado A1 desta empresa (nem da matriz). Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8));

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfe_monitor m
     where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfe_monitor set status = 'processando', iniciado_em = now(), robo = p_robo where xml_nfe_monitor.id = any(v_ids);

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.ciencia, m.ultimo_nsu, o.nome, c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('chave', n.chave, 'manifestada', f.manifestada)
                                    order by n.xml_consultado_em nulls first, n.encontrada_em desc, n.chave)
                     from (values (true), (false)) f(manifestada)
                     cross join lateral (
                       select n.chave, n.xml_consultado_em, n.encontrada_em from public.xml_nfe_notas n
                        where n.org_id = m.org_id and n.cnpj = m.cnpj and not n.completa and n.situacao = 'autorizada'
                          and not n.xml_fora_prazo and (n.manifestada_em is not null) = f.manifestada
                          and n.encontrada_em > now() - interval '90 days'
                        order by n.xml_consultado_em nulls first, n.encontrada_em desc, n.chave limit 100
                     ) n), '[]'::jsonb)
    from public.xml_nfe_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8)
       order by (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
end $$;

-- O robô devolve a consulta: grava as notas (sem perder o que já se sabia) e marca a próxima consulta
-- (o horário do escritório no dia seguinte, ou daqui a p_espera_minutos quando o Ambiente Nacional pediu para esperar)
drop function if exists public.xml_nfe_concluir(uuid, bigint, bigint, jsonb, text, text, integer);
create or replace function public.xml_nfe_concluir(p_id uuid, p_ultimo_nsu bigint, p_max_nsu bigint, p_notas jsonb,
                                                  p_status text, p_mensagem text, p_espera_minutos integer default 0)
returns integer
language plpgsql security definer set search_path = public as $$
declare
  m public.xml_nfe_monitor;
  v_novas integer := 0;
begin
  select * into m from public.xml_nfe_monitor where id = p_id;
  if not found then return 0; end if;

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
    iniciado_em = null, robo = null
  where id = p_id;
  return v_novas;
end $$;

-- "Consultar agora" do portal: antecipa a consulta, respeitando 1 hora desde a última (regra do Ambiente Nacional)
create or replace function public.xml_nfe_consultar_agora(p_id uuid) returns timestamptz
language plpgsql security definer set search_path = public as $$
declare v timestamptz;
begin
  update public.xml_nfe_monitor
     set proxima_consulta = greatest(now(), coalesce(ultima_consulta + interval '1 hour', now())),
         status = case when status = 'processando' then status else 'fila' end
   where id = p_id and ativo and status <> 'processando'
     and (org_id = (select public.minha_org()) or public.sou_admin())
  returning proxima_consulta into v;
  return v;
end $$;

alter table public.xml_nfe_monitor enable row level security;
alter table public.xml_nfe_notas   enable row level security;
drop policy if exists xml_nfe_monitor_ler on public.xml_nfe_monitor;
create policy xml_nfe_monitor_ler on public.xml_nfe_monitor for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));
drop policy if exists xml_nfe_notas_ler on public.xml_nfe_notas;
create policy xml_nfe_notas_ler on public.xml_nfe_notas for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));

-- Totais do Monitor Fiscal agrupados por escritório e empresa, sob a RLS das notas.
create or replace function public.xml_nfe_resumo_monitor(p_inicio timestamptz, p_fim timestamptz)
returns jsonb language sql stable security invoker set search_path = '' as $$
  select coalesce(jsonb_agg(to_jsonb(resumo)), '[]'::jsonb)
  from (
    select org_id, cnpj, count(*) as "notasEncontradas",
      count(*) filter (where no_mes) as "notasMes",
      coalesce(sum(valor) filter (where no_mes), 0) as "comprasMes"
    from (
      select org_id, cnpj, valor, situacao = 'autorizada' and emissao >= p_inicio and emissao < p_fim as no_mes
      from public.xml_nfe_notas
    ) notas
    group by org_id, cnpj
  ) resumo
$$;
revoke execute on function public.xml_nfe_resumo_monitor(timestamptz, timestamptz) from public, anon;
grant execute on function public.xml_nfe_resumo_monitor(timestamptz, timestamptz) to authenticated;

revoke all on function public.xml_nfe_pegar_monitor(text, integer) from public, anon, authenticated;
grant execute on function public.xml_nfe_pegar_monitor(text, integer) to service_role;
revoke all on function public.xml_nfe_concluir(uuid, bigint, bigint, jsonb, text, text, integer) from public, anon, authenticated;
grant execute on function public.xml_nfe_concluir(uuid, bigint, bigint, jsonb, text, text, integer) to service_role;
revoke all on function public.xml_nfe_reagendar(uuid) from public, anon, authenticated;
grant execute on function public.xml_nfe_reagendar(uuid) to service_role;
revoke all on function public.xml_nfe_proxima(uuid, timestamptz) from public, anon, authenticated;
grant execute on function public.xml_nfe_proxima(uuid, timestamptz) to service_role;
revoke all on function public.xml_nfe_consultar_agora(uuid) from public, anon;
grant execute on function public.xml_nfe_consultar_agora(uuid) to authenticated;

-- avisa a API (PostgREST) para reler as tabelas e funções novas
notify pgrst, 'reload schema';

-- Cadastro MEI por CNPJ, integração NFS-e e reprocessamento
-- Executar antes de publicar o portal e reiniciar o robô atualizado. Reaplicável, sem apagar histórico.
begin;

create table if not exists public.xml_mei_cadastros (
  org_id uuid not null references public.organizacoes(id) on delete cascade,
  cnpj text not null check (cnpj ~ '^[0-9]{14}$'),
  nome text not null,
  ativo boolean not null default true,
  inicio_atividade date not null,
  inicio_mei date not null,
  fim_mei date,
  atualizado_por uuid references auth.users(id) on delete set null,
  atualizado_em timestamptz not null default now(),
  primary key (org_id, cnpj),
  check (inicio_mei >= date_trunc('month', inicio_atividade)::date),
  check (fim_mei is null or fim_mei >= inicio_mei)
);
create table if not exists public.xml_mei_nfse_meses (
  org_id uuid not null references public.organizacoes(id) on delete cascade,
  cnpj text not null check (cnpj ~ '^[0-9]{14}$'),
  competencia date not null check (extract(day from competencia) = 1),
  valor numeric(14,2) not null check (valor >= 0),
  quantidade integer not null check (quantidade >= 0),
  tarefa_id uuid references public.xml_tarefas(id) on delete set null,
  iniciado_em timestamptz not null,
  consultado_em timestamptz not null default now(),
  primary key (org_id, cnpj, competencia)
);
alter table public.xml_mei_cadastros enable row level security;
alter table public.xml_mei_nfse_meses enable row level security;
revoke all on public.xml_mei_cadastros, public.xml_mei_nfse_meses from anon, authenticated;
grant select on public.xml_mei_cadastros, public.xml_mei_nfse_meses to authenticated;
grant all on public.xml_mei_cadastros, public.xml_mei_nfse_meses to service_role;
drop policy if exists xml_mei_cadastros_ler on public.xml_mei_cadastros;
create policy xml_mei_cadastros_ler on public.xml_mei_cadastros for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));
drop policy if exists xml_mei_nfse_meses_ler on public.xml_mei_nfse_meses;
create policy xml_mei_nfse_meses_ler on public.xml_mei_nfse_meses for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));

-- Mantém os ajustes antigos por IE e aceita CNPJ para prestadoras e carteiras unificadas.
alter table public.xml_mei_ajustes drop constraint if exists xml_mei_ajustes_ie_check;
alter table public.xml_mei_ajustes add constraint xml_mei_ajustes_ie_check check (ie ~ '^([0-9]{9}|[0-9]{14})$');

-- O vínculo empresa/escritório vem da tarefa. Um PATCH final grava tarefa e faturamento atomicamente.
create or replace function public.xml_mei_nfse_da_tarefa() returns trigger
language plpgsql security definer set search_path = public as $$
declare
  v_cnpj text; v_comp date; v_mes jsonb; v_data date; v_inicio timestamptz;
begin
  if new.nfse_empresa_id is null or new.status not in ('concluido', 'sem_notas')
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
revoke all on function public.xml_mei_nfse_da_tarefa() from public, anon, authenticated;
drop trigger if exists xml_mei_nfse_finalizada on public.xml_tarefas;
create trigger xml_mei_nfse_finalizada after update of status, detalhes on public.xml_tarefas
  for each row execute function public.xml_mei_nfse_da_tarefa();

-- Cria agendamentos normais na fila existente. A transação evita cliques concorrentes duplicados.
create or replace function public.xml_mei_reprocessar(p_org uuid, p_documento text, p_competencia date)
returns jsonb language plpgsql security definer set search_path = public as $$
declare
  v_cnpj text; v_empresa record; v_nfse record; v_ag uuid; v_ids uuid[] := '{}'; v_ativo uuid; v_criados integer := 0;
begin
  if not coalesce(public.sou_admin() or (p_org = public.minha_org() and public.meu_papel() = 'gestor'), false) then
    raise exception 'Somente gestor ou administrador pode reprocessar';
  end if;
  if p_documento is null or p_documento !~ '^([0-9]{9}|[0-9]{14})$' or p_competencia is null
     or p_competencia < '2018-01-01'::date or extract(day from p_competencia) <> 1
     or p_competencia > date_trunc('month', now() at time zone 'America/Sao_Paulo')::date then
    raise exception 'Escolha uma competência válida, já iniciada';
  end if;
  select e.cnpj into v_cnpj from public.xml_empresas e where e.org_id = p_org and e.ie = p_documento limit 1;
  if length(p_documento) = 14 then v_cnpj := p_documento; end if;
  if not exists (select 1 from public.organizacoes where id = p_org and ativo) then raise exception 'Escritório inativo'; end if;
  if not (exists (select 1 from public.xml_mei_cadastros c where c.org_id = p_org and c.cnpj = v_cnpj and c.ativo
                   and p_competencia >= c.inicio_mei and (c.fim_mei is null or p_competencia <= c.fim_mei))
      or (not exists (select 1 from public.xml_mei_cadastros c where c.org_id = p_org and c.cnpj = v_cnpj)
          and exists (select 1 from public.xml_empresas e where e.org_id = p_org
                       and (e.ie = p_documento or e.cnpj = v_cnpj) and 'mei' = any(e.tipos)))) then
    raise exception 'Empresa não acompanhada como MEI nessa competência';
  end if;
  perform pg_advisory_xact_lock(hashtextextended(p_org::text || '|' || coalesce(v_cnpj, p_documento) || '|' || p_competencia::text, 0));
  select * into v_nfse from public.xml_nfse_empresas where org_id = p_org and cnpj = v_cnpj;
  if v_nfse.id is not null then
    select t.agendamento_id into v_ativo from public.xml_tarefas t join public.xml_agendamentos a on a.id=t.agendamento_id
      where t.org_id=p_org and t.nfse_empresa_id=v_nfse.id and a.competencia=p_competencia
        and t.status in ('pendente','processando') order by t.criado_em desc limit 1;
    if v_ativo is not null then
      v_ids := array_append(v_ids, v_ativo);
    else
    if not exists (select 1 from public.xml_nfse_certificados c where c.org_id = p_org
        and (c.procurador or (length(c.cnpj) = 14 and left(c.cnpj,8) = left(v_cnpj,8)))
        and (c.validade is null or c.validade > now())) then
      raise exception 'Cadastre um certificado A1 válido para reprocessar as NFS-e';
    end if;
    insert into public.xml_agendamentos (org_id, criado_por, competencia, total, origem, nome_arquivo)
      values (p_org, auth.uid(), p_competencia, 1, 'nfse', 'Reprocessamento MEI') returning id into v_ag;
    insert into public.xml_tarefas (org_id, agendamento_id, nfse_empresa_id, ie, nome, codigo, tipos)
      values (p_org, v_ag, v_nfse.id, v_cnpj, v_nfse.nome, v_nfse.codigo, array['nfse_emitidas']);
    v_ids := array_append(v_ids, v_ag); v_criados := v_criados + 1;
    end if;
  end if;
  for v_empresa in select e.* from public.xml_empresas e where e.org_id = p_org
    and (e.ie = p_documento or (e.cnpj = v_cnpj and ('mei' = any(e.tipos) or exists (select 1 from public.xml_mei_cadastros c where c.org_id = p_org and c.cnpj = v_cnpj and c.ativo)))) loop
    select t.agendamento_id into v_ativo from public.xml_tarefas t join public.xml_agendamentos a on a.id=t.agendamento_id
      where t.org_id=p_org and t.empresa_id=v_empresa.id and 'mei'=any(t.tipos) and a.competencia=p_competencia
        and t.status in ('pendente','processando') order by t.criado_em desc limit 1;
    if v_ativo is not null then
      v_ids := array_append(v_ids, v_ativo);
      continue;
    end if;
    if not exists (select 1 from public.xml_acessos c where c.id = v_empresa.acesso_id and c.org_id = p_org) then
      raise exception 'Cadastre o login ATF para reprocessar o Dossiê MEI';
    end if;
    insert into public.xml_agendamentos (org_id, criado_por, competencia, total, nome_arquivo)
      values (p_org, auth.uid(), p_competencia, 1, 'Reprocessamento MEI') returning id into v_ag;
    insert into public.xml_tarefas (org_id, agendamento_id, empresa_id, ie, nome, codigo, tipos)
      values (p_org, v_ag, v_empresa.id, v_empresa.ie, v_empresa.nome, v_empresa.codigo, array['mei']);
    v_ids := array_append(v_ids, v_ag); v_criados := v_criados + 1;
  end loop;
  if cardinality(v_ids) = 0 then raise exception 'Cadastre a empresa na NFS-e ou na SEFAZ antes de reprocessar'; end if;
  return jsonb_build_object('agendamentos', v_ids, 'existente', v_criados = 0);
end $$;
revoke all on function public.xml_mei_reprocessar(uuid, text, date) from public, anon;
grant execute on function public.xml_mei_reprocessar(uuid, text, date) to authenticated;

-- A definição atualizada da fila NFS-e é acrescentada abaixo.

create or replace function public.xml_nfse_pegar_lote(p_robo text, p_max integer default 10)
returns table (id uuid, cnpj text, nome text, codigo text, tipos text[], data_inicio date, data_fim date,
               certificado_cnpj text, pfx_cifrado text, senha_cifrada text, org_nome text, procurador boolean, mei boolean)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_ids uuid[];
begin
  update public.xml_tarefas set status = 'pendente', iniciado_em = null, robo = null
   where xml_tarefas.status = 'processando' and xml_tarefas.nfse_empresa_id is not null
     and xml_tarefas.iniciado_em < now() - interval '90 minutes';

  -- empresa apagada depois do agendamento
  update public.xml_tarefas t set status = 'erro', concluido_em = now(),
         mensagem = 'Empresa removida do cadastro da NFS-e; envie a planilha de novo.'
   where t.status = 'pendente' and t.nfse_empresa_id is null
     and exists (select 1 from public.xml_agendamentos a where a.id = t.agendamento_id and a.origem = 'nfse');

  -- sem certificado para o CNPJ, nem para a matriz, nem do escritório (procuração)
  update public.xml_tarefas t set status = 'certificado', concluido_em = now(),
         mensagem = 'Sem certificado A1 que sirva para este CNPJ (nem o escolhido no agendamento, nem o da matriz, nem o do escritório com procuração). Cadastre em Certificados e agende de novo.'
   where t.status = 'pendente'
     and exists (select 1 from public.xml_agendamentos a where a.id = t.agendamento_id and a.origem = 'nfse'
                  and a.executar_em <= now())
     and exists (select 1 from public.xml_nfse_empresas e
                   join public.xml_agendamentos a on a.id = t.agendamento_id
                  where e.id = t.nfse_empresa_id
                    and not exists (select 1 from public.xml_nfse_certificados c
                                     where c.org_id = e.org_id
                                       and (a.certificado_id is null or c.id = a.certificado_id)
                                       and ((length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8)) or c.procurador)));

  select array_agg(x.id) into v_ids from (
    select t.id
      from public.xml_tarefas t
      join public.xml_agendamentos a on a.id = t.agendamento_id
     where t.status = 'pendente' and a.origem = 'nfse' and a.executar_em <= now() and t.nfse_empresa_id is not null
     order by a.executar_em, t.criado_em
     limit greatest(1, least(p_max, 50))
     for update of t skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_tarefas set status = 'processando', iniciado_em = now(), robo = p_robo where xml_tarefas.id = any(v_ids);

  return query
  select t.id, e.cnpj, t.nome, t.codigo, t.tipos, a.data_inicio, a.data_fim, c.cnpj, c.pfx_cifrado, c.senha_cifrada, o.nome,
         c.procurador,
         -- MEI na planilha da SEFAZ (mesmo CNPJ, mesmo escritório): a NFS-e sai com o ano todo na primeira vez
         (exists (select 1 from public.xml_mei_cadastros m where m.org_id = e.org_id and m.cnpj = e.cnpj and m.ativo and a.competencia >= m.inicio_mei and (m.fim_mei is null or a.competencia <= m.fim_mei)) or (not exists (select 1 from public.xml_mei_cadastros m where m.org_id = e.org_id and m.cnpj = e.cnpj) and exists (select 1 from public.xml_empresas s where s.org_id = e.org_id and s.cnpj = e.cnpj and 'mei' = any(s.tipos))))
    from public.xml_tarefas t
    join public.organizacoes o on o.id = t.org_id
    join public.xml_agendamentos a on a.id = t.agendamento_id
    join public.xml_nfse_empresas e on e.id = t.nfse_empresa_id
    cross join lateral (
      -- o da própria empresa, senão o da matriz (mesma raiz), senão o do escritório (procuração)
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada, (c.cnpj <> e.cnpj and not (length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8))) as procurador
        from public.xml_nfse_certificados c
       where c.org_id = e.org_id and (a.certificado_id is null or c.id = a.certificado_id)  -- o escolhido no agendamento
         and ((length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8)) or c.procurador)
       order by (c.cnpj = e.cnpj) desc, (length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8)) desc,
                (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where t.id = any(v_ids)
   order by t.criado_em;
end $$;
commit;

-- CNPJá pública: cache mínimo e limite global
-- Dados públicos mínimos, compartilhados somente no backend. Nenhuma credencial da CNPJá.
create table if not exists public.xml_cnpja_cache (
  cnpj text primary key check (cnpj ~ '^[0-9]{14}$'),
  dados jsonb,
  consultado_em timestamptz,
  reserva uuid,
  reserva_ate timestamptz,
  check ((dados is null) = (consultado_em is null))
);
create table if not exists public.xml_cnpja_controle (
  id boolean primary key default true check (id),
  ultima_consulta timestamptz,
  bloqueado_ate timestamptz
);
insert into public.xml_cnpja_controle (id) values (true) on conflict do nothing;
alter table public.xml_cnpja_cache enable row level security;
alter table public.xml_cnpja_controle enable row level security;
revoke all on public.xml_cnpja_cache, public.xml_cnpja_controle from public, anon, authenticated;
grant all on public.xml_cnpja_cache, public.xml_cnpja_controle to service_role;

-- Serializa todas as instâncias do portal: espaçamento de 13s, no máximo 5 chamadas/60s.
-- Reserva por CNPJ impede que cliques concorrentes consultem a mesma empresa duas vezes.
create or replace function public.xml_cnpja_reservar(p_cnpj text, p_forcar boolean default false)
returns jsonb language plpgsql security definer set search_path = public as $$
declare
  v_cache public.xml_cnpja_cache; v_controle public.xml_cnpja_controle;
  v_agora timestamptz := clock_timestamp(); v_ate timestamptz; v_token uuid;
begin
  if p_cnpj is null or p_cnpj !~ '^[0-9]{14}$' then raise exception 'CNPJ inválido'; end if;
  perform pg_advisory_xact_lock(hashtextextended('xml_cnpja_publica',0));
  v_agora := clock_timestamp();
  insert into public.xml_cnpja_cache (cnpj) values (p_cnpj) on conflict do nothing;
  select * into v_cache from public.xml_cnpja_cache where cnpj=p_cnpj;
  -- O botão de atualização também respeita um intervalo mínimo de 5 minutos para o mesmo CNPJ.
  if v_cache.dados is not null and v_cache.consultado_em > v_agora - (case when p_forcar then interval '5 minutes' else interval '7 days' end) then
    return jsonb_build_object('status','cache','dados',v_cache.dados,'consultado_em',v_cache.consultado_em);
  end if;
  if v_cache.reserva_ate > v_agora then
    return jsonb_build_object('status','aguardar','segundos',greatest(1,ceil(extract(epoch from v_cache.reserva_ate-v_agora))));
  end if;
  select * into v_controle from public.xml_cnpja_controle where id=true;
  v_ate := greatest(v_controle.ultima_consulta+interval '13 seconds',v_controle.bloqueado_ate);
  if v_ate > v_agora then
    return jsonb_build_object('status','aguardar','segundos',greatest(1,ceil(extract(epoch from v_ate-v_agora))));
  end if;
  v_token := gen_random_uuid();
  update public.xml_cnpja_cache set reserva=v_token,reserva_ate=v_agora+interval '25 seconds' where cnpj=p_cnpj;
  update public.xml_cnpja_controle set ultima_consulta=v_agora where id=true;
  return jsonb_build_object('status','consultar','token',v_token,'dados',v_cache.dados,'consultado_em',v_cache.consultado_em);
end $$;

create or replace function public.xml_cnpja_finalizar(p_cnpj text, p_token uuid, p_dados jsonb default null, p_bloqueio integer default 0)
returns boolean language plpgsql security definer set search_path = public as $$
declare v_n integer;
begin
  if p_dados is not null and (jsonb_typeof(p_dados)<>'object' or (p_dados->>'cnpj') is distinct from p_cnpj) then
    raise exception 'Dados não correspondem ao CNPJ reservado';
  end if;
  perform pg_advisory_xact_lock(hashtextextended('xml_cnpja_publica',0));
  update public.xml_cnpja_cache set dados=coalesce(p_dados,dados),
    consultado_em=case when p_dados is null then consultado_em else clock_timestamp() end,
    reserva=null,reserva_ate=null where cnpj=p_cnpj and reserva=p_token;
  get diagnostics v_n = row_count;
  if v_n=0 then return false; end if;
  if p_bloqueio>0 then
    update public.xml_cnpja_controle set bloqueado_ate=greatest(bloqueado_ate,clock_timestamp()+make_interval(secs=>least(p_bloqueio,3600))) where id=true;
  end if;
  return true;
end $$;
revoke all on function public.xml_cnpja_reservar(text,boolean) from public,anon,authenticated;
revoke all on function public.xml_cnpja_finalizar(text,uuid,jsonb,integer) from public,anon,authenticated;
grant execute on function public.xml_cnpja_reservar(text,boolean) to service_role;
grant execute on function public.xml_cnpja_finalizar(text,uuid,jsonb,integer) to service_role;
begin;

-- Complemento nacional para MEIs agendados no ATF. A execução normal da fila
-- informa ausência de certificado/procuração; falhas nunca viram receita zero.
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
  if not ('mei' = any(new.tipos) or exists (
    select 1 from public.xml_mei_cadastros m where m.org_id = new.org_id and m.cnpj = v_empresa.cnpj
      and m.ativo and v_ag.competencia >= m.inicio_mei and (m.fim_mei is null or v_ag.competencia <= m.fim_mei)
  )) then return new; end if;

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
  if exists (
    select 1 from public.xml_tarefas t join public.xml_agendamentos a on a.id = t.agendamento_id
      where t.org_id = new.org_id and t.nfse_empresa_id = v_nfse and a.origem = 'nfse'
        and 'nfse_emitidas' = any(t.tipos) and t.status in ('pendente', 'processando')
        and a.competencia >= v_ag.competencia and date_trunc('year', a.competencia) = date_trunc('year', v_ag.competencia)
        and a.executar_em <= v_ag.executar_em
  ) then return new; end if;

  insert into public.xml_agendamentos(org_id, criado_por, competencia, executar_em, total, origem, nome_arquivo)
    values (new.org_id, v_ag.criado_por, v_ag.competencia, v_ag.executar_em, 1, 'nfse', 'Complemento NFS-e do MEI (ATF)') returning id into v_novo;
  insert into public.xml_tarefas(org_id, agendamento_id, nfse_empresa_id, ie, nome, codigo, tipos)
    values (new.org_id, v_novo, v_nfse, v_empresa.cnpj, v_empresa.nome, v_empresa.codigo, array['nfse_emitidas']);
  return new;
end $$;
revoke all on function public.xml_mei_agendar_nfse_atf() from public, anon, authenticated;
drop trigger if exists xml_mei_complemento_nfse_atf on public.xml_tarefas;
create trigger xml_mei_complemento_nfse_atf after insert on public.xml_tarefas
  for each row execute function public.xml_mei_agendar_nfse_atf();

commit;
begin;
alter table public.xml_agendamentos add column if not exists reprocessamento_de uuid references public.xml_agendamentos(id) on delete set null;
alter table public.xml_agendamentos add column if not exists reprocessamento_automatico boolean not null default false;
create unique index if not exists xml_agendamentos_reprocessamento_unico on public.xml_agendamentos(reprocessamento_de) where reprocessamento_de is not null;

-- Mesma classificação de situacaoTarefa: preserva os serviços já concluídos ou sem movimento.
create or replace function public.xml_tipos_com_erro(p_status text, p_tipos text[], p_detalhes jsonb)
returns text[] language sql immutable security invoker set search_path = public as $$
  select coalesce(array_agg(subtipo order by pos,subpos), '{}') from unnest(p_tipos) with ordinality u(tipo,pos)
  cross join lateral unnest(case when tipo='cte' then array['cte_rem','cte_dest'] else array[tipo] end) with ordinality s(subtipo,subpos)
  where p_status not in ('pendente','processando','cancelado') and case
      when coalesce(p_detalhes->subtipo->>'situacao','') not in ('','fila','andamento','aguardando')
        then p_detalhes->subtipo->>'situacao' = 'erro'
      when coalesce((p_detalhes->subtipo->>'arquivos')::int,0)>0 or coalesce((p_detalhes->subtipo->>'repetidos')::int,0)>0 then false
      when coalesce((p_detalhes->subtipo->>'sem_notas')::boolean,false) or p_status='sem_notas' then false
      else true end;
$$;
revoke all on function public.xml_tipos_com_erro(text,text[],jsonb) from public, anon, authenticated;
grant execute on function public.xml_tipos_com_erro(text,text[],jsonb) to service_role;

create or replace function public.xml_proxima_22h(p_agora timestamptz) returns timestamptz
language sql immutable security invoker set search_path = public as $$
  select (date_trunc('day', local) + interval '22 hours'
    + case when local::time >= time '22:00' then interval '1 day' else interval '0 days' end)
    at time zone 'America/Sao_Paulo' from (select p_agora at time zone 'America/Sao_Paulo' as local) h;
$$;
revoke all on function public.xml_proxima_22h(timestamptz) from public, anon, authenticated;
grant execute on function public.xml_proxima_22h(timestamptz) to service_role;

-- Interna: nunca exposta ao navegador. A transação preserva o histórico original.
create or replace function public.xml_criar_reprocessamento_sefaz(p_id uuid, p_automatico boolean)
returns uuid language plpgsql security invoker set search_path = public as $$
declare v_ag record; v_id uuid; v_total int; v_executar timestamptz;
begin
  perform pg_advisory_xact_lock(hashtextextended('reprocessar-sefaz:' || p_id::text,0));
  select * into v_ag from public.xml_agendamentos where id=p_id and origem='sefaz';
  if not found then return null; end if;
  select id into v_id from public.xml_agendamentos where reprocessamento_de=p_id;
  if found then return v_id; end if;
  if p_automatico and (v_ag.reprocessamento_de is not null or v_ag.reprocessamento_automatico) then return null; end if;
  if exists(select 1 from public.xml_tarefas where agendamento_id=p_id and status in ('pendente','processando')) then return null; end if;
  select count(*) into v_total from public.xml_tarefas t
    where t.agendamento_id=p_id and t.org_id=v_ag.org_id and t.empresa_id is not null
      and cardinality(public.xml_tipos_com_erro(t.status,t.tipos,t.detalhes))>0;
  if v_total=0 or (p_automatico and v_total<15) then return null; end if;
  if p_automatico then
    v_executar := public.xml_proxima_22h(now());
  else v_executar:=now(); end if;
  insert into public.xml_agendamentos(org_id,criado_por,competencia,executar_em,total,origem,nome_arquivo,reprocessamento_de,reprocessamento_automatico)
    values(v_ag.org_id,v_ag.criado_por,v_ag.competencia,v_executar,v_total,'sefaz',
      case when p_automatico then 'Reprocessamento automático de erros' else 'Reprocessamento de erros' end,p_id,p_automatico) returning id into v_id;
  insert into public.xml_tarefas(org_id,agendamento_id,empresa_id,ie,nome,codigo,tipos)
    select t.org_id,v_id,t.empresa_id,t.ie,t.nome,t.codigo,public.xml_tipos_com_erro(t.status,t.tipos,t.detalhes)
      from public.xml_tarefas t where t.agendamento_id=p_id and t.org_id=v_ag.org_id and t.empresa_id is not null
        and cardinality(public.xml_tipos_com_erro(t.status,t.tipos,t.detalhes))>0;
  return v_id;
end $$;
revoke all on function public.xml_criar_reprocessamento_sefaz(uuid,boolean) from public, anon, authenticated;
grant execute on function public.xml_criar_reprocessamento_sefaz(uuid,boolean) to service_role;

create or replace function public.xml_reprocessar_erros_sefaz(p_id uuid)
returns uuid language plpgsql security definer set search_path = public as $$
declare v_org uuid; v_id uuid;
begin
  select org_id into v_org from public.xml_agendamentos where id=p_id and origem='sefaz';
  if v_org is null or not exists(select 1 from public.perfis p where p.id=auth.uid() and p.ativo
    and (p.papel='admin' or (p.papel in ('gestor','usuario') and p.org_id=v_org and exists(select 1 from public.organizacoes o where o.id=v_org and o.ativo)))) then
    raise exception 'Sem permissão para reprocessar este agendamento';
  end if;
  v_id:=public.xml_criar_reprocessamento_sefaz(p_id,false);
  if v_id is null then raise exception 'Aguarde o término do agendamento; é necessário haver empresas cadastradas com erro'; end if;
  return v_id;
end $$;
revoke all on function public.xml_reprocessar_erros_sefaz(uuid) from public, anon;
grant execute on function public.xml_reprocessar_erros_sefaz(uuid) to authenticated;

create or replace function public.xml_reprocessar_sefaz_automatico() returns trigger
language plpgsql security invoker set search_path = public as $$
begin
  if new.status not in ('pendente','processando') then
    perform public.xml_criar_reprocessamento_sefaz(new.agendamento_id,true);
  end if;
  return new;
end $$;
revoke all on function public.xml_reprocessar_sefaz_automatico() from public, anon, authenticated;
drop trigger if exists xml_sefaz_reprocessar_automatico on public.xml_tarefas;
create trigger xml_sefaz_reprocessar_automatico after update of status,detalhes on public.xml_tarefas
  for each row execute function public.xml_reprocessar_sefaz_automatico();
commit;
begin;
-- RPC interna do backend: cria todo o intervalo na mesma transação.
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
revoke all on function public.xml_agendar_periodo(uuid,uuid,date,date,timestamptz,text,text,jsonb,uuid) from public,anon,authenticated;
grant execute on function public.xml_agendar_periodo(uuid,uuid,date,date,timestamptz,text,text,jsonb,uuid) to service_role;

-- Metadados de acompanhamento; as políticas RLS existentes continuam isolando organizações.
grant select (id,competencia,origem) on public.xml_agendamentos to authenticated;

-- Usa a autorização e as regras por competência já existentes; qualquer falha desfaz todo o intervalo.
create or replace function public.xml_mei_reprocessar_periodo(p_org uuid,p_documento text,p_inicio date,p_fim date)
returns jsonb language plpgsql security invoker set search_path = public as $$
declare v_mes date; v_r jsonb; v_ids uuid[]:='{}'; v_id uuid; v_existente boolean:=true;
begin
  if p_inicio is null or p_fim is null or p_inicio>p_fim or extract(day from p_inicio)<>1 or extract(day from p_fim)<>1
    or p_inicio<date '2018-01-01' or p_fim>date_trunc('month',now() at time zone 'America/Sao_Paulo')::date then raise exception 'Período inválido'; end if;
  for v_mes in select d::date from generate_series(p_inicio,p_fim,interval '1 month') d loop
    v_r:=public.xml_mei_reprocessar(p_org,p_documento,v_mes);
    v_existente:=v_existente and (v_r->>'existente')::boolean;
    for v_id in select value::uuid from jsonb_array_elements_text(v_r->'agendamentos') loop
      if not(v_id=any(v_ids)) then v_ids:=array_append(v_ids,v_id); end if;
    end loop;
  end loop;
  return jsonb_build_object('agendamentos',v_ids,'existente',v_existente,'consultas',(
    select coalesce(jsonb_agg(jsonb_build_object('id',a.id,'competencia',a.competencia,'origem',a.origem) order by a.competencia,a.origem),'[]'::jsonb)
    from public.xml_agendamentos a where a.id=any(v_ids)));
end $$;
revoke all on function public.xml_mei_reprocessar_periodo(uuid,text,date,date) from public,anon;
grant execute on function public.xml_mei_reprocessar_periodo(uuid,text,date,date) to authenticated;
commit;

-- Descoberta cadastral e decisões de acompanhamento MEI
begin;

-- A decisão do escritório existe mesmo sem datas suficientes para um cadastro fiscal.
create table if not exists public.xml_mei_acompanhamento (
  org_id uuid not null references public.organizacoes(id) on delete cascade,
  cnpj text not null check (cnpj ~ '^[0-9]{14}$'),
  estado text not null check (estado in ('ativo','pausado','ignorado')),
  origem text not null default 'manual', motivo text not null default '',
  versao bigint not null default 1,
  atualizado_por uuid references auth.users(id) on delete set null,
  atualizado_em timestamptz not null default now(),
  primary key(org_id,cnpj)
);
alter table public.xml_mei_cadastros add column if not exists origem text not null default 'manual';
create table if not exists public.xml_mei_historico (
  id bigint generated always as identity primary key,
  org_id uuid not null references public.organizacoes(id) on delete cascade, cnpj text not null,
  antes jsonb, depois jsonb not null, cadastro jsonb,
  usuario_id uuid references auth.users(id) on delete set null, criado_em timestamptz not null default now()
);
create table if not exists public.xml_mei_sincronizacoes (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references public.organizacoes(id) on delete cascade,
  origem text not null check (origem in ('manual','automatico','indicacao','periodico')),
  estado text not null default 'aberto' check (estado in ('aberto','concluido')),
  solicitado_por uuid references auth.users(id) on delete set null,
  criado_em timestamptz not null default now()
);
create unique index if not exists xml_mei_lote_aberto on public.xml_mei_sincronizacoes(org_id,origem) where estado='aberto';
create index if not exists xml_mei_lote_org on public.xml_mei_sincronizacoes(org_id,criado_em desc);
create table if not exists public.xml_mei_sincronizacao_itens (
  id uuid primary key default gen_random_uuid(),
  lote_id uuid not null references public.xml_mei_sincronizacoes(id) on delete cascade,
  org_id uuid not null references public.organizacoes(id) on delete cascade,
  cnpj text not null check (cnpj ~ '^[0-9]{14}$'), nome text not null,
  resultado text not null default 'pendente' check (resultado in ('pendente','processando','elegivel','incluido','acompanhado','nao_mei','revisar','dispensado','erro')),
  mensagem text not null default '', dados jsonb, consultado_em timestamptz,
  decisao_versao bigint not null default 0,
  reserva uuid, reserva_ate timestamptz, tentativas integer not null default 0,
  proxima_tentativa timestamptz not null default now(), criado_em timestamptz not null default now(),
  concluido_em timestamptz, unique(lote_id,cnpj)
);
create index if not exists xml_mei_item_fila on public.xml_mei_sincronizacao_itens(proxima_tentativa,criado_em) where resultado in ('pendente','processando');
create index if not exists xml_mei_item_org on public.xml_mei_sincronizacao_itens(org_id,cnpj,criado_em desc);
create table if not exists public.xml_mei_worker (
  id boolean primary key default true check(id), ultimo_sinal timestamptz not null default now()
);

-- Somente leitura por sessão; alterações passam pelas operações autorizadas do servidor.
alter table public.xml_mei_acompanhamento enable row level security;
alter table public.xml_mei_historico enable row level security;
alter table public.xml_mei_sincronizacoes enable row level security;
alter table public.xml_mei_sincronizacao_itens enable row level security;
alter table public.xml_mei_worker enable row level security;
revoke all on public.xml_mei_acompanhamento,public.xml_mei_historico,public.xml_mei_sincronizacoes,public.xml_mei_sincronizacao_itens,public.xml_mei_worker from public,anon,authenticated;
grant select on public.xml_mei_acompanhamento,public.xml_mei_historico,public.xml_mei_sincronizacoes,public.xml_mei_sincronizacao_itens,public.xml_mei_worker to authenticated;
grant all on public.xml_mei_acompanhamento,public.xml_mei_historico,public.xml_mei_sincronizacoes,public.xml_mei_sincronizacao_itens,public.xml_mei_worker to service_role;
grant usage,select on sequence public.xml_mei_historico_id_seq to service_role;
-- Dependências das RPCs invoker: não depender de grants padrão da instalação.
grant select on public.organizacoes,public.perfis,public.xml_empresas,public.xml_nfse_empresas to service_role;
grant select,insert,update on public.xml_mei_cadastros to service_role;
drop policy if exists mei_acomp_ler on public.xml_mei_acompanhamento;
create policy mei_acomp_ler on public.xml_mei_acompanhamento for select to authenticated using ((select public.sou_admin()) or org_id=(select public.minha_org()));
drop policy if exists mei_hist_ler on public.xml_mei_historico;
create policy mei_hist_ler on public.xml_mei_historico for select to authenticated using ((select public.sou_admin()) or org_id=(select public.minha_org()));
drop policy if exists mei_lote_ler on public.xml_mei_sincronizacoes;
create policy mei_lote_ler on public.xml_mei_sincronizacoes for select to authenticated using ((select public.sou_admin()) or org_id=(select public.minha_org()));
drop policy if exists mei_item_ler on public.xml_mei_sincronizacao_itens;
create policy mei_item_ler on public.xml_mei_sincronizacao_itens for select to authenticated using ((select public.sou_admin()) or org_id=(select public.minha_org()));
drop policy if exists mei_worker_ler on public.xml_mei_worker;
create policy mei_worker_ler on public.xml_mei_worker for select to authenticated using (true);

-- Migração conservadora: não consulta API nem inclui toda a carteira antiga.
insert into public.xml_mei_acompanhamento(org_id,cnpj,estado,origem,atualizado_por)
  select org_id,cnpj,case when ativo then 'ativo' else 'pausado' end,'legado',atualizado_por from public.xml_mei_cadastros
  on conflict do nothing;

create or replace function public.xml_mei_nome(p_org uuid,p_cnpj text) returns text
language sql stable security invoker set search_path=public as $$
  select nome from (select nome,0 ordem from public.xml_nfse_empresas where org_id=p_org and cnpj=p_cnpj
    union all select nome,1 from public.xml_empresas where org_id=p_org and cnpj=p_cnpj) e order by ordem limit 1
$$;
create or replace function public.xml_mei_autorizar(p_org uuid,p_usuario uuid) returns void
language plpgsql security invoker set search_path=public as $$
begin
  if not exists (select 1 from public.perfis p where p.id=p_usuario and p.ativo and
    (p.papel='admin' or (p.org_id=p_org and p.papel='gestor')))
    or not exists(select 1 from public.organizacoes where id=p_org and ativo) then
    raise exception 'Somente gestor ou administrador do escritório pode alterar o acompanhamento MEI';
  end if;
end $$;
create or replace function public.xml_mei_pode_consultar(p_org uuid,p_documento text,p_competencia date default null) returns boolean
language sql stable security invoker set search_path=public as $$
  with doc as (select case when length(p_documento)=14 then p_documento else
    (select cnpj from public.xml_empresas where org_id=p_org and ie=p_documento limit 1) end cnpj)
  select not exists(select 1 from public.xml_mei_acompanhamento a,doc d where a.org_id=p_org and a.cnpj=d.cnpj and a.estado<>'ativo')
    and not exists(select 1 from public.xml_mei_cadastros c,doc d where c.org_id=p_org and c.cnpj=d.cnpj
      and (not c.ativo or (p_competencia is not null and (p_competencia<c.inicio_mei or (c.fim_mei is not null and p_competencia>c.fim_mei)))))
$$;

create or replace function public.xml_mei_decidir(p_org uuid,p_cnpj text,p_usuario uuid,p_acao text,
  p_abertura date default null,p_inicio date default null,p_fim date default null,p_motivo text default '',p_versao bigint default null)
returns jsonb language plpgsql security invoker set search_path=public as $$
declare v_nome text; v_antes public.xml_mei_acompanhamento; v_estado text; v_cadastro public.xml_mei_cadastros;
begin
  perform public.xml_mei_autorizar(p_org,p_usuario);
  v_nome:=public.xml_mei_nome(p_org,p_cnpj);
  if v_nome is null or p_cnpj !~ '^[0-9]{14}$' then raise exception 'Empresa não encontrada neste escritório'; end if;
  perform pg_advisory_xact_lock(hashtextextended('mei:'||p_org::text||':'||p_cnpj,0));
  select * into v_antes from public.xml_mei_acompanhamento where org_id=p_org and cnpj=p_cnpj;
  if p_versao is not null and p_versao<>coalesce(v_antes.versao,0) then raise exception 'O acompanhamento mudou. Atualize a página antes de confirmar'; end if;
  if p_acao not in ('salvar','salvar_pausado','pausar','ignorar','reativar','encerrar') then raise exception 'Ação inválida'; end if;
  select * into v_cadastro from public.xml_mei_cadastros where org_id=p_org and cnpj=p_cnpj;
  if p_acao in ('salvar','salvar_pausado') then
    if p_abertura is null or p_inicio is null or p_abertura>(now() at time zone 'America/Sao_Paulo')::date
      or p_inicio<date_trunc('month',p_abertura)::date or p_inicio>date_trunc('month',now() at time zone 'America/Sao_Paulo')::date
      or extract(day from p_inicio)<>1 or (p_fim is not null and (p_fim<p_inicio or extract(day from p_fim)<>1)) then raise exception 'Confira a abertura e o período MEI'; end if;
    insert into public.xml_mei_cadastros(org_id,cnpj,nome,ativo,inicio_atividade,inicio_mei,fim_mei,atualizado_por,origem)
      values(p_org,p_cnpj,v_nome,p_acao='salvar',p_abertura,p_inicio,p_fim,p_usuario,'manual')
      on conflict(org_id,cnpj) do update set nome=excluded.nome,ativo=excluded.ativo,inicio_atividade=excluded.inicio_atividade,
        inicio_mei=excluded.inicio_mei,fim_mei=excluded.fim_mei,atualizado_por=p_usuario,atualizado_em=now(),origem='manual';
  elsif p_acao='reativar' then
    if v_cadastro.cnpj is null then raise exception 'Confira as datas no cadastro antes de reativar'; end if;
    update public.xml_mei_cadastros set ativo=true,atualizado_por=p_usuario,atualizado_em=now() where org_id=p_org and cnpj=p_cnpj;
  elsif p_acao='encerrar' then
    if v_cadastro.cnpj is null or p_fim is null or p_fim<v_cadastro.inicio_mei or extract(day from p_fim)<>1 then raise exception 'Informe o último mês MEI válido'; end if;
    update public.xml_mei_cadastros set ativo=true,fim_mei=p_fim,atualizado_por=p_usuario,atualizado_em=now(),origem='manual' where org_id=p_org and cnpj=p_cnpj;
  else
    update public.xml_mei_cadastros set ativo=false,atualizado_por=p_usuario,atualizado_em=now() where org_id=p_org and cnpj=p_cnpj;
  end if;
  v_estado:=case p_acao when 'pausar' then 'pausado' when 'salvar_pausado' then 'pausado' when 'ignorar' then 'ignorado' else 'ativo' end;
  insert into public.xml_mei_acompanhamento(org_id,cnpj,estado,origem,motivo,versao,atualizado_por)
    values(p_org,p_cnpj,v_estado,'manual',left(coalesce(p_motivo,''),240),coalesce(v_antes.versao,0)+1,p_usuario)
    on conflict(org_id,cnpj) do update set estado=excluded.estado,origem=excluded.origem,motivo=excluded.motivo,
      versao=excluded.versao,atualizado_por=p_usuario,atualizado_em=now();
  insert into public.xml_mei_historico(org_id,cnpj,antes,depois,cadastro,usuario_id)
    select p_org,p_cnpj,to_jsonb(v_antes),to_jsonb(a),to_jsonb(c),p_usuario from public.xml_mei_acompanhamento a
      left join public.xml_mei_cadastros c using(org_id,cnpj) where a.org_id=p_org and a.cnpj=p_cnpj;
  return jsonb_build_object('estado',v_estado);
end $$;

create or replace function public.xml_mei_enfileirar(p_org uuid,p_cnpj text,p_origem text,p_usuario uuid default null) returns uuid
language plpgsql security invoker set search_path=public as $$
declare v_lote uuid; v_nome text; v_doc text;
begin
  if p_origem not in ('manual','automatico','indicacao','periodico') then raise exception 'Origem inválida'; end if;
  if p_origem='manual' then perform public.xml_mei_autorizar(p_org,p_usuario); end if;
  if not exists(select 1 from public.organizacoes where id=p_org and ativo) then return null; end if;
  perform pg_advisory_xact_lock(hashtextextended('mei-fila:'||p_org::text||':'||p_origem,0));
  select id into v_lote from public.xml_mei_sincronizacoes where org_id=p_org and origem=p_origem and estado='aberto';
  if v_lote is null then
    insert into public.xml_mei_sincronizacoes(org_id,origem,solicitado_por) values(p_org,p_origem,p_usuario) returning id into v_lote;
  end if;
  for v_doc,v_nome in select distinct on(cnpj) cnpj,nome from (
      select cnpj,nome from public.xml_nfse_empresas where org_id=p_org
      union all select cnpj,nome from public.xml_empresas where org_id=p_org) e
    where cnpj ~ '^[0-9]{14}$' and (xml_mei_enfileirar.p_cnpj is null or cnpj=xml_mei_enfileirar.p_cnpj) order by cnpj,nome
  loop
    insert into public.xml_mei_sincronizacao_itens(lote_id,org_id,cnpj,nome,decisao_versao,resultado,mensagem)
      select v_lote,p_org,v_doc,v_nome,coalesce(a.versao,0),
        case when coalesce(a.estado,'ativo')<>'ativo' or coalesce(c.ativo,true)=false then 'dispensado' else 'pendente' end,
        case when coalesce(a.estado,'ativo')<>'ativo' or coalesce(c.ativo,true)=false then 'Pausa ou exclusão do escritório respeitada' else '' end
      from (select 1) x left join public.xml_mei_acompanhamento a on a.org_id=p_org and a.cnpj=v_doc
        left join public.xml_mei_cadastros c on c.org_id=p_org and c.cnpj=v_doc
      on conflict(lote_id,cnpj) do nothing;
  end loop;
  update public.xml_mei_sincronizacoes s set estado='concluido' where id=v_lote and not exists(
    select 1 from public.xml_mei_sincronizacao_itens i where i.lote_id=s.id and i.resultado in ('pendente','processando'));
  return v_lote;
end $$;

create or replace function public.xml_mei_pegar_verificacao() returns jsonb
language plpgsql security invoker set search_path=public as $$
declare v public.xml_mei_sincronizacao_itens; v_token uuid:=gen_random_uuid();
begin
  insert into public.xml_mei_worker(id) values(true) on conflict(id) do update set ultimo_sinal=now();
  select i.* into v from public.xml_mei_sincronizacao_itens i join public.organizacoes o on o.id=i.org_id and o.ativo
    where (i.resultado='pendente' and i.proxima_tentativa<=now()) or (i.resultado='processando' and i.reserva_ate<now())
    order by i.proxima_tentativa,i.criado_em,i.id for update of i skip locked limit 1;
  if v.id is null then return null; end if;
  update public.xml_mei_sincronizacao_itens set resultado='processando',reserva=v_token,reserva_ate=now()+interval '45 seconds',
    tentativas=tentativas+1 where id=v.id;
  return jsonb_build_object('id',v.id,'cnpj',v.cnpj,'token',v_token,'tentativas',v.tentativas+1);
end $$;

-- Aplica somente evidência já verificada pelo backend, sob a mesma trava das decisões manuais.
create or replace function public.xml_mei_aplicar_item(p_item uuid,p_usuario uuid default null) returns text
language plpgsql security invoker set search_path=public as $$
declare v public.xml_mei_sincronizacao_itens; a public.xml_mei_acompanhamento; c public.xml_mei_cadastros; v_nome text;
begin
  select * into v from public.xml_mei_sincronizacao_itens where id=p_item for update;
  if v.id is null then raise exception 'Verificação não encontrada'; end if;
  if p_usuario is not null then perform public.xml_mei_autorizar(v.org_id,p_usuario); end if;
  if v.resultado<>'elegivel' then return v.resultado; end if;
  perform pg_advisory_xact_lock(hashtextextended('mei:'||v.org_id::text||':'||v.cnpj,0));
  select * into a from public.xml_mei_acompanhamento where org_id=v.org_id and cnpj=v.cnpj;
  select * into c from public.xml_mei_cadastros where org_id=v.org_id and cnpj=v.cnpj;
  v_nome:=public.xml_mei_nome(v.org_id,v.cnpj);
  if v_nome is null or coalesce(a.estado,'ativo')<>'ativo' or coalesce(c.ativo,true)=false then
    update public.xml_mei_sincronizacao_itens set resultado='dispensado',mensagem='Empresa retirada, pausada ou ignorada' where id=v.id; return 'dispensado';
  end if;
  if coalesce(a.versao,0)<>v.decisao_versao or v.consultado_em is null or v.consultado_em<now()-interval '7 days' then
    update public.xml_mei_sincronizacao_itens set resultado='revisar',mensagem='A decisão ou a validade da consulta mudou. Confira novamente' where id=v.id; return 'revisar';
  end if;
  if c.cnpj is not null then
    update public.xml_mei_sincronizacao_itens set resultado='acompanhado' where id=v.id; return 'acompanhado';
  end if;
  insert into public.xml_mei_cadastros(org_id,cnpj,nome,ativo,inicio_atividade,inicio_mei,origem,atualizado_por)
    values(v.org_id,v.cnpj,v_nome,true,(v.dados->>'abertura')::date,date_trunc('month',(v.dados->>'inicioMei')::date)::date,
      case when p_usuario is null then 'automatico' else 'lote' end,p_usuario);
  insert into public.xml_mei_acompanhamento(org_id,cnpj,estado,origem,versao,atualizado_por)
    values(v.org_id,v.cnpj,'ativo',case when p_usuario is null then 'automatico' else 'lote' end,coalesce(a.versao,0)+1,p_usuario)
    on conflict(org_id,cnpj) do update set versao=excluded.versao,estado='ativo',origem=excluded.origem,atualizado_em=now(),atualizado_por=p_usuario;
  insert into public.xml_mei_historico(org_id,cnpj,antes,depois,cadastro,usuario_id)
    select v.org_id,v.cnpj,to_jsonb(a),to_jsonb(n),to_jsonb(ca),p_usuario from public.xml_mei_acompanhamento n
      join public.xml_mei_cadastros ca using(org_id,cnpj) where n.org_id=v.org_id and n.cnpj=v.cnpj;
  update public.xml_mei_sincronizacao_itens set resultado='incluido',mensagem='Incluída no monitoramento; dados fiscais ainda dependem das consultas' where id=v.id;
  return 'incluido';
end $$;

create or replace function public.xml_mei_finalizar_verificacao(p_item uuid,p_token uuid,p_resultado text,
  p_dados jsonb default null,p_consultado_em timestamptz default null,p_mensagem text default '',p_espera integer default 0)
returns text language plpgsql security invoker set search_path=public as $$
declare v public.xml_mei_sincronizacao_itens; a public.xml_mei_acompanhamento; c public.xml_mei_cadastros; v_origem text; v_r text; v_msg text:=left(p_mensagem,500);
begin
  select * into v from public.xml_mei_sincronizacao_itens where id=p_item for update;
  if v.id is null or v.reserva is distinct from p_token or v.reserva_ate<now() or v.resultado<>'processando' then return 'expirado'; end if;
  if p_dados is not null and (p_dados->>'cnpj') is distinct from v.cnpj then raise exception 'CNPJ da resposta não corresponde ao item'; end if;
  perform pg_advisory_xact_lock(hashtextextended('mei:'||v.org_id::text||':'||v.cnpj,0));
  select * into a from public.xml_mei_acompanhamento where org_id=v.org_id and cnpj=v.cnpj;
  select * into c from public.xml_mei_cadastros where org_id=v.org_id and cnpj=v.cnpj;
  v_r:=p_resultado;
  if coalesce(a.estado,'ativo')<>'ativo' or coalesce(c.ativo,true)=false or public.xml_mei_nome(v.org_id,v.cnpj) is null then v_r:='dispensado'; v_msg:='Empresa retirada, pausada ou ignorada. Decisão do escritório preservada';
  elsif coalesce(a.versao,0)<>v.decisao_versao then v_r:='revisar'; v_msg:='O acompanhamento mudou durante a consulta. Confira a decisão mais recente';
  elsif p_resultado in ('aguardar','erro') then
    if p_resultado='aguardar' or v.tentativas<5 then
      update public.xml_mei_sincronizacao_itens set resultado='pendente',reserva=null,reserva_ate=null,
        tentativas=case when p_resultado='aguardar' then greatest(0,tentativas-1) else tentativas end,
        proxima_tentativa=now()+make_interval(secs=>greatest(13,least(3600,case when p_espera>0 then p_espera else 30*(2^least(v.tentativas,6))::integer end))),
        mensagem=left(p_mensagem,500),dados=coalesce(p_dados,dados),consultado_em=coalesce(p_consultado_em,consultado_em) where id=v.id;
      return 'pendente';
    end if;
  elsif p_resultado='elegivel' then
    if p_dados->>'mei' is distinct from 'true' or p_dados->>'abertura' is null or p_dados->>'inicioMei' is null
      or (p_dados->>'abertura')::date>(now() at time zone 'America/Sao_Paulo')::date
      or (p_dados->>'inicioMei')::date>(now() at time zone 'America/Sao_Paulo')::date
      or date_trunc('month',(p_dados->>'inicioMei')::date)<date_trunc('month',(p_dados->>'abertura')::date)
      or p_consultado_em is null or p_consultado_em<now()-interval '7 days' then v_r:='revisar';
    elsif c.cnpj is not null then
      v_r:=case when c.inicio_atividade=(p_dados->>'abertura')::date and c.inicio_mei=date_trunc('month',(p_dados->>'inicioMei')::date)::date and c.fim_mei is null then 'acompanhado' else 'revisar' end;
    end if;
  elsif p_resultado='nao_mei' and c.cnpj is not null then v_r:='revisar';
  end if;
  if v_r='revisar' and v_msg=left(p_mensagem,500) then
    v_msg:='Confira enquadramento e datas: a informação recebida está incompleta, vencida ou diverge do cadastro confirmado. O cadastro foi preservado';
  elsif v_r='elegivel' and a.cnpj is null and exists(select 1 from public.xml_mei_meses m where m.org_id=v.org_id and
      (m.ie=v.cnpj or m.ie in(select e.ie from public.xml_empresas e where e.org_id=v.org_id and e.cnpj=v.cnpj))) then
    v_msg:=v_msg||' Há histórico MEI anterior sem decisão explícita. Confirme se o cliente quer acompanhamento; a ausência de marcação antiga não informa o motivo.';
  end if;
  update public.xml_mei_sincronizacao_itens set resultado=v_r,dados=p_dados,consultado_em=p_consultado_em,
    mensagem=left(v_msg,500),concluido_em=now(),reserva=null,reserva_ate=null where id=v.id;
  select origem into v_origem from public.xml_mei_sincronizacoes where id=v.lote_id;
  if v_r='elegivel' and v_origem='automatico' then v_r:=public.xml_mei_aplicar_item(v.id); end if;
  update public.xml_mei_sincronizacoes s set estado='concluido' where id=v.lote_id and not exists(
    select 1 from public.xml_mei_sincronizacao_itens i where i.lote_id=s.id and i.resultado in ('pendente','processando'));
  return v_r;
end $$;

create or replace function public.xml_mei_confirmar_lote(p_lote uuid,p_cnpjs text[],p_usuario uuid) returns jsonb
language plpgsql security invoker set search_path=public as $$
declare v_org uuid; v record; v_r text; v_res jsonb:='{}';
begin
  select org_id into v_org from public.xml_mei_sincronizacoes where id=p_lote;
  perform public.xml_mei_autorizar(v_org,p_usuario);
  for v in select id from public.xml_mei_sincronizacao_itens where lote_id=p_lote and cnpj=any(p_cnpjs) and resultado='elegivel' order by cnpj loop
    v_r:=public.xml_mei_aplicar_item(v.id,p_usuario);
    v_res:=jsonb_set(v_res,array[v_r],to_jsonb(coalesce((v_res->>v_r)::integer,0)+1));
  end loop;
  return v_res;
end $$;

-- Novos CNPJs, não toda reimportação: a decisão persistente tem precedência.
create or replace function public.xml_mei_empresa_nova() returns trigger
language plpgsql security invoker set search_path=public as $$
begin
  if new.cnpj !~ '^[0-9]{14}$' or (tg_op='UPDATE' and old.cnpj is not distinct from new.cnpj) then return new; end if;
  if (select count(*) from (select cnpj from public.xml_empresas where org_id=new.org_id and cnpj=new.cnpj
    union all select cnpj from public.xml_nfse_empresas where org_id=new.org_id and cnpj=new.cnpj) e)>1 then return new; end if;
  if not exists(select 1 from public.xml_mei_acompanhamento where org_id=new.org_id and cnpj=new.cnpj) then
    perform public.xml_mei_enfileirar(new.org_id,new.cnpj,'automatico');
  end if;
  return new;
end $$;
drop trigger if exists xml_mei_empresa_nova on public.xml_empresas;
create trigger xml_mei_empresa_nova after insert or update of cnpj on public.xml_empresas for each row execute function public.xml_mei_empresa_nova();
drop trigger if exists xml_mei_empresa_nova on public.xml_nfse_empresas;
create trigger xml_mei_empresa_nova after insert or update of cnpj on public.xml_nfse_empresas for each row execute function public.xml_mei_empresa_nova();

create or replace function public.xml_mei_indicacao_xml() returns trigger
language plpgsql security invoker set search_path=public as $$
begin
  if new.status in ('concluido','sem_notas') and new.detalhes @> '{"mei_nfse":{"detectado_no_xml":true}}'::jsonb
    and not coalesce(old.detalhes @> '{"mei_nfse":{"detectado_no_xml":true}}'::jsonb,false)
    and new.ie ~ '^[0-9]{14}$' then perform public.xml_mei_enfileirar(new.org_id,new.ie,'indicacao'); end if;
  return new;
end $$;
drop trigger if exists xml_mei_indicacao_xml on public.xml_tarefas;
create trigger xml_mei_indicacao_xml after update of detalhes,status on public.xml_tarefas for each row execute function public.xml_mei_indicacao_xml();

-- Bloqueia apenas o serviço MEI em novas tarefas; outros documentos continuam funcionando.
create or replace function public.xml_mei_respeitar_decisao() returns trigger
language plpgsql security invoker set search_path=public as $$
declare v_comp date;
begin
  select competencia into v_comp from public.xml_agendamentos where id=new.agendamento_id and org_id=new.org_id;
  if 'mei'=any(new.tipos) and not public.xml_mei_pode_consultar(new.org_id,new.ie,v_comp) then
    new.tipos:=array_remove(new.tipos,'mei');
    if cardinality(new.tipos)=0 then new.status:='cancelado'; new.mensagem:='Acompanhamento MEI pausado, ignorado ou fora do período'; end if;
  end if;
  return new;
end $$;
drop trigger if exists xml_mei_respeitar_decisao on public.xml_tarefas;
create trigger xml_mei_respeitar_decisao before insert on public.xml_tarefas for each row execute function public.xml_mei_respeitar_decisao();

create or replace function public.xml_mei_revisar_ativos() returns integer
language plpgsql security invoker set search_path=public as $$
declare a record; n integer:=0;
begin
  for a in select x.org_id,x.cnpj from public.xml_mei_acompanhamento x join public.organizacoes o on o.id=x.org_id and o.ativo
    where x.estado='ativo' and not exists(select 1 from public.xml_mei_sincronizacao_itens i where i.org_id=x.org_id and i.cnpj=x.cnpj and i.criado_em>now()-interval '7 days')
    order by x.atualizado_em limit 20 loop
    perform public.xml_mei_enfileirar(a.org_id,a.cnpj,'periodico'); n:=n+1;
  end loop;
  return n;
end $$;
revoke all on function public.xml_mei_revisar_ativos() from public,anon,authenticated;
grant execute on function public.xml_mei_revisar_ativos() to service_role;

create or replace function public.xml_mei_faturamento_lote(p_org uuid,p_cnpjs text[],p_inicio date,p_fim date) returns jsonb
language plpgsql security invoker set search_path=public as $$
declare c text; r jsonb; resultados jsonb:='[]';
begin
  if not coalesce(public.sou_admin() or (p_org=public.minha_org() and public.meu_papel()='gestor'),false) then raise exception 'Sem permissão para este escritório'; end if;
  if cardinality(p_cnpjs)>2000 then raise exception 'Selecione até 2000 empresas por atualização'; end if;
  for c in select distinct unnest(p_cnpjs) loop
    begin
      if public.xml_mei_nome(p_org,c) is null then raise exception 'Empresa não encontrada'; end if;
      r:=public.xml_mei_reprocessar_periodo(p_org,c,p_inicio,p_fim);
      resultados:=resultados||jsonb_build_array(jsonb_build_object('cnpj',c,'consultas',r->'consultas','existente',r->'existente'));
    exception when others then
      resultados:=resultados||jsonb_build_array(jsonb_build_object('cnpj',c,'erro',sqlerrm));
    end;
  end loop;
  return resultados;
end $$;
revoke all on function public.xml_mei_faturamento_lote(uuid,text[],date,date) from public,anon;
grant execute on function public.xml_mei_faturamento_lote(uuid,text[],date,date) to authenticated;
-- A função usa apenas dados visíveis à sessão e não grava diretamente nas tabelas.
grant execute on function public.xml_mei_nome(uuid,text) to authenticated;

revoke all on function public.xml_mei_nome(uuid,text) from public,anon;

-- Nenhuma RPC administrativa nova fica disponível ao navegador.
revoke all on function public.xml_mei_autorizar(uuid,uuid),public.xml_mei_decidir(uuid,text,uuid,text,date,date,date,text,bigint),
 public.xml_mei_enfileirar(uuid,text,text,uuid),public.xml_mei_pegar_verificacao(),public.xml_mei_aplicar_item(uuid,uuid),
 public.xml_mei_finalizar_verificacao(uuid,uuid,text,jsonb,timestamptz,text,integer),public.xml_mei_confirmar_lote(uuid,text[],uuid),
 public.xml_mei_empresa_nova(),public.xml_mei_indicacao_xml(),public.xml_mei_respeitar_decisao() from public,anon,authenticated;
grant execute on function public.xml_mei_nome(uuid,text),public.xml_mei_autorizar(uuid,uuid),public.xml_mei_decidir(uuid,text,uuid,text,date,date,date,text,bigint),
 public.xml_mei_enfileirar(uuid,text,text,uuid),public.xml_mei_pegar_verificacao(),public.xml_mei_aplicar_item(uuid,uuid),
 public.xml_mei_finalizar_verificacao(uuid,uuid,text,jsonb,timestamptz,text,integer),public.xml_mei_confirmar_lote(uuid,text[],uuid),
 public.xml_mei_empresa_nova(),public.xml_mei_indicacao_xml(),public.xml_mei_respeitar_decisao() to service_role;
revoke all on function public.xml_mei_pode_consultar(uuid,text,date) from public,anon;
grant execute on function public.xml_mei_pode_consultar(uuid,text,date) to authenticated,service_role;

-- Identifica a NFS-e já pendente que cobre a competência do Dossiê MEI.
create or replace function public.xml_mei_nfse_pendente(p_org uuid, p_nfse uuid, p_competencia date, p_executar_em timestamptz)
returns uuid language sql stable security invoker set search_path = '' as $$
  select a.id from public.xml_tarefas t join public.xml_agendamentos a on a.id = t.agendamento_id and a.org_id = t.org_id
    where t.org_id = p_org and t.nfse_empresa_id = p_nfse and a.origem = 'nfse'
      and 'nfse_emitidas' = any(t.tipos) and t.status in ('pendente', 'processando')
      and a.competencia >= p_competencia and a.competencia < (date_trunc('year', p_competencia::timestamp) + interval '1 year')::date
      and a.executar_em <= p_executar_em
    order by a.competencia, a.executar_em, a.id limit 1
$$;
revoke all on function public.xml_mei_nfse_pendente(uuid, uuid, date, timestamptz) from public, anon, authenticated;
grant execute on function public.xml_mei_nfse_pendente(uuid, uuid, date, timestamptz) to service_role;

create or replace function public.xml_mei_reprocessar(p_org uuid, p_documento text, p_competencia date)
returns jsonb language plpgsql security definer set search_path = public as $$
declare
  v_cnpj text; v_empresa record; v_nfse record; v_ag uuid; v_ids uuid[] := '{}'; v_ativo uuid; v_criados integer := 0;
  v_complemento uuid;
begin
  if not coalesce(public.sou_admin() or (p_org = public.minha_org() and public.meu_papel() = 'gestor'), false) then
    raise exception 'Somente gestor ou administrador pode reprocessar';
  end if;
  if p_documento is null or p_documento !~ '^([0-9]{9}|[0-9]{14})$' or p_competencia is null
     or p_competencia < '2018-01-01'::date or extract(day from p_competencia) <> 1
     or p_competencia > date_trunc('month', now() at time zone 'America/Sao_Paulo')::date then
    raise exception 'Escolha uma competência válida, já iniciada';
  end if;
  select e.cnpj into v_cnpj from public.xml_empresas e where e.org_id = p_org and e.ie = p_documento limit 1;
  if length(p_documento) = 14 then v_cnpj := p_documento; end if;
  if not exists (select 1 from public.organizacoes where id = p_org and ativo) then raise exception 'Escritório inativo'; end if;
  if not (exists (select 1 from public.xml_mei_cadastros c where c.org_id = p_org and c.cnpj = v_cnpj and c.ativo
                   and p_competencia >= c.inicio_mei and (c.fim_mei is null or p_competencia <= c.fim_mei))
      or (not exists (select 1 from public.xml_mei_cadastros c where c.org_id = p_org and c.cnpj = v_cnpj)
          and exists (select 1 from public.xml_empresas e where e.org_id = p_org
                       and (e.ie = p_documento or e.cnpj = v_cnpj) and 'mei' = any(e.tipos)))) then
    raise exception 'Empresa não acompanhada como MEI nessa competência';
  end if;
  if not public.xml_mei_pode_consultar(p_org,p_documento,p_competencia) then raise exception 'Acompanhamento pausado, ignorado ou fora do período'; end if;
  perform pg_advisory_xact_lock(hashtextextended(p_org::text || '|' || coalesce(v_cnpj, p_documento) || '|' || p_competencia::text, 0));
  select * into v_nfse from public.xml_nfse_empresas where org_id = p_org and cnpj = v_cnpj;
  if v_nfse.id is not null then
    select t.agendamento_id into v_ativo from public.xml_tarefas t join public.xml_agendamentos a on a.id=t.agendamento_id
      where t.org_id=p_org and t.nfse_empresa_id=v_nfse.id and a.competencia=p_competencia
        and t.status in ('pendente','processando') order by t.criado_em desc limit 1;
    if v_ativo is not null then
      v_ids := array_append(v_ids, v_ativo);
    else
    if not exists (select 1 from public.xml_nfse_certificados c where c.org_id = p_org
        and (c.procurador or (length(c.cnpj) = 14 and left(c.cnpj,8) = left(v_cnpj,8)))
        and (c.validade is null or c.validade > now())) then
      raise exception 'Cadastre um certificado A1 válido para reprocessar as NFS-e';
    end if;
    insert into public.xml_agendamentos (org_id, criado_por, competencia, total, origem, nome_arquivo)
      values (p_org, auth.uid(), p_competencia, 1, 'nfse', 'Reprocessamento MEI') returning id into v_ag;
    insert into public.xml_tarefas (org_id, agendamento_id, nfse_empresa_id, ie, nome, codigo, tipos)
      values (p_org, v_ag, v_nfse.id, v_cnpj, v_nfse.nome, v_nfse.codigo, array['nfse_emitidas']);
    v_ids := array_append(v_ids, v_ag); v_criados := v_criados + 1;
    end if;
  end if;
  for v_empresa in select e.* from public.xml_empresas e where e.org_id = p_org
    and (e.ie = p_documento or (e.cnpj = v_cnpj and ('mei' = any(e.tipos) or exists (select 1 from public.xml_mei_cadastros c where c.org_id = p_org and c.cnpj = v_cnpj and c.ativo)))) loop
    select t.agendamento_id into v_ativo from public.xml_tarefas t join public.xml_agendamentos a on a.id=t.agendamento_id
      where t.org_id=p_org and t.empresa_id=v_empresa.id and 'mei'=any(t.tipos) and a.competencia=p_competencia
        and t.status in ('pendente','processando') order by t.criado_em desc limit 1;
    if v_ativo is not null then
      v_ids := array_append(v_ids, v_ativo);
      continue;
    end if;
    if not exists (select 1 from public.xml_acessos c where c.id = v_empresa.acesso_id and c.org_id = p_org) then
      raise exception 'Cadastre o login ATF para reprocessar o Dossiê MEI';
    end if;
    insert into public.xml_agendamentos (org_id, criado_por, competencia, total, nome_arquivo)
      values (p_org, auth.uid(), p_competencia, 1, 'Reprocessamento MEI') returning id into v_ag;
    insert into public.xml_tarefas (org_id, agendamento_id, empresa_id, ie, nome, codigo, tipos)
      values (p_org, v_ag, v_empresa.id, v_empresa.ie, v_empresa.nome, v_empresa.codigo, array['mei']);
    v_ids := array_append(v_ids, v_ag); v_criados := v_criados + 1;
  end loop;
  if cardinality(v_ids) = 0 then raise exception 'Cadastre a empresa na NFS-e ou na SEFAZ antes de reprocessar'; end if;
  if v_nfse.id is null then
    -- A inserção da tarefa SEFAZ pode ter criado o cadastro e agendado NFS-e pelo trigger.
    select public.xml_mei_nfse_pendente(p_org, n.id, p_competencia, a.executar_em) into v_complemento
      from public.xml_nfse_empresas n
      join public.xml_agendamentos a on a.org_id = n.org_id and a.id = any(v_ids) and a.origem = 'sefaz'
      where n.org_id = p_org and n.cnpj = v_cnpj
      order by a.executar_em desc, a.id limit 1;
    if v_complemento is not null then v_ids := array_append(v_ids, v_complemento); end if;
  end if;
  return jsonb_build_object('agendamentos', v_ids, 'existente', v_criados = 0);
end $$;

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

-- A decisão também vale para tarefas que já estavam aguardando na fila.
create or replace function public.xml_mei_limpar_fila() returns void
language sql security invoker set search_path=public as $$
  update public.xml_tarefas t set tipos=array_remove(t.tipos,'mei'),
    status=case when cardinality(t.tipos)=1 then 'cancelado' else t.status end,
    mensagem=case when cardinality(t.tipos)=1 then 'Acompanhamento MEI pausado, ignorado ou fora do período' else t.mensagem end
  from public.xml_agendamentos a where t.agendamento_id=a.id and t.org_id=a.org_id and t.status='pendente'
    and 'mei'=any(t.tipos) and not public.xml_mei_pode_consultar(t.org_id,t.ie,a.competencia)
$$;
revoke all on function public.xml_mei_limpar_fila() from public,anon,authenticated;
grant execute on function public.xml_mei_limpar_fila() to service_role;

create or replace function public.xml_pegar_lote(p_robo text, p_login text default '', p_max integer default 15)
returns table (id uuid, ie text, cnpj text, nome text, codigo text, tipos text[], data_inicio date, data_fim date,
               login_atf text, senha_cifrada text, org_nome text)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_acesso uuid;
  v_competencia date;
  v_ids uuid[];
begin
  -- tarefa "presa" (o robô caiu no meio) volta para a fila depois de 90 min
  update public.xml_tarefas set status = 'pendente', iniciado_em = null, robo = null
   where xml_tarefas.status = 'processando' and xml_tarefas.iniciado_em < now() - interval '90 minutes';

  perform public.xml_mei_limpar_fila();

  -- empresa ou login apagado depois do agendamento: encerra com aviso
  update public.xml_tarefas t set status = 'erro', concluido_em = now(),
         mensagem = 'Empresa ou login do ATF removido do cadastro; envie a planilha de novo.'
   where t.status = 'pendente'
     and exists (select 1 from public.xml_agendamentos a where a.id = t.agendamento_id and a.origem = 'sefaz')
     and not exists (select 1 from public.xml_empresas e join public.xml_acessos c on c.id = e.acesso_id
                      where e.id = t.empresa_id);

  -- qual login e competência atender agora
  select e.acesso_id, a.competencia into v_acesso, v_competencia
    from public.xml_tarefas t
    join public.xml_agendamentos a on a.id = t.agendamento_id
    join public.xml_empresas e on e.id = t.empresa_id
    join public.xml_acessos c on c.id = e.acesso_id
   where t.status = 'pendente' and a.executar_em <= now()
   order by (c.login is not distinct from nullif(p_login, '')) desc, a.executar_em, t.criado_em
   limit 1;
  if v_acesso is null then return; end if;

  select array_agg(x.id) into v_ids from (
    select t.id
      from public.xml_tarefas t
      join public.xml_agendamentos a on a.id = t.agendamento_id
      join public.xml_empresas e on e.id = t.empresa_id
     where t.status = 'pendente' and a.executar_em <= now()
       and e.acesso_id = v_acesso and a.competencia = v_competencia
     order by a.executar_em, t.criado_em
     limit greatest(1, least(p_max, 50))
     for update of t skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_tarefas set status = 'processando', iniciado_em = now(), robo = p_robo where xml_tarefas.id = any(v_ids);

  return query
  select t.id, t.ie, e.cnpj, t.nome, t.codigo, t.tipos, a.data_inicio, a.data_fim, c.login, c.senha_cifrada, o.nome
    from public.xml_tarefas t
    join public.organizacoes o on o.id = t.org_id
    join public.xml_agendamentos a on a.id = t.agendamento_id
    join public.xml_empresas e on e.id = t.empresa_id
    join public.xml_acessos c on c.id = e.acesso_id
   where t.id = any(v_ids)
   order by t.criado_em;
end $$;

drop function if exists public.xml_nfse_pegar_lote(text,integer);
create or replace function public.xml_nfse_pegar_lote(p_robo text, p_max integer default 10)
returns table (id uuid, cnpj text, nome text, codigo text, tipos text[], data_inicio date, data_fim date,
               certificado_cnpj text, pfx_cifrado text, senha_cifrada text, org_nome text, procurador boolean, mei boolean, mei_bloqueado boolean)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_ids uuid[];
begin
  update public.xml_tarefas set status = 'pendente', iniciado_em = null, robo = null
   where xml_tarefas.status = 'processando' and xml_tarefas.nfse_empresa_id is not null
     and xml_tarefas.iniciado_em < now() - interval '90 minutes';

  -- empresa apagada depois do agendamento
  update public.xml_tarefas t set status = 'erro', concluido_em = now(),
         mensagem = 'Empresa removida do cadastro da NFS-e; envie a planilha de novo.'
   where t.status = 'pendente' and t.nfse_empresa_id is null
     and exists (select 1 from public.xml_agendamentos a where a.id = t.agendamento_id and a.origem = 'nfse');

  -- sem certificado para o CNPJ, nem para a matriz, nem do escritório (procuração)
  update public.xml_tarefas t set status = 'certificado', concluido_em = now(),
         mensagem = 'Sem certificado A1 que sirva para este CNPJ (nem o escolhido no agendamento, nem o da matriz, nem o do escritório com procuração). Cadastre em Certificados e agende de novo.'
   where t.status = 'pendente'
     and exists (select 1 from public.xml_agendamentos a where a.id = t.agendamento_id and a.origem = 'nfse'
                  and a.executar_em <= now())
     and exists (select 1 from public.xml_nfse_empresas e
                   join public.xml_agendamentos a on a.id = t.agendamento_id
                  where e.id = t.nfse_empresa_id
                    and not exists (select 1 from public.xml_nfse_certificados c
                                     where c.org_id = e.org_id
                                       and (a.certificado_id is null or c.id = a.certificado_id)
                                       and ((length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8)) or c.procurador)));

  select array_agg(x.id) into v_ids from (
    select t.id
      from public.xml_tarefas t
      join public.xml_agendamentos a on a.id = t.agendamento_id
     where t.status = 'pendente' and a.origem = 'nfse' and a.executar_em <= now() and t.nfse_empresa_id is not null
     order by a.executar_em, t.criado_em
     limit greatest(1, least(p_max, 50))
     for update of t skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_tarefas set status = 'processando', iniciado_em = now(), robo = p_robo where xml_tarefas.id = any(v_ids);

  return query
  select t.id, e.cnpj, t.nome, t.codigo, t.tipos, a.data_inicio, a.data_fim, c.cnpj, c.pfx_cifrado, c.senha_cifrada, o.nome,
         c.procurador,
         -- MEI na planilha da SEFAZ (mesmo CNPJ, mesmo escritório): a NFS-e sai com o ano todo na primeira vez
         (exists (select 1 from public.xml_mei_cadastros m where m.org_id = e.org_id and m.cnpj = e.cnpj and m.ativo and a.competencia >= m.inicio_mei and (m.fim_mei is null or a.competencia <= m.fim_mei)) or (not exists (select 1 from public.xml_mei_cadastros m where m.org_id = e.org_id and m.cnpj = e.cnpj) and exists (select 1 from public.xml_empresas s where s.org_id = e.org_id and s.cnpj = e.cnpj and 'mei' = any(s.tipos)))),
         not public.xml_mei_pode_consultar(e.org_id,e.cnpj,a.competencia)
    from public.xml_tarefas t
    join public.organizacoes o on o.id = t.org_id
    join public.xml_agendamentos a on a.id = t.agendamento_id
    join public.xml_nfse_empresas e on e.id = t.nfse_empresa_id
    cross join lateral (
      -- o da própria empresa, senão o da matriz (mesma raiz), senão o do escritório (procuração)
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada, (c.cnpj <> e.cnpj and not (length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8))) as procurador
        from public.xml_nfse_certificados c
       where c.org_id = e.org_id and (a.certificado_id is null or c.id = a.certificado_id)  -- o escolhido no agendamento
         and ((length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8)) or c.procurador)
       order by (c.cnpj = e.cnpj) desc, (length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8)) desc,
                (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where t.id = any(v_ids)
   order by t.criado_em;
end $$;
revoke all on function public.xml_nfse_pegar_lote(text,integer) from public,anon,authenticated;
grant execute on function public.xml_nfse_pegar_lote(text,integer) to service_role;

commit;

-- Integração NFS-e por escritório. Preserva os contratos usados por instalações anteriores.
begin;

-- A versão de ensaio tinha outro retorno. RESTRICT impede retirar dependências existentes.
drop function if exists public.xml_nfse_pegar_lote_v2(text, integer) restrict;
create or replace function public.xml_nfse_pegar_lote_v2(p_robo text, p_max integer default 10)
returns table (id uuid, cnpj text, nome text, codigo text, tipos text[], data_inicio date, data_fim date,
               certificado_cnpj text, pfx_cifrado text, senha_cifrada text, org_id uuid, org_nome text, procurador boolean, mei boolean, mei_bloqueado boolean)
-- Executa com as permissões do proprietário. A concessão ao serviço limita quem pode chamar.
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
#variable_conflict use_column
begin
  update public.xml_tarefas t set status = 'pendente', iniciado_em = null, robo = null
    from public.xml_agendamentos a, public.organizacoes o
   where t.agendamento_id = a.id and a.origem = 'nfse' and o.id = t.org_id and o.ativo
     and t.status = 'processando' and t.iniciado_em < now() - interval '90 minutes';

  update public.xml_tarefas t set status = 'erro', concluido_em = now(),
         mensagem = 'Empresa ou agendamento da NFS-e incompatível com a organização da tarefa.'
    from public.xml_agendamentos a, public.organizacoes o
   where t.agendamento_id = a.id and a.origem = 'nfse' and o.id = t.org_id and o.ativo
     and t.status = 'pendente' and a.executar_em <= now()
     and (a.org_id <> t.org_id or t.empresa_id is not null or not exists (
       select 1 from public.xml_nfse_empresas e
       where e.id = t.nfse_empresa_id and e.org_id = t.org_id and e.cnpj = t.ie
     ));

  update public.xml_tarefas t set status = 'certificado', concluido_em = now(),
         mensagem = 'Sem certificado A1 autorizado da empresa, matriz ou procurador nesta organização.'
    from public.xml_agendamentos a, public.organizacoes o, public.xml_nfse_empresas e
   where t.agendamento_id = a.id and a.org_id = t.org_id and a.origem = 'nfse' and a.executar_em <= now()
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
     where t.status = 'pendente' and a.origem = 'nfse' and a.executar_em <= now() and t.empresa_id is null
     order by a.executar_em, t.criado_em, t.id
     limit greatest(1, least(p_max, 50))
     for update of t skip locked for share of a, o, e
  ), retiradas as (
    update public.xml_tarefas t set status = 'processando', iniciado_em = now(), robo = p_robo
      from lote l where t.id = l.id returning t.id
  )
  select l.id, l.cnpj, l.nome, l.codigo, l.tipos, l.data_inicio, l.data_fim,
         l.certificado_cnpj, l.pfx_cifrado, l.senha_cifrada, l.org_id, l.org_nome, l.procurador,
         (exists (select 1 from public.xml_mei_cadastros m
                   where m.org_id = l.org_id and m.cnpj = l.cnpj and m.ativo
                     and l.competencia >= m.inicio_mei and (m.fim_mei is null or l.competencia <= m.fim_mei))
          or (not exists (select 1 from public.xml_mei_cadastros m where m.org_id = l.org_id and m.cnpj = l.cnpj)
              and exists (select 1 from public.xml_empresas s where s.org_id = l.org_id and s.cnpj = l.cnpj and 'mei' = any(s.tipos)))),
         not public.xml_mei_pode_consultar(l.org_id, l.cnpj, l.competencia)
    from lote l join retiradas r on r.id = l.id
   order by l.executar_em, l.criado_em, l.id;
end $$;

revoke all on function public.xml_nfse_pegar_lote_v2(text, integer) from public, anon, authenticated;
grant execute on function public.xml_nfse_pegar_lote_v2(text, integer) to service_role;

notify pgrst, 'reload schema';
commit;

-- ATF/MEI por escritório: manter este bloco idêntico ao de schema.sql.
-- Aditiva: mantém os contratos anteriores e a fila NFS-e já integrada.
-- SECURITY DEFINER permite à função usar os privilégios do dono para operar nas tabelas protegidas.
-- As permissões no fim limitam quem pode executá-la, e o search_path exclui esquemas de usuários.
begin;

create or replace function public.xml_pegar_lote_v2(p_robo text, p_login text default '', p_max integer default 15)
returns table (id uuid, ie text, cnpj text, nome text, codigo text, tipos text[], data_inicio date, data_fim date,
               login_atf text, senha_cifrada text, org_id uuid, org_nome text)
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
#variable_conflict use_column
begin
  update public.xml_tarefas t set status = 'pendente', iniciado_em = null, robo = null
    from public.xml_agendamentos a, public.organizacoes o
   where t.agendamento_id = a.id and a.origem = 'sefaz' and o.id = t.org_id and o.ativo
     and t.status = 'processando' and t.iniciado_em < now() - interval '90 minutes';

  update public.xml_tarefas t set status = 'erro', concluido_em = now(),
         mensagem = 'Empresa, agendamento ou acesso do ATF incompatível com a organização da tarefa.'
    from public.xml_agendamentos a, public.organizacoes o
   where t.agendamento_id = a.id and a.origem = 'sefaz' and o.id = t.org_id and o.ativo
     and t.status = 'pendente' and a.executar_em <= now()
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
       and t.nfse_empresa_id is null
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
       and t.nfse_empresa_id is null and a.data_inicio = g.data_inicio and a.data_fim = g.data_fim
     order by a.executar_em, t.criado_em, t.id
     limit greatest(1, least(p_max, 50))
     for update of t skip locked for share of a, o, e, c
  ), retiradas as (
    update public.xml_tarefas t set status = 'processando', iniciado_em = now(), robo = p_robo
      from lote l where t.id = l.id returning t.id
  )
  select l.id, l.ie, l.cnpj, l.nome, l.codigo, l.tipos, l.data_inicio, l.data_fim,
         l.login, l.senha_cifrada, l.org_id, l.org_nome
    from lote l join retiradas r on r.id = l.id
   order by l.executar_em, l.criado_em, l.id;
end $$;

-- O nome vem do cadastro atual. Meses iguais ou mais antigos não alteram dados.
create or replace function public.xml_mei_registrar_contexto(
  p_org uuid, p_ie text, p_meses jsonb, p_inicio_atividade date default null
) returns integer
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_nome text; n integer;
begin
  select e.nome into v_nome
    from public.xml_empresas e join public.organizacoes o on o.id = e.org_id and o.ativo
   where e.org_id = p_org and e.ie = p_ie
   for share of e, o;
  if not found then
    raise exception 'Organização inativa ou empresa MEI ausente neste contexto.' using errcode = '22023';
  end if;
  if jsonb_typeof(p_meses) is distinct from 'object' then
    raise exception 'Os meses do MEI devem ser um objeto JSON.' using errcode = '22023';
  end if;
  if exists (
    select 1 from jsonb_each(p_meses) as mes(chave, dados)
     where chave !~ '^[0-9]{4}-(0[1-9]|1[0-2])$' or left(chave, 4) = '0000'
        or jsonb_typeof(dados) <> 'object'
        or coalesce(dados->>'consultado_em', '') !~
           '^[0-9]{4}-[0-9]{2}-[0-9]{2}T([01][0-9]|2[0-3]):[0-5][0-9]:[0-5][0-9]([.][0-9]{1,6})?(Z|[+-][0-9]{2}:[0-9]{2})$'
  ) then
    raise exception 'Mês inválido ou consultado_em sem data e fuso explícitos; é necessária nova coleta.'
      using errcode = '22023';
  end if;

  insert into public.xml_mei_meses as m (org_id, ie, nome, competencia, saidas, entradas, qtd_saidas, qtd_entradas,
                                         cartao, qtd_cartao, sem_movimento, simei, inicio_atividade, itens, consultado_em)
  select p_org, p_ie, v_nome, (chave || '-01')::date,
         nullif(dados->>'saidas', '')::numeric, nullif(dados->>'entradas', '')::numeric,
         nullif(dados->>'qtd_saidas', '')::numeric::integer, nullif(dados->>'qtd_entradas', '')::numeric::integer,
         nullif(dados->'cartao'->>'valor', '')::numeric, nullif(dados->'cartao'->>'qtd', '')::numeric::integer,
         (dados->>'sem_movimento')::boolean, (dados->>'simei')::boolean, p_inicio_atividade,
         case when jsonb_typeof(dados->'itens') = 'array' then dados->'itens' else '[]'::jsonb end,
         (dados->>'consultado_em')::timestamptz
    from jsonb_each(p_meses) as mes(chave, dados)
   order by chave
  on conflict (org_id, ie, competencia) do update set
    nome = excluded.nome, saidas = excluded.saidas, entradas = excluded.entradas,
    qtd_saidas = excluded.qtd_saidas, qtd_entradas = excluded.qtd_entradas, cartao = excluded.cartao,
    qtd_cartao = excluded.qtd_cartao, sem_movimento = excluded.sem_movimento, simei = excluded.simei,
    inicio_atividade = coalesce(excluded.inicio_atividade, m.inicio_atividade), itens = excluded.itens,
    consultado_em = excluded.consultado_em, atualizado_em = now()
  -- Compara a data na gravação para impedir que uma coleta atrasada sobrescreva outra mais recente.
  where m.consultado_em is null or excluded.consultado_em > m.consultado_em;
  get diagnostics n = row_count;
  return n;
end $$;

-- Callback da tarefa v2. O contexto recebido deve coincidir com a tarefa e seu cadastro.
create or replace function public.xml_mei_registrar_v2(
  p_tarefa uuid, p_org uuid, p_ie text, p_meses jsonb, p_inicio_atividade date default null
) returns integer
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  perform 1 from public.xml_tarefas t
    join public.xml_agendamentos a on a.id = t.agendamento_id and a.org_id = t.org_id and a.origem = 'sefaz'
    join public.xml_empresas e on e.id = t.empresa_id and e.org_id = t.org_id and e.ie = t.ie
   where t.id = p_tarefa and t.org_id = p_org and t.ie = p_ie and t.nfse_empresa_id is null and 'mei' = any(t.tipos)
   for share of t, a, e;
  if not found then
    raise exception 'Contexto MEI incompatível com a tarefa.' using errcode = '22023';
  end if;
  return public.xml_mei_registrar_contexto(p_org, p_ie, p_meses, p_inicio_atividade);
end $$;

revoke all on function public.xml_pegar_lote_v2(text, text, integer) from public, anon, authenticated;
grant execute on function public.xml_pegar_lote_v2(text, text, integer) to service_role;
revoke all on function public.xml_mei_registrar_contexto(uuid, text, jsonb, date) from public, anon, authenticated;
grant execute on function public.xml_mei_registrar_contexto(uuid, text, jsonb, date) to service_role;
revoke all on function public.xml_mei_registrar_v2(uuid, uuid, text, jsonb, date) from public, anon, authenticated;
grant execute on function public.xml_mei_registrar_v2(uuid, uuid, text, jsonb, date) to service_role;

notify pgrst, 'reload schema';
commit;

-- Reserva por tentativa. Os contratos de retirada anteriores mantêm a assinatura e o comportamento.
begin;

alter table public.xml_tarefas add column if not exists tentativa_id uuid;
alter table public.xml_tarefas add column if not exists reserva_ate timestamptz;
alter table public.xml_tarefas add column if not exists tentar_novamente_em timestamptz;

-- A fila legada do ATF continua atendendo SEFAZ e deixa as reservas v2 intactas.
create or replace function public.xml_pegar_lote(p_robo text, p_login text default '', p_max integer default 15)
returns table (id uuid, ie text, cnpj text, nome text, codigo text, tipos text[], data_inicio date, data_fim date,
               login_atf text, senha_cifrada text, org_nome text)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_acesso uuid;
  v_competencia date;
  v_ids uuid[];
begin
  -- tarefa "presa" (o robô caiu no meio) volta para a fila depois de 90 min
  update public.xml_tarefas t set status = 'pendente', iniciado_em = null, robo = null
    from public.xml_agendamentos a
   where a.id = t.agendamento_id and a.origem = 'sefaz'
     and t.status = 'processando' and t.tentativa_id is null
     and t.iniciado_em < now() - interval '90 minutes';

  perform public.xml_mei_limpar_fila();

  -- empresa ou login apagado depois do agendamento: encerra com aviso
  update public.xml_tarefas t set status = 'erro', concluido_em = now(),
         mensagem = 'Empresa ou login do ATF removido do cadastro; envie a planilha de novo.'
   where t.status = 'pendente'
     and exists (select 1 from public.xml_agendamentos a where a.id = t.agendamento_id and a.origem = 'sefaz')
     and not exists (select 1 from public.xml_empresas e join public.xml_acessos c on c.id = e.acesso_id
                      where e.id = t.empresa_id);

  -- qual login e competência atender agora
  select e.acesso_id, a.competencia into v_acesso, v_competencia
    from public.xml_tarefas t
    join public.xml_agendamentos a on a.id = t.agendamento_id
    join public.xml_empresas e on e.id = t.empresa_id
    join public.xml_acessos c on c.id = e.acesso_id
   where t.status = 'pendente' and a.executar_em <= now()
     and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
   order by (c.login is not distinct from nullif(p_login, '')) desc, a.executar_em, t.criado_em
   limit 1;
  if v_acesso is null then return; end if;

  select array_agg(x.id) into v_ids from (
    select t.id
      from public.xml_tarefas t
      join public.xml_agendamentos a on a.id = t.agendamento_id
      join public.xml_empresas e on e.id = t.empresa_id
     where t.status = 'pendente' and a.executar_em <= now()
     and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
       and e.acesso_id = v_acesso and a.competencia = v_competencia
     order by a.executar_em, t.criado_em
     limit greatest(1, least(p_max, 50))
     for update of t skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_tarefas set status = 'processando', iniciado_em = now(), robo = p_robo where xml_tarefas.id = any(v_ids);

  return query
  select t.id, t.ie, e.cnpj, t.nome, t.codigo, t.tipos, a.data_inicio, a.data_fim, c.login, c.senha_cifrada, o.nome
    from public.xml_tarefas t
    join public.organizacoes o on o.id = t.org_id
    join public.xml_agendamentos a on a.id = t.agendamento_id
    join public.xml_empresas e on e.id = t.empresa_id
    join public.xml_acessos c on c.id = e.acesso_id
   where t.id = any(v_ids)
   order by t.criado_em;
end $$;

create or replace function public.xml_nfse_reservar_lote(p_robo text, p_max integer default 10)
returns table (id uuid, cnpj text, nome text, codigo text, tipos text[], data_inicio date, data_fim date,
               certificado_cnpj text, pfx_cifrado text, senha_cifrada text, org_id uuid, org_nome text, procurador boolean, mei boolean, mei_bloqueado boolean,
               tentativa_id uuid)
-- Executa com as permissões do proprietário. A concessão ao serviço limita quem pode chamar.
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
#variable_conflict use_column
begin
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

-- O identificador muda a cada retirada. A atualização só vale durante a reserva correspondente.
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
     and t.reserva_ate > clock_timestamp();
  return found;
end $$;

revoke all on function public.xml_nfse_reservar_lote(text, integer) from public, anon, authenticated;
grant execute on function public.xml_nfse_reservar_lote(text, integer) to service_role;
revoke all on function public.xml_atualizar_tarefa_reservada(uuid, uuid, jsonb) from public, anon, authenticated;
grant execute on function public.xml_atualizar_tarefa_reservada(uuid, uuid, jsonb) to service_role;

-- Uma disputa pela pasta é temporária. Só a tentativa atual pode devolver a tarefa.
create or replace function public.xml_devolver_tarefa_reservada(p_tarefa uuid, p_tentativa uuid)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  update public.xml_tarefas t
     set status = 'pendente', iniciado_em = null, concluido_em = null, robo = null,
         tentativa_id = null, reserva_ate = null, tentar_novamente_em = clock_timestamp() + interval '1 minute',
         mensagem = 'A pasta da empresa ainda está em uso. Nova tentativa agendada.', detalhes = '{}'::jsonb
   where t.id = p_tarefa and t.status = 'processando' and t.tentativa_id = p_tentativa
     and t.reserva_ate > clock_timestamp();
  return found;
end $$;
revoke all on function public.xml_devolver_tarefa_reservada(uuid, uuid) from public, anon, authenticated;
grant execute on function public.xml_devolver_tarefa_reservada(uuid, uuid) to service_role;

notify pgrst, 'reload schema';
commit;

-- Retirada e renovação das tarefas ATF por tentativa. Mantém os contratos anteriores.
begin;

-- A fila de compatibilidade mantém o retorno anterior e respeita a reserva e o reagendamento.
create or replace function public.xml_pegar_lote_v2(p_robo text, p_login text default '', p_max integer default 15)
returns table (id uuid, ie text, cnpj text, nome text, codigo text, tipos text[], data_inicio date, data_fim date,
               login_atf text, senha_cifrada text, org_id uuid, org_nome text)
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
#variable_conflict use_column
begin
  update public.xml_tarefas t
     set status = 'pendente', iniciado_em = null, robo = null, tentativa_id = null, reserva_ate = null
    from public.xml_agendamentos a, public.organizacoes o
   where t.agendamento_id = a.id and a.origem = 'sefaz' and o.id = t.org_id and o.ativo
     and t.status = 'processando'
     and coalesce(t.reserva_ate, t.iniciado_em + interval '90 minutes') <= statement_timestamp();

  update public.xml_tarefas t set status = 'erro', concluido_em = now(),
         mensagem = 'Empresa, agendamento ou acesso do ATF incompatível com a organização da tarefa.'
    from public.xml_agendamentos a, public.organizacoes o
   where t.agendamento_id = a.id and a.origem = 'sefaz' and o.id = t.org_id and o.ativo
     and t.status = 'pendente' and a.executar_em <= now()
     and t.tentativa_id is null and t.reserva_ate is null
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
       and t.tentativa_id is null and t.reserva_ate is null
       and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
       and t.nfse_empresa_id is null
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
       and t.tentativa_id is null and t.reserva_ate is null
       and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
       and t.nfse_empresa_id is null and a.data_inicio = g.data_inicio and a.data_fim = g.data_fim
     order by a.executar_em, t.criado_em, t.id
     limit greatest(1, least(p_max, 50))
     for update of t skip locked for share of a, o, e, c
  ), retiradas as (
    update public.xml_tarefas t set status = 'processando', iniciado_em = now(), robo = p_robo,
           tentar_novamente_em = null
      from lote l where t.id = l.id returning t.id
  )
  select l.id, l.ie, l.cnpj, l.nome, l.codigo, l.tipos, l.data_inicio, l.data_fim,
         l.login, l.senha_cifrada, l.org_id, l.org_nome
    from lote l join retiradas r on r.id = l.id
   order by l.executar_em, l.criado_em, l.id;
end $$;

create or replace function public.xml_atf_reservar_lote(p_robo text, p_login text default '', p_max integer default 15)
returns table (id uuid, ie text, cnpj text, nome text, codigo text, tipos text[], data_inicio date, data_fim date,
               login_atf text, senha_cifrada text, org_id uuid, org_nome text, tentativa_id uuid)
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
#variable_conflict use_column
begin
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

-- Mantém vivas apenas as reservas ATF ainda válidas, inclusive durante a leitura da caixa.
create or replace function public.xml_renovar_reservas_atf(p_tentativas uuid[])
returns void language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  update public.xml_tarefas t set reserva_ate = clock_timestamp() + interval '90 minutes'
    from public.xml_agendamentos a
   where a.id = t.agendamento_id and a.org_id = t.org_id and a.origem = 'sefaz'
     and t.status = 'processando' and t.tentativa_id = any(p_tentativas)
     and t.reserva_ate > clock_timestamp();
end $$;

-- A verificação e a gravação do histórico acontecem na mesma transação.
-- NULL indica uma tentativa vencida; zero indica um envio válido sem meses mais recentes.
create or replace function public.xml_mei_registrar_tarefa_reservada(
  p_tarefa uuid, p_tentativa uuid, p_org uuid, p_ie text, p_meses jsonb, p_inicio_atividade date default null
) returns integer language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  perform 1 from public.xml_tarefas t
   where t.id = p_tarefa and t.status = 'processando' and t.tentativa_id = p_tentativa
     and t.reserva_ate > clock_timestamp()
   for update of t;
  if not found then
    return null;
  end if;
  return public.xml_mei_registrar_v2(p_tarefa, p_org, p_ie, p_meses, p_inicio_atividade);
end $$;

revoke all on function public.xml_atf_reservar_lote(text, text, integer) from public, anon, authenticated;
grant execute on function public.xml_atf_reservar_lote(text, text, integer) to service_role;
revoke all on function public.xml_renovar_reservas_atf(uuid[]) from public, anon, authenticated;
grant execute on function public.xml_renovar_reservas_atf(uuid[]) to service_role;
revoke all on function public.xml_mei_registrar_tarefa_reservada(uuid, uuid, uuid, text, jsonb, date) from public, anon, authenticated;
grant execute on function public.xml_mei_registrar_tarefa_reservada(uuid, uuid, uuid, text, jsonb, date) to service_role;

notify pgrst, 'reload schema';
commit;

-- Filas anteriores da NFS-e preservam a reserva ativa e a espera da próxima tentativa.
begin;

-- Um PATCH legado pode devolver várias tarefas pelo nome do robô. Pule só as reservadas.
create or replace function public.xml_proteger_atualizacao_reservada() returns trigger
language plpgsql security invoker set search_path = pg_catalog, pg_temp as $$
begin
  if current_user = 'service_role' then
    return null;
  end if;
  -- As funções de fila validam a tentativa e executam com as permissões do proprietário.
  return new;
end $$;
revoke all on function public.xml_proteger_atualizacao_reservada() from public, anon, authenticated, service_role;

drop trigger if exists xml_proteger_atualizacao_reservada on public.xml_tarefas;
create trigger xml_proteger_atualizacao_reservada
before update of status, iniciado_em, robo, concluido_em, mensagem, detalhes, pasta, qtd_xml,
                 tentativa_id, reserva_ate, tentar_novamente_em on public.xml_tarefas
for each row when (old.tentativa_id is not null)
execute function public.xml_proteger_atualizacao_reservada();

-- Retomar uma reserva vencida limpa o identificador. A tentativa anterior perde o direito de concluir.
create or replace function public.xml_nfse_pegar_lote(p_robo text, p_max integer default 10)
returns table (id uuid, cnpj text, nome text, codigo text, tipos text[], data_inicio date, data_fim date,
               certificado_cnpj text, pfx_cifrado text, senha_cifrada text, org_nome text, procurador boolean, mei boolean, mei_bloqueado boolean)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_ids uuid[];
begin
  update public.xml_tarefas t
     set status = 'pendente', iniciado_em = null, robo = null, tentativa_id = null, reserva_ate = null
    from public.xml_agendamentos a
   where a.id = t.agendamento_id and a.origem = 'nfse'
     and t.status = 'processando' and t.nfse_empresa_id is not null
     and coalesce(t.reserva_ate, t.iniciado_em + interval '90 minutes') <= statement_timestamp();

  -- empresa apagada depois do agendamento
  update public.xml_tarefas t set status = 'erro', concluido_em = now(),
         mensagem = 'Empresa removida do cadastro da NFS-e; envie a planilha de novo.'
   where t.status = 'pendente' and t.nfse_empresa_id is null
     and t.tentativa_id is null and t.reserva_ate is null
     and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
     and exists (select 1 from public.xml_agendamentos a where a.id = t.agendamento_id and a.origem = 'nfse');

  -- sem certificado para o CNPJ, nem para a matriz, nem do escritório (procuração)
  update public.xml_tarefas t set status = 'certificado', concluido_em = now(),
         mensagem = 'Sem certificado A1 que sirva para este CNPJ (nem o escolhido no agendamento, nem o da matriz, nem o do escritório com procuração). Cadastre em Certificados e agende de novo.'
   where t.status = 'pendente'
     and t.tentativa_id is null and t.reserva_ate is null
     and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
     and exists (select 1 from public.xml_agendamentos a where a.id = t.agendamento_id and a.origem = 'nfse'
                  and a.executar_em <= now())
     and exists (select 1 from public.xml_nfse_empresas e
                   join public.xml_agendamentos a on a.id = t.agendamento_id
                  where e.id = t.nfse_empresa_id
                    and not exists (select 1 from public.xml_nfse_certificados c
                                     where c.org_id = e.org_id
                                       and (a.certificado_id is null or c.id = a.certificado_id)
                                       and ((length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8)) or c.procurador)));

  select array_agg(x.id) into v_ids from (
    select t.id
      from public.xml_tarefas t
      join public.xml_agendamentos a on a.id = t.agendamento_id
     where t.status = 'pendente' and a.origem = 'nfse' and a.executar_em <= now() and t.nfse_empresa_id is not null
       and t.tentativa_id is null and t.reserva_ate is null
       and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
     order by a.executar_em, t.criado_em
     limit greatest(1, least(p_max, 50))
     for update of t skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_tarefas set status = 'processando', iniciado_em = now(), robo = p_robo,
         tentar_novamente_em = null
   where xml_tarefas.id = any(v_ids);

  return query
  select t.id, e.cnpj, t.nome, t.codigo, t.tipos, a.data_inicio, a.data_fim, c.cnpj, c.pfx_cifrado, c.senha_cifrada, o.nome,
         c.procurador,
         -- MEI na planilha da SEFAZ (mesmo CNPJ, mesmo escritório): a NFS-e sai com o ano todo na primeira vez
         (exists (select 1 from public.xml_mei_cadastros m where m.org_id = e.org_id and m.cnpj = e.cnpj and m.ativo and a.competencia >= m.inicio_mei and (m.fim_mei is null or a.competencia <= m.fim_mei)) or (not exists (select 1 from public.xml_mei_cadastros m where m.org_id = e.org_id and m.cnpj = e.cnpj) and exists (select 1 from public.xml_empresas s where s.org_id = e.org_id and s.cnpj = e.cnpj and 'mei' = any(s.tipos)))),
         not public.xml_mei_pode_consultar(e.org_id,e.cnpj,a.competencia)
    from public.xml_tarefas t
    join public.organizacoes o on o.id = t.org_id
    join public.xml_agendamentos a on a.id = t.agendamento_id
    join public.xml_nfse_empresas e on e.id = t.nfse_empresa_id
    cross join lateral (
      -- o da própria empresa, senão o da matriz (mesma raiz), senão o do escritório (procuração)
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada, (c.cnpj <> e.cnpj and not (length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8))) as procurador
        from public.xml_nfse_certificados c
       where c.org_id = e.org_id and (a.certificado_id is null or c.id = a.certificado_id)  -- o escolhido no agendamento
         and ((length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8)) or c.procurador)
       order by (c.cnpj = e.cnpj) desc, (length(c.cnpj) = 14 and left(c.cnpj, 8) = left(e.cnpj, 8)) desc,
                (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where t.id = any(v_ids)
   order by t.criado_em;
end $$;

revoke all on function public.xml_nfse_pegar_lote(text, integer) from public, anon, authenticated;
grant execute on function public.xml_nfse_pegar_lote(text, integer) to service_role;

create or replace function public.xml_nfse_pegar_lote_v2(p_robo text, p_max integer default 10)
returns table (id uuid, cnpj text, nome text, codigo text, tipos text[], data_inicio date, data_fim date,
               certificado_cnpj text, pfx_cifrado text, senha_cifrada text, org_id uuid, org_nome text, procurador boolean, mei boolean, mei_bloqueado boolean)
-- Executa com as permissões do proprietário. A concessão ao serviço limita quem pode chamar.
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
#variable_conflict use_column
begin
  update public.xml_tarefas t
     set status = 'pendente', iniciado_em = null, robo = null, tentativa_id = null, reserva_ate = null
    from public.xml_agendamentos a, public.organizacoes o
   where t.agendamento_id = a.id and a.origem = 'nfse' and o.id = t.org_id and o.ativo
     and t.status = 'processando'
     and coalesce(t.reserva_ate, t.iniciado_em + interval '90 minutes') <= statement_timestamp();

  update public.xml_tarefas t set status = 'erro', concluido_em = now(),
         mensagem = 'Empresa ou agendamento da NFS-e incompatível com a organização da tarefa.'
    from public.xml_agendamentos a, public.organizacoes o
   where t.agendamento_id = a.id and a.origem = 'nfse' and o.id = t.org_id and o.ativo
     and t.status = 'pendente' and a.executar_em <= now()
       and t.tentativa_id is null and t.reserva_ate is null
       and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
     and (a.org_id <> t.org_id or t.empresa_id is not null or not exists (
       select 1 from public.xml_nfse_empresas e
       where e.id = t.nfse_empresa_id and e.org_id = t.org_id and e.cnpj = t.ie
     ));

  update public.xml_tarefas t set status = 'certificado', concluido_em = now(),
         mensagem = 'Sem certificado A1 autorizado da empresa, matriz ou procurador nesta organização.'
    from public.xml_agendamentos a, public.organizacoes o, public.xml_nfse_empresas e
   where t.agendamento_id = a.id and a.org_id = t.org_id and a.origem = 'nfse' and a.executar_em <= now()
     and o.id = t.org_id and o.ativo and t.empresa_id is null and t.status = 'pendente'
       and t.tentativa_id is null and t.reserva_ate is null
       and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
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
     where t.status = 'pendente' and a.origem = 'nfse' and a.executar_em <= now() and t.empresa_id is null
       and t.tentativa_id is null and t.reserva_ate is null
       and (t.tentar_novamente_em is null or t.tentar_novamente_em <= statement_timestamp())
     order by a.executar_em, t.criado_em, t.id
     limit greatest(1, least(p_max, 50))
     for update of t skip locked for share of a, o, e
  ), retiradas as (
    update public.xml_tarefas t set status = 'processando', iniciado_em = now(), robo = p_robo,
           tentar_novamente_em = null
      from lote l where t.id = l.id returning t.id
  )
  select l.id, l.cnpj, l.nome, l.codigo, l.tipos, l.data_inicio, l.data_fim,
         l.certificado_cnpj, l.pfx_cifrado, l.senha_cifrada, l.org_id, l.org_nome, l.procurador,
         (exists (select 1 from public.xml_mei_cadastros m
                   where m.org_id = l.org_id and m.cnpj = l.cnpj and m.ativo
                     and l.competencia >= m.inicio_mei and (m.fim_mei is null or l.competencia <= m.fim_mei))
          or (not exists (select 1 from public.xml_mei_cadastros m where m.org_id = l.org_id and m.cnpj = l.cnpj)
              and exists (select 1 from public.xml_empresas s where s.org_id = l.org_id and s.cnpj = l.cnpj and 'mei' = any(s.tipos)))),
         not public.xml_mei_pode_consultar(l.org_id, l.cnpj, l.competencia)
    from lote l join retiradas r on r.id = l.id
   order by l.executar_em, l.criado_em, l.id;
end $$;

revoke all on function public.xml_nfse_pegar_lote_v2(text, integer) from public, anon, authenticated;
grant execute on function public.xml_nfse_pegar_lote_v2(text, integer) to service_role;

notify pgrst, 'reload schema';
commit;

-- ========================================================================= Monitor Fiscal · NFC-e (65)
-- Monitor Fiscal · NFC-e (65): cupons de venda emitidos pela empresa.
-- O robô descobre as notas pela numeração de cada série (consulta de protocolo da SVRS com o A1 do emitente),
-- confere a situação, baixa o DANFE da consulta pública da SEFAZ e monta o XML de importação para o sistema contábil.
-- Reaplicável, sem apagar dados.
begin;

create table if not exists public.xml_nfce_monitor (
  id               uuid primary key default gen_random_uuid(),
  org_id           uuid not null references public.organizacoes(id) on delete cascade,
  cnpj             text not null check (cnpj ~ '^[0-9]{14}$'),
  nome             text not null default '',
  codigo           text not null default '',
  uf               text not null default '',
  cuf              text not null default '' check (cuf ~ '^([0-9]{2})?$'),
  ativo            boolean not null default true,
  danfe            boolean not null default true,      -- baixar o DANFE da consulta pública (captcha) e montar DANFC-e e XML
  xml_referencia   text,                               -- XML autorizado de uma NFC-e da empresa: modelo do XML de importação
  reconsultar      boolean not null default false,     -- pedido do cliente: consultar de novo a situação das notas
  status           text not null default 'fila'
                   check (status in ('fila', 'processando', 'ok', 'erro', 'certificado', 'referencia')),
  mensagem         text not null default '',
  proxima_consulta timestamptz not null default now(),
  ultima_consulta  timestamptz,
  ultima_nota_em   timestamptz,
  iniciado_em      timestamptz,
  robo             text,
  tentativa_id     uuid,
  adicionado_por   uuid references auth.users(id) on delete set null,
  criado_em        timestamptz not null default now(),
  unique (org_id, cnpj)
);
alter table public.xml_nfce_monitor add column if not exists tentativa_id uuid;
create index if not exists xml_nfce_monitor_fila_idx on public.xml_nfce_monitor (proxima_consulta) where ativo;

-- Uma linha por série: de onde a busca parte e até onde a numeração já foi conferida
create table if not exists public.xml_nfce_series (
  monitor_id       uuid not null references public.xml_nfce_monitor(id) on delete cascade,
  serie            text not null check (serie ~ '^[0-9]{3}$'),
  chave_referencia text not null check (chave_referencia ~ '^[0-9]{44}$'),
  maior_numero     integer,                            -- maior número com nota encontrada
  menor_consultado integer,                            -- até onde o histórico para trás já foi olhado
  vagos            integer[] not null default '{}',    -- números sem nota no meio da sequência (conferidos de novo)
  atualizado_em    timestamptz not null default now(),
  primary key (monitor_id, serie)
);

create table if not exists public.xml_nfce_notas (
  org_id          uuid not null references public.organizacoes(id) on delete cascade,
  chave           text not null check (chave ~ '^[0-9]{44}$'),
  cnpj            text not null,                       -- a empresa monitorada (emitente)
  serie           text not null default '',
  numero          integer not null default 0,
  emissao         timestamptz,
  valor           numeric(15,2),
  situacao        text not null default 'pendente' check (situacao in ('pendente', 'autorizada', 'cancelada', 'denegada')),
  protocolo       text not null default '',
  autorizacao     timestamptz,
  consumidor_doc  text not null default '',
  consumidor_nome text not null default '',
  pdf_sefaz       boolean not null default false,      -- PDF "Imprimir DANFE NFC-e" salvo na pasta da empresa
  danfce          boolean not null default false,      -- DANFC-e de bobina salvo na pasta da empresa
  xml_importacao  text,                                -- XML de importação (nfeProc sem assinatura) para o sistema contábil
  conferencia     text not null default '',            -- contas que não fecharam no PDF: fica fora do pacote
  reaproveitada   boolean not null default false,      -- número emitido fora da sequência da série
  reler           boolean not null default false,      -- pedido do cliente: ler o PDF da SEFAZ de novo
  situacao_em     timestamptz,                         -- última consulta da situação na SEFAZ
  xml_pronto      boolean generated always as (xml_importacao is not null and conferencia = '') stored,
  encontrada_em   timestamptz not null default now(),
  primary key (org_id, chave)
);
alter table public.xml_nfce_notas alter column situacao set default 'pendente';
alter table public.xml_nfce_notas drop constraint if exists xml_nfce_notas_situacao_check;
alter table public.xml_nfce_notas add constraint xml_nfce_notas_situacao_check
  check (situacao in ('pendente', 'autorizada', 'cancelada', 'denegada'));
create index if not exists xml_nfce_notas_empresa_idx on public.xml_nfce_notas (org_id, cnpj, emissao desc);

alter table public.xml_nfce_monitor enable row level security;
alter table public.xml_nfce_series  enable row level security;
alter table public.xml_nfce_notas   enable row level security;
drop policy if exists xml_nfce_monitor_ler on public.xml_nfce_monitor;
create policy xml_nfce_monitor_ler on public.xml_nfce_monitor for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));
drop policy if exists xml_nfce_series_ler on public.xml_nfce_series;
create policy xml_nfce_series_ler on public.xml_nfce_series for select to authenticated
  using (exists (select 1 from public.xml_nfce_monitor m where m.id = monitor_id
                  and ((select public.sou_admin()) or m.org_id = (select public.minha_org()))));
drop policy if exists xml_nfce_notas_ler on public.xml_nfce_notas;
create policy xml_nfce_notas_ler on public.xml_nfce_notas for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));
-- o XML de referência e os XML de importação são lidos pelas rotas do portal (servidor), não pelo navegador
revoke select on public.xml_nfce_monitor from anon, authenticated;
grant select (id, org_id, cnpj, nome, codigo, uf, cuf, ativo, danfe, reconsultar, status, mensagem, proxima_consulta,
              ultima_consulta, ultima_nota_em, criado_em) on public.xml_nfce_monitor to authenticated;
revoke select on public.xml_nfce_notas from anon, authenticated;
grant select (org_id, chave, cnpj, serie, numero, emissao, valor, situacao, protocolo, autorizacao, consumidor_doc,
              consumidor_nome, pdf_sefaz, danfce, conferencia, reaproveitada, reler, situacao_em, encontrada_em, xml_pronto)
  on public.xml_nfce_notas to authenticated;
grant select on public.xml_nfce_series to authenticated;

-- Fila do robô: empresas cuja consulta venceu, com o A1 dela (ou o da matriz, mesma raiz do CNPJ), as séries,
-- os números já conhecidos e as notas que esperam a situação ou os documentos
drop function if exists public.xml_nfce_pegar_monitor(text, integer);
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
         mensagem = 'Sem certificado A1 desta empresa (nem da matriz). Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8));

  update public.xml_nfce_monitor m set status = 'referencia', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Informe uma NFC-e de cada série para o robô começar a busca.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfce_series s where s.monitor_id = m.id);

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfce_monitor m
     where m.ativo and m.status not in ('processando', 'certificado', 'referencia') and m.proxima_consulta <= now()
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfce_monitor set status = 'processando', iniciado_em = clock_timestamp(), robo = p_robo, tentativa_id = gen_random_uuid()
   where xml_nfce_monitor.id = any(v_ids);

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.uf, m.cuf, m.danfe, m.reconsultar, m.xml_referencia, o.nome,
         c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('serie', s.serie, 'chave_referencia', s.chave_referencia,
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos)
                                     order by s.serie)
                     from public.xml_nfce_series s where s.monitor_id = m.id), '[]'::jsonb),
         -- números já encontrados, por série: não são procurados de novo
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfce_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
         -- notas autorizadas que ainda esperam o PDF da SEFAZ (ou que o cliente pediu para ler de novo)
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie) order by d.reler desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.reler, n.emissao from public.xml_nfce_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada'
                              and (n.reler or not n.pdf_sefaz or n.xml_importacao is null)
                            order by n.reler desc, n.emissao desc limit 200) d), '[]'::jsonb),
         -- Descobertas ainda sem situação confirmada têm prioridade, independentemente da competência.
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima
                             from public.xml_nfce_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and n.emissao > now() - interval '120 days')
                                            or (n.emissao > now() - interval '2 days'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours'))))
                            order by pendente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfce_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8)
       order by (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
end $$;

-- Antes de publicar arquivos, confirma e prorroga a reserva vigente.
create or replace function public.xml_nfce_confirmar(p_id uuid, p_tentativa uuid)
returns boolean language plpgsql security invoker set search_path = '' as $$
begin
  update public.xml_nfce_monitor
     set iniciado_em = clock_timestamp()
   where id = p_id and status = 'processando' and ativo and tentativa_id = p_tentativa
     and iniciado_em > clock_timestamp() - interval '90 minutes';
  return found;
end $$;

create or replace function public.xml_nfce_devolver(p_id uuid, p_tentativa uuid)
returns boolean language plpgsql security invoker set search_path = '' as $$
begin
  update public.xml_nfce_monitor
     set status = 'fila', iniciado_em = null, robo = null, tentativa_id = null
   where id = p_id and status = 'processando' and tentativa_id = p_tentativa
     and iniciado_em > clock_timestamp() - interval '90 minutes';
  return found;
end $$;

-- O robô devolve a rodada: grava as notas (sem perder o que já se sabia), o estado de cada série e quando
-- consultar de novo (o horário do escritório no dia seguinte, ou daqui a p_espera_minutos quando a SEFAZ pediu)
drop function if exists public.xml_nfce_concluir(uuid, jsonb, jsonb, text, text, integer, boolean);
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
      or m.iniciado_em <= clock_timestamp() - interval '90 minutes' then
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
    atualizado_em = now()
    from jsonb_to_recordset(coalesce(p_series, '[]'::jsonb)) as x(serie text, maior_numero integer, menor_consultado integer, vagos integer[])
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

-- Ações do portal (quem é do escritório da empresa, ou o administrador)
create or replace function public.xml_nfce_consultar_agora(p_id uuid) returns timestamptz
language plpgsql security definer set search_path = public as $$
declare v timestamptz;
begin
  update public.xml_nfce_monitor
     set proxima_consulta = now(), status = case when status in ('erro', 'certificado', 'referencia') then 'fila' else status end
   where id = p_id and ativo and status <> 'processando'
     and (org_id = (select public.minha_org()) or public.sou_admin())
  returning proxima_consulta into v;
  return v;
end $$;

create or replace function public.xml_nfce_pedir_reconsulta(p_id uuid) returns boolean
language plpgsql security definer set search_path = public as $$
begin
  update public.xml_nfce_monitor set reconsultar = true, proxima_consulta = now(),
         status = case when status in ('erro', 'certificado', 'referencia') then 'fila' else status end
   where id = p_id and ativo and status <> 'processando'
     and (org_id = (select public.minha_org()) or public.sou_admin());
  return found;
end $$;

create or replace function public.xml_nfce_pedir_releitura(p_id uuid, p_chave text) returns boolean
language plpgsql security definer set search_path = public as $$
declare m public.xml_nfce_monitor;
begin
  select * into m from public.xml_nfce_monitor
   where id = p_id and (org_id = (select public.minha_org()) or public.sou_admin());
  if not found then return false; end if;
  update public.xml_nfce_notas set reler = true where org_id = m.org_id and cnpj = m.cnpj and chave = p_chave and situacao = 'autorizada';
  if not found then return false; end if;
  update public.xml_nfce_monitor set proxima_consulta = now(),
         status = case when status in ('erro', 'certificado', 'referencia') then 'fila' else status end
   where id = p_id and status <> 'processando';
  return true;
end $$;

-- Totais do mês por empresa, sob a RLS das notas
create or replace function public.xml_nfce_resumo(p_inicio timestamptz, p_fim timestamptz)
returns jsonb language sql stable security invoker set search_path = '' as $$
  select coalesce(jsonb_agg(to_jsonb(r)), '[]'::jsonb) from (
    select org_id, cnpj, count(*) as notas,
           coalesce(sum(valor) filter (where situacao = 'autorizada'), 0) as valor,
           count(*) filter (where situacao = 'cancelada') as canceladas,
           count(*) filter (where situacao = 'autorizada' and not xml_pronto) as conferir,
           max(emissao) as ultima, array_agg(distinct serie) as series
      from public.xml_nfce_notas
     where emissao >= p_inicio and emissao < p_fim
     group by org_id, cnpj) r
$$;

grant select (id, status, ativo, tentativa_id, iniciado_em), update (status, iniciado_em, robo, tentativa_id)
  on public.xml_nfce_monitor to service_role;

revoke all on function public.xml_nfce_confirmar(uuid, uuid) from public, anon, authenticated;
revoke all on function public.xml_nfce_devolver(uuid, uuid) from public, anon, authenticated;
grant execute on function public.xml_nfce_confirmar(uuid, uuid) to service_role;
grant execute on function public.xml_nfce_devolver(uuid, uuid) to service_role;
revoke all on function public.xml_nfce_pegar_monitor(text, integer) from public, anon, authenticated;
revoke all on function public.xml_nfce_concluir(uuid, uuid, jsonb, jsonb, text, text, integer, boolean) from public, anon, authenticated;
grant execute on function public.xml_nfce_pegar_monitor(text, integer) to service_role;
grant execute on function public.xml_nfce_concluir(uuid, uuid, jsonb, jsonb, text, text, integer, boolean) to service_role;
revoke all on function public.xml_nfce_consultar_agora(uuid) from public, anon;
revoke all on function public.xml_nfce_pedir_reconsulta(uuid) from public, anon;
revoke all on function public.xml_nfce_pedir_releitura(uuid, text) from public, anon;
revoke all on function public.xml_nfce_resumo(timestamptz, timestamptz) from public, anon;
grant execute on function public.xml_nfce_consultar_agora(uuid) to authenticated;
grant execute on function public.xml_nfce_pedir_reconsulta(uuid) to authenticated;
grant execute on function public.xml_nfce_pedir_releitura(uuid, text) to authenticated;
grant execute on function public.xml_nfce_resumo(timestamptz, timestamptz) to authenticated;

-- ========================================================================= Monitor Fiscal · NF-e (55) emitidas
-- (igual a migrations/20261206120000_monitor_nfe_emitidas.sql)

create table if not exists public.xml_nfe_emit_monitor (
  id               uuid primary key default gen_random_uuid(),
  org_id           uuid not null references public.organizacoes(id) on delete cascade,
  cnpj             text not null check (cnpj ~ '^[0-9]{14}$'),
  nome             text not null default '',
  codigo           text not null default '',
  uf               text not null default '',
  cuf              text not null default '' check (cuf ~ '^([0-9]{2})?$'),
  ie               text not null default '',             -- lida do XML enviado (só para conferência)
  ativo            boolean not null default true,
  baixar_xml       boolean not null default true,        -- baixar o XML autorizado no Portal DF-e da SVRS
  reconsultar      boolean not null default false,       -- pedido do cliente: consultar de novo a situação das notas
  status           text not null default 'fila'
                   check (status in ('fila', 'processando', 'ok', 'erro', 'certificado', 'referencia')),
  mensagem         text not null default '',
  proxima_consulta timestamptz not null default now(),
  ultima_consulta  timestamptz,
  ultima_nota_em   timestamptz,
  iniciado_em      timestamptz,
  robo             text,
  tentativa_id     uuid,
  adicionado_por   uuid references auth.users(id) on delete set null,
  criado_em        timestamptz not null default now(),
  unique (org_id, cnpj)
);
create index if not exists xml_nfe_emit_monitor_fila_idx on public.xml_nfe_emit_monitor (proxima_consulta) where ativo;

-- Uma linha por série: de onde a busca parte, até onde a numeração já foi conferida e se a captura está ligada
create table if not exists public.xml_nfe_emit_series (
  monitor_id       uuid not null references public.xml_nfe_emit_monitor(id) on delete cascade,
  serie            text not null check (serie ~ '^[0-9]{3}$'),
  chave_referencia text not null check (chave_referencia ~ '^[0-9]{44}$'),
  ativa            boolean not null default true,
  maior_numero     integer,
  menor_consultado integer,
  vagos            integer[] not null default '{}',
  atualizado_em    timestamptz not null default now(),
  primary key (monitor_id, serie)
);

create table if not exists public.xml_nfe_emit_notas (
  org_id            uuid not null references public.organizacoes(id) on delete cascade,
  chave             text not null check (chave ~ '^[0-9]{44}$'),
  cnpj              text not null,                        -- a empresa monitorada (emitente)
  serie             text not null default '',
  numero            integer not null default 0,
  emissao           timestamptz,
  valor             numeric(15,2),
  situacao          text not null default 'pendente' check (situacao in ('pendente', 'autorizada', 'cancelada', 'denegada')),
  protocolo         text not null default '',
  autorizacao       timestamptz,
  destinatario_doc  text not null default '',
  destinatario_nome text not null default '',
  natureza          text not null default '',
  xml               text,                                 -- XML autorizado (nfeProc), lido pelas rotas do servidor
  danfe             boolean not null default false,       -- DANFE gerado do XML na pasta da empresa
  arquivos          boolean not null default false,       -- XML salvo na pasta da empresa (Google Drive)
  problema_xml      text not null default '',             -- por que o XML ainda não veio
  reaproveitada     boolean not null default false,
  situacao_em       timestamptz,
  xml_pronto        boolean generated always as (xml is not null) stored,
  encontrada_em     timestamptz not null default now(),
  primary key (org_id, chave)
);
create index if not exists xml_nfe_emit_notas_empresa_idx on public.xml_nfe_emit_notas (org_id, cnpj, emissao desc);

alter table public.xml_nfe_emit_monitor enable row level security;
alter table public.xml_nfe_emit_series  enable row level security;
alter table public.xml_nfe_emit_notas   enable row level security;
drop policy if exists xml_nfe_emit_monitor_ler on public.xml_nfe_emit_monitor;
create policy xml_nfe_emit_monitor_ler on public.xml_nfe_emit_monitor for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));
drop policy if exists xml_nfe_emit_series_ler on public.xml_nfe_emit_series;
create policy xml_nfe_emit_series_ler on public.xml_nfe_emit_series for select to authenticated
  using (exists (select 1 from public.xml_nfe_emit_monitor m where m.id = monitor_id
                  and ((select public.sou_admin()) or m.org_id = (select public.minha_org()))));
drop policy if exists xml_nfe_emit_notas_ler on public.xml_nfe_emit_notas;
create policy xml_nfe_emit_notas_ler on public.xml_nfe_emit_notas for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));
-- o XML autorizado é lido pelas rotas do portal (servidor), não pelo navegador
revoke all on public.xml_nfe_emit_monitor, public.xml_nfe_emit_series, public.xml_nfe_emit_notas from anon, authenticated;
grant select on public.xml_nfe_emit_monitor to authenticated;
grant select on public.xml_nfe_emit_series to authenticated;
grant select (org_id, chave, cnpj, serie, numero, emissao, valor, situacao, protocolo, autorizacao, destinatario_doc,
              destinatario_nome, natureza, danfe, arquivos, problema_xml, reaproveitada, situacao_em, encontrada_em, xml_pronto)
  on public.xml_nfe_emit_notas to authenticated;

-- Fila do robô: empresas cuja consulta venceu, com o A1 dela (ou o da matriz, mesma raiz do CNPJ), as séries ligadas,
-- os números já conhecidos e as notas que esperam a situação ou o XML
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
         mensagem = 'Sem certificado A1 desta empresa (nem da matriz). Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8));

  update public.xml_nfe_emit_monitor m set status = 'referencia', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Falta nota de referência: informe a chave (ou o XML) de uma NF-e emitida de cada série.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa);

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfe_emit_monitor m
     where m.ativo and m.status not in ('processando', 'certificado', 'referencia') and m.proxima_consulta <= now()
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfe_emit_monitor set status = 'processando', iniciado_em = clock_timestamp(), robo = p_robo,
         tentativa_id = gen_random_uuid()
   where xml_nfe_emit_monitor.id = any(v_ids);

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.uf, m.cuf, m.baixar_xml, m.reconsultar, o.nome,
         c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('serie', s.serie, 'chave_referencia', s.chave_referencia,
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos)
                                     order by s.serie)
                     from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa), '[]'::jsonb),
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfe_emit_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
         -- autorizadas que ainda não estão na pasta: as com XML enviado pelo escritório (qualquer data) e as sem XML
         -- dos últimos 180 dias (depois disso a consulta completa da SEFAZ não mostra mais a nota)
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie, 'xml', d.xml)
                                    order by d.tem_xml desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.emissao, n.xml, n.xml is not null as tem_xml
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada' and not n.arquivos
                              and (n.xml is not null or n.emissao > now() - interval '180 days')
                            order by n.xml is not null desc, n.emissao desc limit 200) d), '[]'::jsonb),
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and n.emissao > now() - interval '120 days')
                                            or (n.emissao > now() - interval '2 days'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours'))))
                            order by pendente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfe_emit_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8)
       order by (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
end $$;

create or replace function public.xml_nfe_emit_confirmar(p_id uuid, p_tentativa uuid)
returns boolean language plpgsql security invoker set search_path = '' as $$
begin
  update public.xml_nfe_emit_monitor
     set iniciado_em = clock_timestamp()
   where id = p_id and status = 'processando' and ativo and tentativa_id = p_tentativa
     and iniciado_em > clock_timestamp() - interval '90 minutes';
  return found;
end $$;

create or replace function public.xml_nfe_emit_devolver(p_id uuid, p_tentativa uuid)
returns boolean language plpgsql security invoker set search_path = '' as $$
begin
  update public.xml_nfe_emit_monitor
     set status = 'fila', iniciado_em = null, robo = null, tentativa_id = null
   where id = p_id and status = 'processando' and tentativa_id = p_tentativa
     and iniciado_em > clock_timestamp() - interval '90 minutes';
  return found;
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
      or m.iniciado_em <= clock_timestamp() - interval '90 minutes' then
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
    atualizado_em = now()
    from jsonb_to_recordset(coalesce(p_series, '[]'::jsonb)) as x(serie text, maior_numero integer, menor_consultado integer, vagos integer[])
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

-- Ações do portal (quem é do escritório da empresa, ou o administrador)
create or replace function public.xml_nfe_emit_consultar_agora(p_id uuid) returns timestamptz
language plpgsql security definer set search_path = public as $$
declare v timestamptz;
begin
  update public.xml_nfe_emit_monitor
     set proxima_consulta = now(), status = case when status in ('erro', 'certificado', 'referencia') then 'fila' else status end
   where id = p_id and ativo and status <> 'processando'
     and (org_id = (select public.minha_org()) or public.sou_admin())
  returning proxima_consulta into v;
  return v;
end $$;

create or replace function public.xml_nfe_emit_pedir_reconsulta(p_id uuid) returns boolean
language plpgsql security definer set search_path = public as $$
begin
  update public.xml_nfe_emit_monitor set reconsultar = true, proxima_consulta = now(),
         status = case when status in ('erro', 'certificado', 'referencia') then 'fila' else status end
   where id = p_id and ativo and status <> 'processando'
     and (org_id = (select public.minha_org()) or public.sou_admin());
  return found;
end $$;

-- Totais do período por empresa, sob a RLS das notas
create or replace function public.xml_nfe_emit_resumo(p_inicio timestamptz, p_fim timestamptz)
returns jsonb language sql stable security invoker set search_path = '' as $$
  select coalesce(jsonb_agg(to_jsonb(r)), '[]'::jsonb) from (
    select org_id, cnpj, count(*) as notas,
           coalesce(sum(valor) filter (where situacao = 'autorizada'), 0) as valor,
           count(*) filter (where situacao = 'cancelada') as canceladas,
           count(*) filter (where situacao = 'autorizada' and not xml_pronto) as sem_xml,
           max(emissao) as ultima, array_agg(distinct serie) as series
      from public.xml_nfe_emit_notas
     where emissao >= p_inicio and emissao < p_fim
     group by org_id, cnpj) r
$$;

grant select (id, status, ativo, tentativa_id, iniciado_em), update (status, iniciado_em, robo, tentativa_id)
  on public.xml_nfe_emit_monitor to service_role;

revoke all on function public.xml_nfe_emit_confirmar(uuid, uuid) from public, anon, authenticated;
revoke all on function public.xml_nfe_emit_devolver(uuid, uuid) from public, anon, authenticated;
revoke all on function public.xml_nfe_emit_pegar_monitor(text, integer) from public, anon, authenticated;
revoke all on function public.xml_nfe_emit_concluir(uuid, uuid, jsonb, jsonb, text, text, integer, boolean) from public, anon, authenticated;
grant execute on function public.xml_nfe_emit_confirmar(uuid, uuid) to service_role;
grant execute on function public.xml_nfe_emit_devolver(uuid, uuid) to service_role;
grant execute on function public.xml_nfe_emit_pegar_monitor(text, integer) to service_role;
grant execute on function public.xml_nfe_emit_concluir(uuid, uuid, jsonb, jsonb, text, text, integer, boolean) to service_role;
revoke all on function public.xml_nfe_emit_consultar_agora(uuid) from public, anon;
revoke all on function public.xml_nfe_emit_pedir_reconsulta(uuid) from public, anon;
revoke all on function public.xml_nfe_emit_resumo(timestamptz, timestamptz) from public, anon;
grant execute on function public.xml_nfe_emit_consultar_agora(uuid) to authenticated;
grant execute on function public.xml_nfe_emit_pedir_reconsulta(uuid) to authenticated;
grant execute on function public.xml_nfe_emit_resumo(timestamptz, timestamptz) to authenticated;

-- NOTA: este arquivo repete as migrações, na ordem em que foram aplicadas (os testes de banco exigem o texto igual).
-- Por isso xml_nfe_emit_pegar_monitor, xml_nfce_pegar_monitor e as funções *_concluir aparecem mais de uma vez: vale a
-- ÚLTIMA definição de cada uma, que está no fim do arquivo (migrações 20261211130000 e 20261211140000).
-- Monitor NF-e emitidas: o XML das notas sem arquivo passa a ser pedido em qualquer data.
-- Antes só se pediam as dos últimos 180 dias, o prazo da consulta completa da SEFAZ. O robô agora busca o XML
-- pela chave na API do Meu Danfe (robo/meudanfe.py), que acha notas antigas também. Só as autorizadas que ainda
-- não estão na pasta (not n.arquivos) entram na lista: uma nota com XML salvo não é pedida (nem paga) de novo.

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
         mensagem = 'Sem certificado A1 desta empresa (nem da matriz). Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8));

  update public.xml_nfe_emit_monitor m set status = 'referencia', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Falta nota de referência: informe a chave (ou o XML) de uma NF-e emitida de cada série.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa);

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfe_emit_monitor m
     where m.ativo and m.status not in ('processando', 'certificado', 'referencia') and m.proxima_consulta <= now()
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfe_emit_monitor set status = 'processando', iniciado_em = clock_timestamp(), robo = p_robo,
         tentativa_id = gen_random_uuid()
   where xml_nfe_emit_monitor.id = any(v_ids);

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.uf, m.cuf, m.baixar_xml, m.reconsultar, o.nome,
         c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('serie', s.serie, 'chave_referencia', s.chave_referencia,
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos)
                                     order by s.serie)
                     from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa), '[]'::jsonb),
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfe_emit_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
         -- autorizadas que ainda não estão na pasta, de qualquer data: o Meu Danfe busca a nota na Receita mesmo
         -- depois dos 180 dias da consulta completa da SEFAZ. Primeiro as com XML enviado pelo escritório.
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie, 'xml', d.xml)
                                    order by d.tem_xml desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.emissao, n.xml, n.xml is not null as tem_xml
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada' and not n.arquivos
                            order by n.xml is not null desc, n.emissao desc limit 200) d), '[]'::jsonb),
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and n.emissao > now() - interval '120 days')
                                            or (n.emissao > now() - interval '2 days'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours'))))
                            order by pendente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfe_emit_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8)
       order by (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
end $$;

revoke all on function public.xml_nfe_emit_pegar_monitor(text, integer) from public, anon, authenticated;
grant execute on function public.xml_nfe_emit_pegar_monitor(text, integer) to service_role;

-- Saldos das APIs pagas (painel do administrador)

create table if not exists public.xml_api_saldos (
  servico        text primary key check (servico in ('2captcha', 'meudanfe')),
  saldo          numeric(14, 4),
  unidade        text not null default '' check (unidade in ('', 'USD', 'BRL')),
  uso_mes        integer not null default 0 check (uso_mes >= 0),
  mes            text not null default to_char(now() at time zone 'America/Sao_Paulo', 'YYYY-MM'),
  aviso          text not null default '',
  aviso_em       timestamptz,
  atualizado_em  timestamptz not null default now()
);

alter table public.xml_api_saldos enable row level security;
drop policy if exists xml_api_saldos_ler on public.xml_api_saldos;
create policy xml_api_saldos_ler on public.xml_api_saldos for select to authenticated using ((select public.sou_admin()));
revoke all on public.xml_api_saldos from anon, authenticated;
grant select on public.xml_api_saldos to authenticated;

-- p_saldo nulo mantém o saldo anterior; p_aviso nulo mantém o aviso, '' limpa; p_usos soma no mês (zera na virada)
create or replace function public.xml_api_registrar_saldo(p_servico text, p_saldo numeric, p_unidade text,
                                                          p_usos integer, p_aviso text)
returns void language plpgsql security definer set search_path = public as $$
declare
  v_mes text := to_char(now() at time zone 'America/Sao_Paulo', 'YYYY-MM');
begin
  if p_servico not in ('2captcha', 'meudanfe') then
    raise exception 'serviço desconhecido: %', p_servico;
  end if;
  if coalesce(p_usos, 0) < 0 then
    raise exception 'uso negativo: %', p_usos;
  end if;
  insert into public.xml_api_saldos as s (servico, saldo, unidade, uso_mes, mes, aviso, aviso_em, atualizado_em)
  values (p_servico, p_saldo, coalesce(p_unidade, ''), coalesce(p_usos, 0), v_mes, coalesce(p_aviso, ''),
          case when coalesce(p_aviso, '') <> '' then now() end, now())
  on conflict (servico) do update set
    saldo = coalesce(excluded.saldo, s.saldo),
    unidade = coalesce(nullif(p_unidade, ''), s.unidade),
    uso_mes = case when s.mes = v_mes then s.uso_mes + coalesce(p_usos, 0) else coalesce(p_usos, 0) end,
    mes = v_mes,
    aviso = coalesce(p_aviso, s.aviso),
    aviso_em = case when p_aviso is null then s.aviso_em when p_aviso = '' then null
                    when p_aviso = s.aviso then s.aviso_em else now() end,
    atualizado_em = now();
end $$;

revoke all on function public.xml_api_registrar_saldo(text, numeric, text, integer, text) from public, anon, authenticated;
grant execute on function public.xml_api_registrar_saldo(text, numeric, text, integer, text) to service_role;

notify pgrst, 'reload schema';
commit;

-- Troca ou renovação do certificado A1 reativa os monitores parados por "certificado".
-- O robô marca o monitor como "certificado" quando o A1 está vencido, ilegível ou recusado, e a fila não o escolhe
-- mais. Antes, enviar o certificado novo não mudava nada: o monitor ficava parado até alguém clicar em "Consultar
-- agora". Agora, ao gravar um A1 válido, os monitores da mesma organização e da mesma raiz de CNPJ (a matriz atende
-- as filiais, como na escolha do certificado pela fila) voltam para a fila. Reaplicável, sem apagar dados.
begin;

create or replace function public.xml_monitores_reativar_certificado()
returns trigger language plpgsql security definer set search_path = public as $$
begin
  -- certificado já vencido não reativa nada: o robô o recusaria de novo
  if new.validade is not null and new.validade <= now() then
    return new;
  end if;
  update public.xml_nfce_monitor m
     set status = 'fila', mensagem = '', proxima_consulta = now()
   where m.org_id = new.org_id and m.ativo and m.status = 'certificado'
     and left(m.cnpj, 8) = left(new.cnpj, 8);
  update public.xml_nfe_emit_monitor m
     set status = 'fila', mensagem = '', proxima_consulta = now()
   where m.org_id = new.org_id and m.ativo and m.status = 'certificado'
     and left(m.cnpj, 8) = left(new.cnpj, 8);
  -- Monitor Fiscal das recebidas: a distribuição do Ambiente Nacional pede 1 hora entre consultas
  update public.xml_nfe_monitor m
     set status = 'fila', mensagem = '',
         proxima_consulta = greatest(now(), coalesce(m.ultima_consulta, now()) + interval '1 hour')
   where m.org_id = new.org_id and m.ativo and m.status = 'certificado'
     and left(m.cnpj, 8) = left(new.cnpj, 8);
  return new;
end $$;

revoke all on function public.xml_monitores_reativar_certificado() from public, anon, authenticated;

drop trigger if exists xml_monitores_reativar_certificado on public.xml_nfse_certificados;
create trigger xml_monitores_reativar_certificado
  after insert or update of pfx_cifrado, senha_cifrada, validade on public.xml_nfse_certificados
  for each row execute function public.xml_monitores_reativar_certificado();

notify pgrst, 'reload schema';
commit;
-- Teto do "Reconsultar" (decisão da PO, PO-78-19): a competência atual e as duas anteriores (em dezembro: dezembro,
-- novembro e outubro). Antes o teto era de 120 dias corridos, que não coincidia com mês nenhum. Só muda esse filtro
-- de xml_nfce_pegar_monitor e xml_nfe_emit_pegar_monitor; o resto das funções é o da versão anterior. Reaplicável.
begin;

drop function if exists public.xml_nfce_pegar_monitor(text, integer);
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
         mensagem = 'Sem certificado A1 desta empresa (nem da matriz). Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8));

  update public.xml_nfce_monitor m set status = 'referencia', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Informe uma NFC-e de cada série para o robô começar a busca.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfce_series s where s.monitor_id = m.id);

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfce_monitor m
     where m.ativo and m.status not in ('processando', 'certificado', 'referencia') and m.proxima_consulta <= now()
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfce_monitor set status = 'processando', iniciado_em = clock_timestamp(), robo = p_robo, tentativa_id = gen_random_uuid()
   where xml_nfce_monitor.id = any(v_ids);

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.uf, m.cuf, m.danfe, m.reconsultar, m.xml_referencia, o.nome,
         c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('serie', s.serie, 'chave_referencia', s.chave_referencia,
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos)
                                     order by s.serie)
                     from public.xml_nfce_series s where s.monitor_id = m.id), '[]'::jsonb),
         -- números já encontrados, por série: não são procurados de novo
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfce_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
         -- notas autorizadas que ainda esperam o PDF da SEFAZ (ou que o cliente pediu para ler de novo)
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie) order by d.reler desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.reler, n.emissao from public.xml_nfce_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada'
                              and (n.reler or not n.pdf_sefaz or n.xml_importacao is null)
                            order by n.reler desc, n.emissao desc limit 200) d), '[]'::jsonb),
         -- Descobertas ainda sem situação confirmada têm prioridade, independentemente da competência.
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima
                             from public.xml_nfce_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and n.emissao >= (date_trunc('month', now() at time zone 'America/Fortaleza') - interval '2 months') at time zone 'America/Fortaleza')
                                            or (n.emissao > now() - interval '2 days'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours'))))
                            order by pendente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfce_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8)
       order by (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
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
         mensagem = 'Sem certificado A1 desta empresa (nem da matriz). Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8));

  update public.xml_nfe_emit_monitor m set status = 'referencia', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Falta nota de referência: informe a chave (ou o XML) de uma NF-e emitida de cada série.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa);

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfe_emit_monitor m
     where m.ativo and m.status not in ('processando', 'certificado', 'referencia') and m.proxima_consulta <= now()
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfe_emit_monitor set status = 'processando', iniciado_em = clock_timestamp(), robo = p_robo,
         tentativa_id = gen_random_uuid()
   where xml_nfe_emit_monitor.id = any(v_ids);

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.uf, m.cuf, m.baixar_xml, m.reconsultar, o.nome,
         c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('serie', s.serie, 'chave_referencia', s.chave_referencia,
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos)
                                     order by s.serie)
                     from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa), '[]'::jsonb),
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfe_emit_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
         -- autorizadas que ainda não estão na pasta, de qualquer data: o Meu Danfe busca a nota na Receita mesmo
         -- depois dos 180 dias da consulta completa da SEFAZ. Primeiro as com XML enviado pelo escritório.
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie, 'xml', d.xml)
                                    order by d.tem_xml desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.emissao, n.xml, n.xml is not null as tem_xml
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada' and not n.arquivos
                            order by n.xml is not null desc, n.emissao desc limit 200) d), '[]'::jsonb),
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and n.emissao >= (date_trunc('month', now() at time zone 'America/Fortaleza') - interval '2 months') at time zone 'America/Fortaleza')
                                            or (n.emissao > now() - interval '2 days'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours'))))
                            order by pendente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfe_emit_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8)
       order by (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
end $$;

revoke all on function public.xml_nfce_pegar_monitor(text, integer) from public, anon, authenticated;
grant execute on function public.xml_nfce_pegar_monitor(text, integer) to service_role;
revoke all on function public.xml_nfe_emit_pegar_monitor(text, integer) from public, anon, authenticated;
grant execute on function public.xml_nfe_emit_pegar_monitor(text, integer) to service_role;

notify pgrst, 'reload schema';
commit;
-- Estado por número vago (PO-78-17): para cada número sem nota, o dia em que foi visto e a última reconsulta. O robô
-- reconsulta no máximo uma vez por dia, até o fim da competência (visto nos dias 29 a 31: até o dia 2 do mês seguinte),
-- e depois marca o número como encerrado. Coluna nova (json: número -> {visto, ultima, encerrado}); vagos que já
-- existem ficam sem registro e começam a contar no primeiro dia em que o robô os reconsultar. Reaplicável.
begin;

alter table public.xml_nfce_series add column if not exists vagos_estado jsonb not null default '{}'::jsonb;
alter table public.xml_nfe_emit_series add column if not exists vagos_estado jsonb not null default '{}'::jsonb;

drop function if exists public.xml_nfce_pegar_monitor(text, integer);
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
         mensagem = 'Sem certificado A1 desta empresa (nem da matriz). Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8));

  update public.xml_nfce_monitor m set status = 'referencia', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Informe uma NFC-e de cada série para o robô começar a busca.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfce_series s where s.monitor_id = m.id);

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfce_monitor m
     where m.ativo and m.status not in ('processando', 'certificado', 'referencia') and m.proxima_consulta <= now()
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfce_monitor set status = 'processando', iniciado_em = clock_timestamp(), robo = p_robo, tentativa_id = gen_random_uuid()
   where xml_nfce_monitor.id = any(v_ids);

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.uf, m.cuf, m.danfe, m.reconsultar, m.xml_referencia, o.nome,
         c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('serie', s.serie, 'chave_referencia', s.chave_referencia,
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos, 'vagos_estado', s.vagos_estado)
                                     order by s.serie)
                     from public.xml_nfce_series s where s.monitor_id = m.id), '[]'::jsonb),
         -- números já encontrados, por série: não são procurados de novo
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfce_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
         -- notas autorizadas que ainda esperam o PDF da SEFAZ (ou que o cliente pediu para ler de novo)
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie) order by d.reler desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.reler, n.emissao from public.xml_nfce_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada'
                              and (n.reler or not n.pdf_sefaz or n.xml_importacao is null)
                            order by n.reler desc, n.emissao desc limit 200) d), '[]'::jsonb),
         -- Descobertas ainda sem situação confirmada têm prioridade, independentemente da competência.
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima
                             from public.xml_nfce_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and n.emissao >= (date_trunc('month', now() at time zone 'America/Fortaleza') - interval '2 months') at time zone 'America/Fortaleza')
                                            or (n.emissao > now() - interval '2 days'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours'))))
                            order by pendente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfce_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8)
       order by (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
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
         mensagem = 'Sem certificado A1 desta empresa (nem da matriz). Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8));

  update public.xml_nfe_emit_monitor m set status = 'referencia', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Falta nota de referência: informe a chave (ou o XML) de uma NF-e emitida de cada série.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa);

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfe_emit_monitor m
     where m.ativo and m.status not in ('processando', 'certificado', 'referencia') and m.proxima_consulta <= now()
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfe_emit_monitor set status = 'processando', iniciado_em = clock_timestamp(), robo = p_robo,
         tentativa_id = gen_random_uuid()
   where xml_nfe_emit_monitor.id = any(v_ids);

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.uf, m.cuf, m.baixar_xml, m.reconsultar, o.nome,
         c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('serie', s.serie, 'chave_referencia', s.chave_referencia,
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos, 'vagos_estado', s.vagos_estado)
                                     order by s.serie)
                     from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa), '[]'::jsonb),
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfe_emit_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
         -- autorizadas que ainda não estão na pasta, de qualquer data: o Meu Danfe busca a nota na Receita mesmo
         -- depois dos 180 dias da consulta completa da SEFAZ. Primeiro as com XML enviado pelo escritório.
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie, 'xml', d.xml)
                                    order by d.tem_xml desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.emissao, n.xml, n.xml is not null as tem_xml
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada' and not n.arquivos
                            order by n.xml is not null desc, n.emissao desc limit 200) d), '[]'::jsonb),
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and n.emissao >= (date_trunc('month', now() at time zone 'America/Fortaleza') - interval '2 months') at time zone 'America/Fortaleza')
                                            or (n.emissao > now() - interval '2 days'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours'))))
                            order by pendente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfe_emit_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8)
       order by (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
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
      or m.iniciado_em <= clock_timestamp() - interval '90 minutes' then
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
      or m.iniciado_em <= clock_timestamp() - interval '90 minutes' then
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

revoke all on function public.xml_nfce_pegar_monitor(text, integer) from public, anon, authenticated;
grant execute on function public.xml_nfce_pegar_monitor(text, integer) to service_role;
revoke all on function public.xml_nfe_emit_pegar_monitor(text, integer) from public, anon, authenticated;
grant execute on function public.xml_nfe_emit_pegar_monitor(text, integer) to service_role;
revoke all on function public.xml_nfce_concluir(uuid, uuid, jsonb, jsonb, text, text, integer, boolean) from public, anon, authenticated;
grant execute on function public.xml_nfce_concluir(uuid, uuid, jsonb, jsonb, text, text, integer, boolean) to service_role;
revoke all on function public.xml_nfe_emit_concluir(uuid, uuid, jsonb, jsonb, text, text, integer, boolean) from public, anon, authenticated;
grant execute on function public.xml_nfe_emit_concluir(uuid, uuid, jsonb, jsonb, text, text, integer, boolean) to service_role;

notify pgrst, 'reload schema';
commit;

-- R27 (V1.0.0): escritório inativo não reserva monitor. As 3 funções de reserva passam a exigir organizações ativas.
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
         mensagem = 'Sem certificado A1 desta empresa (nem da matriz). Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8));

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

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.uf, m.cuf, m.danfe, m.reconsultar, m.xml_referencia, o.nome,
         c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('serie', s.serie, 'chave_referencia', s.chave_referencia,
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos, 'vagos_estado', s.vagos_estado)
                                     order by s.serie)
                     from public.xml_nfce_series s where s.monitor_id = m.id), '[]'::jsonb),
         -- números já encontrados, por série: não são procurados de novo
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfce_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
         -- notas autorizadas que ainda esperam o PDF da SEFAZ (ou que o cliente pediu para ler de novo)
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie) order by d.reler desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.reler, n.emissao from public.xml_nfce_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada'
                              and (n.reler or not n.pdf_sefaz or n.xml_importacao is null)
                            order by n.reler desc, n.emissao desc limit 200) d), '[]'::jsonb),
         -- Descobertas ainda sem situação confirmada têm prioridade, independentemente da competência.
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima
                             from public.xml_nfce_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and n.emissao >= (date_trunc('month', now() at time zone 'America/Fortaleza') - interval '2 months') at time zone 'America/Fortaleza')
                                            or (n.emissao > now() - interval '2 days'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours'))))
                            order by pendente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfce_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8)
       order by (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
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
         mensagem = 'Sem certificado A1 desta empresa (nem da matriz). Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8));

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

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.uf, m.cuf, m.baixar_xml, m.reconsultar, o.nome,
         c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('serie', s.serie, 'chave_referencia', s.chave_referencia,
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos, 'vagos_estado', s.vagos_estado)
                                     order by s.serie)
                     from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa), '[]'::jsonb),
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfe_emit_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
         -- autorizadas que ainda não estão na pasta, de qualquer data: o Meu Danfe busca a nota na Receita mesmo
         -- depois dos 180 dias da consulta completa da SEFAZ. Primeiro as com XML enviado pelo escritório.
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie, 'xml', d.xml)
                                    order by d.tem_xml desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.emissao, n.xml, n.xml is not null as tem_xml
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada' and not n.arquivos
                            order by n.xml is not null desc, n.emissao desc limit 200) d), '[]'::jsonb),
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and n.emissao >= (date_trunc('month', now() at time zone 'America/Fortaleza') - interval '2 months') at time zone 'America/Fortaleza')
                                            or (n.emissao > now() - interval '2 days'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours'))))
                            order by pendente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfe_emit_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8)
       order by (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
end $$;
create or replace function public.xml_nfe_pegar_monitor(p_robo text, p_max integer default 5)
returns table (id uuid, cnpj text, nome text, codigo text, ciencia boolean, ultimo_nsu bigint, org_nome text,
               certificado_cnpj text, pfx_cifrado text, senha_cifrada text, pendentes jsonb)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_ids uuid[];
begin
  update public.xml_nfe_monitor set status = 'fila', iniciado_em = null, robo = null
   where status = 'processando' and iniciado_em < now() - interval '90 minutes';

  update public.xml_nfe_monitor m set status = 'certificado', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Sem certificado A1 desta empresa (nem da matriz). Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8));

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfe_monitor m
     where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
       and exists (select 1 from public.organizacoes o where o.id = m.org_id and o.ativo)
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfe_monitor set status = 'processando', iniciado_em = now(), robo = p_robo where xml_nfe_monitor.id = any(v_ids);

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.ciencia, m.ultimo_nsu, o.nome, c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('chave', n.chave, 'manifestada', f.manifestada)
                                    order by n.xml_consultado_em nulls first, n.encontrada_em desc, n.chave)
                     from (values (true), (false)) f(manifestada)
                     cross join lateral (
                       select n.chave, n.xml_consultado_em, n.encontrada_em from public.xml_nfe_notas n
                        where n.org_id = m.org_id and n.cnpj = m.cnpj and not n.completa and n.situacao = 'autorizada'
                          and not n.xml_fora_prazo and (n.manifestada_em is not null) = f.manifestada
                          and n.encontrada_em > now() - interval '90 days'
                        order by n.xml_consultado_em nulls first, n.encontrada_em desc, n.chave limit 100
                     ) n), '[]'::jsonb)
    from public.xml_nfe_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8)
       order by (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
end $$;

-- R28 (V1.0.0): NF-e recebidas passam a ter tentativa vigente, como NFC-e e NF-e emitidas.
-- Uma execução vencida (90 min) que devolva o resultado tarde não pode concluir a reserva de outra execução.
alter table public.xml_nfe_monitor add column if not exists tentativa_id uuid;

drop function if exists public.xml_nfe_pegar_monitor(text, integer);
create or replace function public.xml_nfe_pegar_monitor(p_robo text, p_max integer default 5)
returns table (id uuid, cnpj text, nome text, codigo text, ciencia boolean, ultimo_nsu bigint, org_nome text,
               certificado_cnpj text, pfx_cifrado text, senha_cifrada text, pendentes jsonb, tentativa_id uuid)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_ids uuid[];
begin
  update public.xml_nfe_monitor set status = 'fila', iniciado_em = null, robo = null, tentativa_id = null
   where status = 'processando' and iniciado_em < now() - interval '90 minutes';

  update public.xml_nfe_monitor m set status = 'certificado', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Sem certificado A1 desta empresa (nem da matriz). Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8));

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfe_monitor m
     where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
       and exists (select 1 from public.organizacoes o where o.id = m.org_id and o.ativo)
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfe_monitor set status = 'processando', iniciado_em = now(), robo = p_robo, tentativa_id = gen_random_uuid() where xml_nfe_monitor.id = any(v_ids);

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.ciencia, m.ultimo_nsu, o.nome, c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('chave', n.chave, 'manifestada', f.manifestada)
                                    order by n.xml_consultado_em nulls first, n.encontrada_em desc, n.chave)
                     from (values (true), (false)) f(manifestada)
                     cross join lateral (
                       select n.chave, n.xml_consultado_em, n.encontrada_em from public.xml_nfe_notas n
                        where n.org_id = m.org_id and n.cnpj = m.cnpj and not n.completa and n.situacao = 'autorizada'
                          and not n.xml_fora_prazo and (n.manifestada_em is not null) = f.manifestada
                          and n.encontrada_em > now() - interval '90 days'
                        order by n.xml_consultado_em nulls first, n.encontrada_em desc, n.chave limit 100
                     ) n), '[]'::jsonb), m.tentativa_id
    from public.xml_nfe_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8)
       order by (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
end $$;
revoke all on function public.xml_nfe_pegar_monitor(text, integer) from public, anon, authenticated;
grant execute on function public.xml_nfe_pegar_monitor(text, integer) to service_role;

drop function if exists public.xml_nfe_concluir(uuid, bigint, bigint, jsonb, text, text, integer);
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
      or m.iniciado_em <= clock_timestamp() - interval '90 minutes' then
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
revoke all on function public.xml_nfe_concluir(uuid, bigint, bigint, jsonb, text, text, integer, uuid) from public, anon, authenticated;
grant execute on function public.xml_nfe_concluir(uuid, bigint, bigint, jsonb, text, text, integer, uuid) to service_role;

-- Spec 02 (V1.0.0): uma tarefa ativa por escritório, pedido repetido bloqueado por 30 min e cancelamento que vale também durante a execução.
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
                  and exists (select 1 from public.xml_tarefas t where t.agendamento_id = g.id and t.status in ('pendente', 'processando'))
                  and not exists (select 1 from jsonb_to_recordset(p_empresas) x(id uuid, tipos text[])
                                   where not exists (select 1 from public.xml_tarefas t
                                                      where t.agendamento_id = g.id and t.status in ('pendente', 'processando')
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

-- Spec 01 (V1.0.0), R26: NF-e recebidas gravadas pela identidade do escritório (org_id + CNPJ), como NFC-e e emitidas.
-- O robô deixa de montar a pasta pelo nome do escritório e recusa monitor sem org_id (não volta à árvore antiga).
begin;

drop function if exists public.xml_nfe_pegar_monitor(text, integer);
create or replace function public.xml_nfe_pegar_monitor(p_robo text, p_max integer default 5)
returns table (id uuid, cnpj text, nome text, codigo text, ciencia boolean, ultimo_nsu bigint, org_nome text,
               certificado_cnpj text, pfx_cifrado text, senha_cifrada text, pendentes jsonb, tentativa_id uuid,
               org_id uuid)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_ids uuid[];
begin
  update public.xml_nfe_monitor set status = 'fila', iniciado_em = null, robo = null, tentativa_id = null
   where status = 'processando' and iniciado_em < now() - interval '90 minutes';

  update public.xml_nfe_monitor m set status = 'certificado', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Sem certificado A1 desta empresa (nem da matriz). Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8));

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfe_monitor m
     where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
       and exists (select 1 from public.organizacoes o where o.id = m.org_id and o.ativo)
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfe_monitor set status = 'processando', iniciado_em = now(), robo = p_robo, tentativa_id = gen_random_uuid() where xml_nfe_monitor.id = any(v_ids);

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.ciencia, m.ultimo_nsu, o.nome, c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('chave', n.chave, 'manifestada', f.manifestada)
                                    order by n.xml_consultado_em nulls first, n.encontrada_em desc, n.chave)
                     from (values (true), (false)) f(manifestada)
                     cross join lateral (
                       select n.chave, n.xml_consultado_em, n.encontrada_em from public.xml_nfe_notas n
                        where n.org_id = m.org_id and n.cnpj = m.cnpj and not n.completa and n.situacao = 'autorizada'
                          and not n.xml_fora_prazo and (n.manifestada_em is not null) = f.manifestada
                          and n.encontrada_em > now() - interval '90 days'
                        order by n.xml_consultado_em nulls first, n.encontrada_em desc, n.chave limit 100
                     ) n), '[]'::jsonb), m.tentativa_id, m.org_id
    from public.xml_nfe_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8)
       order by (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
end $$;
revoke all on function public.xml_nfe_pegar_monitor(text, integer) from public, anon, authenticated;
grant execute on function public.xml_nfe_pegar_monitor(text, integer) to service_role;

notify pgrst, 'reload schema';
commit;

-- PO-78-28 (21/12/2026): "Suspensão em processamento". Suspender o escritório (ativo = false) bloqueia na hora o
-- acesso e todo efeito de tarefa no banco; a parte do Drive (cópia periódica na VPS) só fica completa quando o robô
-- confirma que nenhuma cópia está em curso e que a próxima já exclui o escritório. Até lá o portal mostra
-- "Suspensão em processamento"; depois, "Suspenso". Reativar ou suspender de novo recomeça a confirmação.
begin;

alter table public.organizacoes add column if not exists suspensao_efetiva_em timestamptz;

create or replace function public.organizacoes_suspensao_recomeca()
returns trigger language plpgsql set search_path = pg_catalog, pg_temp as $$
begin
  if new.ativo or new.ativo is distinct from old.ativo then
    new.suspensao_efetiva_em := null;
  end if;
  return new;
end $$;

drop trigger if exists organizacoes_suspensao_recomeca on public.organizacoes;
create trigger organizacoes_suspensao_recomeca before update on public.organizacoes
  for each row execute function public.organizacoes_suspensao_recomeca();

create or replace function public.xml_confirmar_suspensoes(p_orgs uuid[])
returns integer language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
  v_n integer;
begin
  update public.organizacoes o set suspensao_efetiva_em = clock_timestamp()
   where o.id = any(coalesce(p_orgs, '{}'::uuid[])) and not o.ativo and o.suspensao_efetiva_em is null;
  get diagnostics v_n = row_count;
  return v_n;
end $$;
revoke all on function public.xml_confirmar_suspensoes(uuid[]) from public, anon, authenticated;
grant execute on function public.xml_confirmar_suspensoes(uuid[]) to service_role;

notify pgrst, 'reload schema';
commit;

-- PO-78-28 (22/12/2026, revisor C, P3-A): a confirmação da suspensão vale só para a suspensão que o robô conferiu.
-- Antes, reativar e suspender de novo entre a conferência e a gravação marcava "Suspenso" uma suspensão que ninguém
-- conferiu. suspensa_em identifica cada suspensão; o robô a lê antes de conferir e a devolve ao confirmar.
begin;

alter table public.organizacoes add column if not exists suspensa_em timestamptz;

create or replace function public.organizacoes_suspensao_recomeca()
returns trigger language plpgsql set search_path = pg_catalog, pg_temp as $$
begin
  if new.ativo then
    new.suspensao_efetiva_em := null;
    new.suspensa_em := null;
  elsif new.ativo is distinct from old.ativo then
    new.suspensao_efetiva_em := null;
    new.suspensa_em := clock_timestamp();
  end if;
  return new;
end $$;

drop function if exists public.xml_confirmar_suspensoes(uuid[]);
create or replace function public.xml_confirmar_suspensoes(p_orgs uuid[], p_suspensas_em timestamptz[])
returns integer language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
  v_n integer;
begin
  if cardinality(p_orgs) is distinct from cardinality(p_suspensas_em) then
    raise exception 'Cada escritório precisa da marca da sua suspensão.' using errcode = '22023';
  end if;
  -- "is not distinct from": escritório já suspenso antes desta migração não tem suspensa_em
  update public.organizacoes o set suspensao_efetiva_em = clock_timestamp()
    from unnest(p_orgs, p_suspensas_em) as c(id, suspensa_em)
   where o.id = c.id and not o.ativo and o.suspensao_efetiva_em is null
     and o.suspensa_em is not distinct from c.suspensa_em;
  get diagnostics v_n = row_count;
  return v_n;
end $$;
revoke all on function public.xml_confirmar_suspensoes(uuid[], timestamptz[]) from public, anon, authenticated;
grant execute on function public.xml_confirmar_suspensoes(uuid[], timestamptz[]) to service_role;

notify pgrst, 'reload schema';
commit;

-- >>> 20261223100000 (registro de entrega)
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

-- >>> 20261224100000 (fila, pausa e repetição)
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

-- Spec 05. Mesma assinatura e privilégios das reservas. Uma oferta não equivale a download.
-- O documento continua elegível até que a conclusão confirme o resultado.
alter table public.xml_nfce_notas add column if not exists oferta_em timestamptz;
alter table public.xml_nfe_emit_notas add column if not exists oferta_em timestamptz;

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
               where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada' and (n.reler or not n.pdf_sefaz or n.xml_importacao is null)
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
                                         and substring(h.chave, 3, 4) < substring(s.chave_referencia, 3, 4)))
                                     order by s.serie)
                     from public.xml_nfce_series s where s.monitor_id = m.id), '[]'::jsonb),
         -- números já encontrados, por série: não são procurados de novo
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfce_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
         -- notas autorizadas que ainda esperam o PDF da SEFAZ (ou que o cliente pediu para ler de novo)
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie) order by d.reler desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.reler, n.emissao from public.xml_nfce_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada'
                              and (n.reler or not n.pdf_sefaz or n.xml_importacao is null)
                            and n.oferta_em = m.iniciado_em) d), '[]'::jsonb),
         -- Descobertas ainda sem situação confirmada têm prioridade, independentemente da competência.
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima
                             from public.xml_nfce_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and coalesce(to_char(n.emissao at time zone 'America/Fortaleza', 'YYMM'), substring(n.chave, 3, 4))
                                             between to_char((now() at time zone 'America/Fortaleza') - interval '2 months', 'YYMM')
                                                 and to_char(now() at time zone 'America/Fortaleza', 'YYMM'))
                                            or (coalesce(n.autorizacao, n.emissao) >= now() - interval '48 hours'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours'))))
                            order by pendente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfce_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8) and (c.validade is null or c.validade > now())
       order by (c.validade is not null) desc, (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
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
                                         and substring(h.chave, 3, 4) < substring(s.chave_referencia, 3, 4)))
                                     order by s.serie)
                     from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa), '[]'::jsonb),
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfe_emit_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
         -- autorizadas que ainda não estão na pasta, de qualquer data: o Meu Danfe busca a nota na Receita mesmo
         -- depois dos 180 dias da consulta completa da SEFAZ. Primeiro as com XML enviado pelo escritório.
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie, 'xml', d.xml)
                                    order by d.tem_xml desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.emissao, n.xml, n.xml is not null as tem_xml
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada' and not n.arquivos
                            and n.oferta_em = m.iniciado_em) d), '[]'::jsonb),
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and coalesce(to_char(n.emissao at time zone 'America/Fortaleza', 'YYMM'), substring(n.chave, 3, 4))
                                             between to_char((now() at time zone 'America/Fortaleza') - interval '2 months', 'YYMM')
                                                 and to_char(now() at time zone 'America/Fortaleza', 'YYMM'))
                                            or (coalesce(n.autorizacao, n.emissao) >= now() - interval '48 hours'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours'))))
                            order by pendente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfe_emit_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8) and (c.validade is null or c.validade > now())
       order by (c.validade is not null) desc, (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
end $$;

create or replace function public.xml_nfe_pegar_monitor(p_robo text, p_max integer default 5)
returns table (id uuid, cnpj text, nome text, codigo text, ciencia boolean, ultimo_nsu bigint, org_nome text,
               certificado_cnpj text, pfx_cifrado text, senha_cifrada text, pendentes jsonb, tentativa_id uuid,
               org_id uuid)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_ids uuid[];
begin
  update public.xml_nfe_monitor set status = 'fila', iniciado_em = null, robo = null, tentativa_id = null
   where status = 'processando' and iniciado_em < now() - interval '90 minutes';

  update public.xml_nfe_monitor m set status = 'certificado', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Sem certificado A1 vigente desta empresa ou da mesma raiz. Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8) and (c.validade is null or c.validade > now()));

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfe_monitor m
     where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
       and exists (select 1 from public.organizacoes o where o.id = m.org_id and o.ativo)
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfe_monitor set status = 'processando', iniciado_em = now(), robo = p_robo, tentativa_id = gen_random_uuid() where xml_nfe_monitor.id = any(v_ids);

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.ciencia, m.ultimo_nsu, o.nome, c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('chave', n.chave, 'manifestada', f.manifestada)
                                    order by n.xml_consultado_em nulls first, n.encontrada_em desc, n.chave)
                     from (values (true), (false)) f(manifestada)
                     cross join lateral (
                       select n.chave, n.xml_consultado_em, n.encontrada_em from public.xml_nfe_notas n
                        where n.org_id = m.org_id and n.cnpj = m.cnpj and not n.completa and n.situacao = 'autorizada'
                          and not n.xml_fora_prazo and (n.manifestada_em is not null) = f.manifestada
                          and n.encontrada_em > now() - interval '90 days'
                        order by n.xml_consultado_em nulls first, n.encontrada_em desc, n.chave limit 100
                     ) n), '[]'::jsonb), m.tentativa_id, m.org_id
    from public.xml_nfe_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8) and (c.validade is null or c.validade > now())
       order by (c.validade is not null) desc, (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
end $$;

-- Spec 05. (1) A nota achada só pela consulta de situação ainda não tem a data do documento: sem data, sumia do mês no portal.
-- Recebe uma data estimada, sempre dentro do mês da chave, até o XML ou o PDF trazer a verdadeira.
-- (2) Documento do Ambiente Nacional que não abre: o robô registra o NSU, tenta de novo e segue sem prender os seguintes.
alter table public.xml_nfce_notas add column if not exists emissao_estimada boolean not null default false;
alter table public.xml_nfe_emit_notas add column if not exists emissao_estimada boolean not null default false;
-- As telas leem por coluna: sem isto, a consulta inteira é recusada.
grant select (emissao_estimada) on public.xml_nfce_notas to authenticated;
grant select (emissao_estimada) on public.xml_nfe_emit_notas to authenticated;
alter table public.xml_nfe_monitor add column if not exists lacunas jsonb not null default '{}'::jsonb;

-- A autorização, se for do mês da chave. Depois dele (nota emitida no fim do mês), o último dia; sem ela, o primeiro.
create or replace function public.xml_emissao_estimada(p_chave text, p_autorizacao timestamptz)
returns timestamptz language plpgsql stable set search_path = pg_catalog, pg_temp as $$
declare
  v_inicio timestamp;
begin
  if substr(p_chave, 5, 2) !~ '^(0[1-9]|1[0-2])$' then return p_autorizacao; end if;
  v_inicio := make_timestamp(2000 + substr(p_chave, 3, 2)::int, substr(p_chave, 5, 2)::int, 1, 12, 0, 0);
  if p_autorizacao is null or (p_autorizacao at time zone 'America/Fortaleza') < date_trunc('month', v_inicio) then
    return v_inicio at time zone 'America/Fortaleza';
  end if;
  if (p_autorizacao at time zone 'America/Fortaleza') < date_trunc('month', v_inicio) + interval '1 month' then
    return p_autorizacao;
  end if;
  return (v_inicio + interval '1 month' - interval '1 day') at time zone 'America/Fortaleza';
end $$;
revoke all on function public.xml_emissao_estimada(text, timestamptz) from public, anon, authenticated;
grant execute on function public.xml_emissao_estimada(text, timestamptz) to service_role;

-- As antigas sem documento guardavam a própria autorização como emissão: também eram estimadas.
update public.xml_nfce_notas set emissao = public.xml_emissao_estimada(chave, autorizacao), emissao_estimada = true where emissao is null
    or (emissao = autorizacao and not pdf_sefaz);
update public.xml_nfe_emit_notas set emissao = public.xml_emissao_estimada(chave, autorizacao), emissao_estimada = true where emissao is null
    or (emissao = autorizacao and not arquivos and xml is null);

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
                                            reaproveitada, situacao_em, emissao_estimada)
    select m.org_id, d.chave, m.cnpj, coalesce(d.serie, substr(d.chave, 23, 3)), coalesce(d.numero, substr(d.chave, 26, 9)::integer),
           coalesce(d.emissao, public.xml_emissao_estimada(d.chave, d.autorizacao)), d.valor,
           case when d.situacao in ('autorizada', 'cancelada', 'denegada') then d.situacao else 'pendente' end,
           coalesce(d.protocolo, ''), d.autorizacao, coalesce(d.consumidor_doc, ''), coalesce(d.consumidor_nome, ''),
           coalesce(d.pdf_sefaz, false), coalesce(d.danfce, false), d.xml_importacao, coalesce(d.conferencia, ''),
           coalesce(d.reaproveitada, false), case when d.situacao_consultada then now() end, d.emissao is null
      from dados d
    on conflict (org_id, chave) do update set
      serie        = excluded.serie,
      numero       = excluded.numero,
      -- a data do documento sempre vale; a estimada só melhora outra estimada (nunca troca a real)
      emissao      = case when not excluded.emissao_estimada then excluded.emissao
                          when t.emissao is null or t.emissao_estimada
                            then public.xml_emissao_estimada(t.chave, coalesce(excluded.autorizacao, t.autorizacao))
                          else t.emissao end,
      emissao_estimada = excluded.emissao_estimada and (t.emissao is null or t.emissao_estimada),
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
                                               arquivos, problema_xml, reaproveitada, situacao_em, emissao_estimada)
    select m.org_id, d.chave, m.cnpj, coalesce(d.serie, substr(d.chave, 23, 3)), coalesce(d.numero, substr(d.chave, 26, 9)::integer),
           coalesce(d.emissao, public.xml_emissao_estimada(d.chave, d.autorizacao)), d.valor,
           case when d.situacao in ('autorizada', 'cancelada', 'denegada') then d.situacao else 'pendente' end,
           coalesce(d.protocolo, ''), d.autorizacao, coalesce(d.destinatario_doc, ''), coalesce(d.destinatario_nome, ''),
           coalesce(d.natureza, ''), case when d.documentos then d.xml end, coalesce(d.danfe, false),
           coalesce(d.arquivos, false), coalesce(d.problema_xml, ''), coalesce(d.reaproveitada, false),
           case when d.situacao_consultada then now() end, d.emissao is null
      from dados d
    on conflict (org_id, chave) do update set
      serie        = excluded.serie,
      numero       = excluded.numero,
      -- a data do documento sempre vale; a estimada só melhora outra estimada (nunca troca a real)
      emissao      = case when not excluded.emissao_estimada then excluded.emissao
                          when t.emissao is null or t.emissao_estimada
                            then public.xml_emissao_estimada(t.chave, coalesce(excluded.autorizacao, t.autorizacao))
                          else t.emissao end,
      emissao_estimada = excluded.emissao_estimada and (t.emissao is null or t.emissao_estimada),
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

-- NF-e recebidas: os NSU sem leitura são gravados com as notas e o cursor, na mesma transação.
drop function if exists public.xml_nfe_concluir(uuid, bigint, bigint, jsonb, text, text, integer, uuid);
create or replace function public.xml_nfe_concluir(p_id uuid, p_ultimo_nsu bigint, p_max_nsu bigint, p_notas jsonb,
                                                  p_status text, p_mensagem text, p_espera_minutos integer default 0,
                                                  p_tentativa uuid default null, p_lacunas jsonb default null)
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
    lacunas = case when jsonb_typeof(p_lacunas) = 'object' then p_lacunas else lacunas end,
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
revoke all on function public.xml_nfe_concluir(uuid, bigint, bigint, jsonb, text, text, integer, uuid, jsonb) from public, anon, authenticated;
grant execute on function public.xml_nfe_concluir(uuid, bigint, bigint, jsonb, text, text, integer, uuid, jsonb) to service_role;

-- Os NSU sem leitura das rodadas anteriores. Só a tentativa vigente, com o escritório ativo.
drop function if exists public.xml_nfe_lacunas(uuid, uuid, jsonb);
create or replace function public.xml_nfe_lacunas(p_id uuid, p_tentativa uuid)
returns jsonb language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select m.lacunas from public.xml_nfe_monitor m
   where m.id = p_id and m.status = 'processando' and m.ativo and p_tentativa is not null and m.tentativa_id = p_tentativa
     and m.iniciado_em > clock_timestamp() - interval '90 minutes'
     and exists (select 1 from public.organizacoes o where o.id = m.org_id and o.ativo)
$$;
revoke all on function public.xml_nfe_lacunas(uuid, uuid) from public, anon, authenticated;
grant execute on function public.xml_nfe_lacunas(uuid, uuid) to service_role;

-- PO-78-32: a suspensão para as coletas sem cancelar. Desfaz a versão que cancelava, onde ela chegou a ser aplicada.
drop trigger if exists xml_suspender_coletas on public.organizacoes;
drop function if exists public.xml_suspender_coletas();
drop trigger if exists xml_conferir_fila_ativa on public.xml_tarefas;
drop function if exists public.xml_conferir_fila_ativa();

-- PO-78-37: número pulado em um salto da numeração (NFC-e e NF-e emitidas) é consultado uma vez só. O portal avisa, e um
-- usuário do escritório confirma que está ciente do salto. A confirmação fica guardada com o nome e a hora.
create table if not exists public.xml_saltos_ciencia (
  id          uuid primary key default gen_random_uuid(),
  org_id      uuid not null references public.organizacoes(id) on delete cascade,
  modelo      text not null check (modelo in ('55', '65')),
  cnpj        text not null check (cnpj ~ '^[0-9]{14}$'),
  serie       text not null check (serie ~ '^[0-9]{3}$'),
  de          integer not null,
  ate         integer not null,
  ciente_por  uuid references auth.users(id) on delete set null,
  ciente_nome text not null,                             -- o nome na hora da confirmação: continua se o usuário for removido
  ciente_em   timestamptz not null default now(),
  check (de between 1 and ate),
  unique (org_id, modelo, cnpj, serie, de, ate)
);
alter table public.xml_saltos_ciencia enable row level security;
drop policy if exists xml_saltos_ciencia_ler on public.xml_saltos_ciencia;
create policy xml_saltos_ciencia_ler on public.xml_saltos_ciencia for select to authenticated
  using ((select public.sou_admin()) or org_id = (select public.minha_org()));
-- Só a função xml_salto_ciente escreve
revoke all on public.xml_saltos_ciencia from public, anon, authenticated, service_role;
grant select on public.xml_saltos_ciencia to authenticated, service_role;

-- Saltos de cada série e quem já confirmou a ciência, sob as regras de acesso de quem consulta. O robô marca o número com
-- "salto" depois da consulta; com algum número do trecho ainda por consultar ("novo"), o salto não aparece. A ciência de um
-- trecho vale para os menores dentro dele (nota encontrada depois no meio); se o salto crescer, é pedida de novo.
create or replace function public.xml_saltos_numeracao(p_monitor uuid default null)
returns table (modelo text, monitor_id uuid, org_id uuid, cnpj text, nome text, serie text, de integer, ate integer,
               ciente_nome text, ciente_em timestamptz, pode_confirmar boolean)
language sql stable security invoker set search_path = '' as $$
  with series as materialized (
    select '65'::text as modelo, m.id as monitor_id, m.org_id, m.cnpj, m.nome, s.serie, s.vagos, s.vagos_estado
      from public.xml_nfce_series s join public.xml_nfce_monitor m on m.id = s.monitor_id
     where (m.id = p_monitor or (p_monitor is null and m.ativo)) and s.vagos_estado::text like '%"salto"%'
    union all
    select '55', m.id, m.org_id, m.cnpj, m.nome, s.serie, s.vagos, s.vagos_estado
      from public.xml_nfe_emit_series s join public.xml_nfe_emit_monitor m on m.id = s.monitor_id
     where (m.id = p_monitor or (p_monitor is null and m.ativo)) and s.vagos_estado::text like '%"salto"%'
  ), numeros as (
    select v.modelo, v.monitor_id, v.serie, v.n,
           v.n - row_number() over (partition by v.modelo, v.monitor_id, v.serie order by v.n) as trecho
      from (select distinct s.modelo, s.monitor_id, s.serie, unnest(s.vagos) as n from series s) v
  ), marcas as (
    select s.modelo, s.monitor_id, s.serie, e.key, coalesce(e.value->>'salto', '') = 'true' as salto,
           coalesce(e.value->>'novo', '') = 'true' as novo
      from series s cross join lateral jsonb_each(s.vagos_estado) e
  ), saltos as (
    select n.modelo, n.monitor_id, n.serie, min(n.n) as de, max(n.n) as ate
      from numeros n left join marcas k
        on k.modelo = n.modelo and k.monitor_id = n.monitor_id and k.serie = n.serie and k.key = n.n::text
     group by n.modelo, n.monitor_id, n.serie, n.trecho
    having bool_or(coalesce(k.salto, false)) and not bool_or(coalesce(k.novo, false))
  )
  select s.modelo, s.monitor_id, s.org_id, s.cnpj, s.nome, s.serie, x.de, x.ate, c.ciente_nome, c.ciente_em,
         coalesce(s.org_id = (select public.minha_org()) and not (select public.sou_admin()), false)
    from saltos x join series s on s.modelo = x.modelo and s.monitor_id = x.monitor_id and s.serie = x.serie
    left join lateral (
      select k.ciente_nome, k.ciente_em from public.xml_saltos_ciencia k
       where k.org_id = s.org_id and k.modelo = s.modelo and k.cnpj = s.cnpj and k.serie = s.serie and k.de <= x.de and k.ate >= x.ate
       order by k.ciente_em limit 1) c on true
   order by s.nome, s.modelo, s.serie, x.de
$$;
revoke all on function public.xml_saltos_numeracao(uuid) from public, anon;
grant execute on function public.xml_saltos_numeracao(uuid) to authenticated;

-- A ciência é do escritório: a LotiVisse vê, mas não confirma por ele. Só vale para um salto que existe agora, e a primeira
-- confirmação é a que fica.
create or replace function public.xml_salto_ciente(p_monitor uuid, p_serie text, p_de integer, p_ate integer)
returns boolean language plpgsql security definer set search_path = '' as $$
declare v record;
begin
  if p_monitor is null then return false; end if;
  select x.* into v from public.xml_saltos_numeracao(p_monitor) x
   where x.serie = p_serie and x.de = p_de and x.ate = p_ate and x.pode_confirmar;
  if not found then return false; end if;
  if v.ciente_em is null then
    insert into public.xml_saltos_ciencia (org_id, modelo, cnpj, serie, de, ate, ciente_por, ciente_nome)
    select v.org_id, v.modelo, v.cnpj, v.serie, v.de, v.ate, p.id, coalesce(nullif(p.nome, ''), p.email, 'Usuário do escritório')
      from public.perfis p where p.id = (select auth.uid())
    on conflict (org_id, modelo, cnpj, serie, de, ate) do nothing;
  end if;
  return true;
end $$;
revoke all on function public.xml_salto_ciente(uuid, text, integer, integer) from public, anon;
grant execute on function public.xml_salto_ciente(uuid, text, integer, integer) to authenticated;

-- Spec 03, 02-F: quem entrega no Drive a pasta de uma origem do escritório. Sem valor, tudo segue como antes: a entrega
-- por tarefa e a cópia periódica. Com valor, a cópia periódica deixa a pasta de lado e só a entrega por tarefa, que o
-- banco autoriza arquivo por arquivo, escreve nela. Hoje só a SEFAZ-PB (ATF) tem essa entrega.
--   preparando: ninguém escreve. É a pausa em que se confirma que a cópia periódica já deixou a pasta de lado
--   nova:       só a entrega por tarefa escreve
--   pausada:    ninguém escreve. Depois de "nova" não há volta para a cópia periódica: ela levaria o que foi cancelado
-- "nova" ainda não pode ser ligada: a entrega por tarefa só leva os XMLs dos pedidos concluídos. Aviso do Sistema,
-- Conferir XML, certidões, faturas e Dossiê MEI deixariam de chegar. A migração que lhes der entrega própria a libera.
alter table public.organizacoes add column if not exists drive_rotas jsonb;
alter table public.organizacoes drop constraint if exists organizacoes_drive_rotas_check;
alter table public.organizacoes add constraint organizacoes_drive_rotas_check check (drive_rotas is null
  or coalesce(jsonb_typeof(drive_rotas) = 'object' and drive_rotas in (jsonb_build_object('sefaz_pb', 'preparando'),
     jsonb_build_object('sefaz_pb', 'nova'), jsonb_build_object('sefaz_pb', 'pausada')), false));

create or replace function public.xml_drive_rota_mudar() returns trigger
language plpgsql set search_path = pg_catalog, pg_temp as $$
declare
  v_de text := case when tg_op = 'UPDATE' then coalesce(old.drive_rotas->>'sefaz_pb', '') else '' end;
  v_para text := coalesce(new.drive_rotas->>'sefaz_pb', '');
begin
  if v_de = v_para or (v_de, v_para) in (('', 'preparando'), ('preparando', '')) then
    return new;
  end if;
  if v_para = 'nova' then
    raise exception 'A rota nova do Drive ainda não pode ser ligada: avisos, certidões e outros documentos do ATF não têm entrega própria.';
  end if;
  raise exception 'Rota do Drive: de "%" para "%" não é permitido.', v_de, v_para;
end $$;
drop trigger if exists xml_drive_rota_mudar on public.organizacoes;
create trigger xml_drive_rota_mudar before insert or update of drive_rotas on public.organizacoes
  for each row execute function public.xml_drive_rota_mudar();

-- Pergunta feita antes de cada arquivo: escritório ativo, rota aberta e tarefa ainda em entrega. Sem "true", nada é publicado.
create or replace function public.xml_entrega_autorizar(p_tarefa uuid, p_tentativa uuid)
returns boolean language plpgsql stable security definer set search_path = pg_catalog, pg_temp as $$
begin
  return exists (select 1 from public.xml_tarefas t join public.organizacoes o on o.id = t.org_id and o.ativo
                  where t.id = p_tarefa and t.tentativa_id = p_tentativa and t.status = 'entregando'
                    and (t.nfse_empresa_id is not null or coalesce(o.drive_rotas->>'sefaz_pb', '') not in ('preparando', 'pausada')));
end $$;
revoke all on function public.xml_entrega_autorizar(uuid, uuid) from public, anon, authenticated;
grant execute on function public.xml_entrega_autorizar(uuid, uuid) to service_role;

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

-- PO-78-38: suspender o escritório cancela tudo o que ainda não terminou de coletar, e liberar não retoma nada: para
-- continuar, é preciso um pedido novo. O que já foi coletado continua guardado e vai para o Drive na liberação.
-- Vale para os pedidos (ATF, NFS-e e reprocessamentos). Monitor Fiscal, NFC-e, NF-e emitidas e MEI têm filas próprias.
-- Aplicar depois da 20261224180000 e depois do robô novo: o antigo não conhece o motivo "suspensa".
begin;

-- As anteriores mudaram antes de serem aplicadas. Com a versão antiga delas, esta entraria e toda suspensão falharia depois. Reaplicar só algumas
-- também não serve: uma mais velha desfaz a função que outra mais nova trocou.
do $$ begin
  if not exists (select 1 from information_schema.columns where table_schema = 'public' and table_name = 'xml_tarefas' and column_name = 'suspensa_em') then
    raise exception 'Reaplique, em ordem, todas as migrações desde a 20261218100000 antes desta.';
  end if;
end $$;

-- A fila antes do escritório: quem reserva trava a tarefa e depois o escritório. Por comando, porque o gatilho da linha
-- já roda com o escritório travado.
create or replace function public.xml_suspensao_travar_fila() returns trigger
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  perform pg_advisory_xact_lock(hashtext('lotivisse_fila_tarefas'));
  return null;
end $$;

-- Com as permissões do proprietário: o portal suspende como service_role, que não pode mudar tarefa reservada.
create or replace function public.xml_suspensao_cancelar() returns trigger
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  -- nem o que terminou com erro volta sozinho às 22h
  update public.xml_agendamentos a set repete_erros = false where a.org_id = new.id and a.repete_erros;
  -- tentativa_id fica: se o robô já tinha terminado de coletar, é com ela que o resultado é registrado na liberação
  update public.xml_tarefas t
     set status = 'cancelado', concluido_em = now(), suspensa_em = clock_timestamp(),
         mensagem = 'Coleta cancelada porque o escritório foi suspenso. Para continuar, faça um novo pedido.',
         parada_tentativa = case when t.status = 'processando' then t.tentativa_id end,
         parada_ate = case when t.status = 'processando' then t.reserva_ate end, reserva_ate = null
   where t.org_id = new.id and t.status in ('pendente', 'processando');
  return null;
end $$;
revoke all on function public.xml_suspensao_travar_fila() from public, anon, authenticated, service_role;
revoke all on function public.xml_suspensao_cancelar() from public, anon, authenticated, service_role;

drop trigger if exists xml_suspensao_travar_fila on public.organizacoes;
create trigger xml_suspensao_travar_fila before update of ativo on public.organizacoes
  for each statement execute function public.xml_suspensao_travar_fila();
-- Também ao liberar: um pedido criado no mesmo instante da suspensão pode não ter sido visto por ela.
drop trigger if exists xml_suspensao_cancelar on public.organizacoes;
create trigger xml_suspensao_cancelar after update of ativo on public.organizacoes
  for each row when (old.ativo is distinct from new.ativo) execute function public.xml_suspensao_cancelar();

-- A repetição criada pelo administrador com o escritório suspenso seria cancelada em silêncio na liberação.
create or replace function public.xml_reprocessar_erros_sefaz(p_id uuid)
returns uuid language plpgsql security definer set search_path = public as $$
declare v_org uuid; v_id uuid;
begin
  select org_id into v_org from public.xml_agendamentos where id=p_id and origem='sefaz';
  if v_org is null or not exists(select 1 from public.perfis p where p.id=auth.uid() and p.ativo
    and (p.papel='admin' or (p.papel in ('gestor','usuario') and p.org_id=v_org))) then
    raise exception 'Sem permissão para reprocessar este agendamento';
  end if;
  if not exists(select 1 from public.organizacoes o where o.id=v_org and o.ativo) then
    raise exception 'Escritório suspenso' using errcode='PT423';
  end if;
  v_id:=public.xml_criar_reprocessamento_sefaz(p_id,false);
  if v_id is null then raise exception 'Aguarde o término do agendamento; é necessário haver empresas cadastradas com erro'; end if;
  return v_id;
end $$;

notify pgrst, 'reload schema';
commit;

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

-- PO-78-39 e PO-78-40: a NFS-e cancelada ou atrasada de um mês já consultado corrige também o faturamento registrado dele.
-- Robô novo com banco sem esta migração: a correção é ignorada e volta a ser enviada em cada pedido até entrar aqui.
begin;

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
  -- Mês de outro pedido que mudou no Portal Nacional: corrige só onde já havia consulta registrada, sem criar mês.
  update public.xml_mei_nfse_meses m
     set valor = r.valor, quantidade = r.quantidade, tarefa_id = new.id,
         iniciado_em = v_inicio, consultado_em = coalesce(new.concluido_em, now())
    from jsonb_to_recordset(coalesce(new.detalhes->'mei_nfse'->'refeitos', '[]')) as r(competencia date, valor numeric, quantidade integer)
   where m.org_id = new.org_id and m.cnpj = v_cnpj and m.competencia = r.competencia and v_inicio >= m.iniciado_em;
  return new;
end $$;

commit;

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

-- Spec 04: por que a entrega está parada e desde quando. O sino e o e-mail da LotiVisse leem daqui.
-- Rodar antes de atualizar o robô. O robô antigo continua valendo: ele chama xml_entrega_anotar, que não muda, e não informa o motivo.
begin;
set local lock_timeout = '5s';

alter table public.xml_tarefas add column if not exists entrega_falha text;
alter table public.xml_tarefas add column if not exists entrega_falha_desde timestamptz;
alter table public.xml_tarefas add column if not exists entrega_tentar_em timestamptz; -- última vez que alguém pediu para tentar agora
alter table public.xml_tarefas add column if not exists entrega_vista_em timestamptz; -- última notícia do robô sobre a entrega (de hora em hora)
alter table public.xml_tarefas drop constraint if exists xml_tarefas_entrega_falha_check;
alter table public.xml_tarefas add constraint xml_tarefas_entrega_falha_check check (entrega_falha in ('sem_destino', 'sem_espaco', 'sem_autorizacao',
  'drive_fora', 'destino_mudou', 'conflito', 'arquivo_perdido', 'original_ausente', 'sem_pasta', 'codigo_nfse', 'inesperada',
  'destino_ausente', 'danfe_pendente'));
create index if not exists xml_tarefas_entrega_falha_idx on public.xml_tarefas (org_id) where entrega_falha is not null;
update public.xml_tarefas set entrega_vista_em = clock_timestamp() where status = 'entregando' and entrega_vista_em is null;

-- Entregue, cancelada ou de volta à coleta: a falha acaba com a entrega, por onde quer que ela saia. Ao entrar em entrega, o prazo de
-- notícia do robô começa.
create or replace function public.xml_entrega_falha_encerrar() returns trigger language plpgsql set search_path = pg_catalog, pg_temp as $$
begin
  new.entrega_falha := null;
  new.entrega_falha_desde := null;
  new.entrega_vista_em := case when new.status = 'entregando' then clock_timestamp() end;
  return new;
end $$;
drop trigger if exists xml_entrega_falha_encerrar on public.xml_tarefas;
create trigger xml_entrega_falha_encerrar before update of status on public.xml_tarefas
  for each row when (old.status <> new.status and 'entregando' in (old.status, new.status)) execute function public.xml_entrega_falha_encerrar();

-- O tempo suspenso não conta: a entrega estava parada de propósito.
create or replace function public.xml_entrega_recontar() returns trigger language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  update public.xml_tarefas t set entrega_vista_em = clock_timestamp(), entrega_falha_desde = case when t.entrega_falha is not null then clock_timestamp() end
   where t.org_id = new.id and t.status = 'entregando';
  return null;
end $$;
drop trigger if exists xml_entrega_recontar on public.organizacoes;
create trigger xml_entrega_recontar after update of ativo on public.organizacoes
  for each row when (new.ativo and not old.ativo) execute function public.xml_entrega_recontar();

-- xml_entrega_anotar com o motivo. p_codigo: um dos acima; vazio encerra a falha (entrega em pausa); nulo não mexe nela (pasta ocupada).
create or replace function public.xml_entrega_anotar_falha(p_tarefa uuid, p_tentativa uuid, p_mensagem text, p_codigo text, p_caminho text default null)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_falha text := nullif(p_codigo, '');
begin
  if not public.xml_entrega_anotar(p_tarefa, p_tentativa, p_mensagem, p_caminho) then return false; end if;
  if p_codigo is not null then
    update public.xml_tarefas t set entrega_vista_em = clock_timestamp()
     where t.id = p_tarefa and t.status = 'entregando' and coalesce(t.entrega_vista_em, '-infinity') < clock_timestamp() - interval '1 hour';
    update public.xml_tarefas t set entrega_falha = v_falha, entrega_falha_desde = case when v_falha is not null then clock_timestamp() end
     where t.id = p_tarefa and t.status = 'entregando' and t.entrega_falha is distinct from v_falha;
  end if;
  return true;
end $$;

-- "Tentar agora": o robô lê a hora e zera a espera destes pedidos, sem coletar de novo. Uma vez por minuto. Devolve quantas empresas voltam a ser
-- tentadas. Ficam de fora os motivos que tentar de novo não resolve.
create or replace function public.xml_entrega_tentar_agora(p_agendamento uuid) returns integer
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_org uuid; v_n integer;
begin
  select g.org_id into v_org from public.xml_agendamentos g where g.id = p_agendamento;
  if v_org is null or not exists (select 1 from public.perfis p where p.id = auth.uid() and p.ativo and (p.papel = 'admin' or p.org_id = v_org)) then
    raise exception 'Sem permissão para este agendamento.' using errcode = '42501';
  end if;
  perform pg_advisory_xact_lock(hashtextextended('entrega:' || v_org::text, 0));
  if not exists (select 1 from public.organizacoes o where o.id = v_org and o.ativo) then
    raise exception 'Escritório suspenso.' using errcode = 'PT423';
  end if;
  update public.xml_tarefas t set entrega_tentar_em = clock_timestamp()
   where t.agendamento_id = p_agendamento and t.status = 'entregando' and t.entrega_falha not in ('sem_destino', 'destino_mudou', 'arquivo_perdido', 'original_ausente', 'sem_pasta',
           'codigo_nfse')
     and coalesce(t.entrega_tentar_em, '-infinity') < clock_timestamp() - interval '1 minute';
  get diagnostics v_n = row_count;
  return v_n;
end $$;

revoke all on function public.xml_entrega_tentar_agora(uuid) from public, anon, authenticated, service_role;
grant execute on function public.xml_entrega_tentar_agora(uuid) to authenticated;
revoke all on function public.xml_entrega_anotar_falha(uuid, uuid, text, text, text), public.xml_entrega_falha_encerrar(),
  public.xml_entrega_recontar() from public, anon, authenticated, service_role;
grant execute on function public.xml_entrega_anotar_falha(uuid, uuid, text, text, text) to service_role;

notify pgrst, 'reload schema';
commit;

-- Spec 04: e-mail à LotiVisse na primeira falha de entrega (REQ-ENTREGA-008). Um por falha: enquanto ela não se resolve, não sai outro;
-- resolvida e repetida, sai de novo. Falha de um escritório tem uma linha por escritório; a da instalação inteira, uma só.
-- Rodar depois da 20261230100000. Sem o portal novo, nada é enviado.
begin;
set local lock_timeout = '5s';

create table if not exists public.xml_entrega_emails (
  id uuid primary key default gen_random_uuid(),
  codigo text not null,
  org_id uuid references public.organizacoes(id) on delete cascade, -- nulo: a falha é da instalação inteira
  desde timestamptz not null,
  reservado_em timestamptz, -- alguém está enviando; vence em 15 minutos
  enviado_em timestamptz,
  encerrado_em timestamptz  -- a falha acabou
);
create unique index if not exists xml_entrega_emails_aberto_idx on public.xml_entrega_emails
  (codigo, coalesce(org_id, '00000000-0000-0000-0000-000000000000'::uuid)) where encerrado_em is null;
alter table public.xml_entrega_emails enable row level security;
revoke all on public.xml_entrega_emails from public, anon, authenticated;

-- As falhas que pedem aviso agora: as das tarefas e a da cópia automática, que o robô informa no sinal de vida. Os prazos são os do sino (web/lib/entrega-parada.ts). Pasta sem nome e código da NFS-e têm aviso próprio.
create or replace function public.xml_entrega_falhas_abertas() returns table (codigo text, org_id uuid, desde timestamptz, empresas integer)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select f.codigo, f.dono, min(f.desde), count(distinct (f.org_id, f.ie)) filter (where f.org_id is not null)::integer
    from (select coalesce(t.entrega_falha, 'sem_noticia') as codigo, t.org_id, t.ie,
                 case when t.entrega_falha in ('conflito', 'arquivo_perdido') then t.org_id end as dono,
                 case when t.entrega_falha is null then t.entrega_vista_em else t.entrega_falha_desde end as desde
            from public.xml_tarefas t join public.organizacoes o on o.id = t.org_id and o.ativo
           where t.status = 'entregando' and coalesce(t.entrega_falha, '') not in ('sem_pasta', 'codigo_nfse')
          union all
          select r.info->'copia_drive'->>'codigo', null, null, null, (r.info->'copia_drive'->>'desde')::timestamptz
            from public.xml_robos r where r.info->'copia_drive'->>'codigo' <> '') f
   where f.desde <= clock_timestamp() - case f.codigo when 'sem_noticia' then interval '24 hours' when 'drive_fora' then interval '30 minutes'
                                                      when 'inesperada' then interval '30 minutes' when 'copia_parada' then interval '30 minutes'
         when 'danfe_pendente' then interval '30 minutes' else interval '0' end
   group by f.codigo, f.dono
$$;

-- Encerra as que acabaram e entrega a quem chamou as que faltam avisar. Duas chamadas ao mesmo tempo nunca levam a mesma.
create or replace function public.xml_entrega_emails_reservar() returns table (id uuid, codigo text, desde timestamptz, empresas integer)
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
#variable_conflict use_column
begin
  perform pg_advisory_xact_lock(hashtext('lotivisse_entrega_emails'));
  update public.xml_entrega_emails e set encerrado_em = clock_timestamp()
   where e.encerrado_em is null
     and not exists (select 1 from public.xml_entrega_falhas_abertas() f where f.codigo = e.codigo and f.org_id is not distinct from e.org_id);
  insert into public.xml_entrega_emails (codigo, org_id, desde)
  select f.codigo, f.org_id, f.desde from public.xml_entrega_falhas_abertas() f
   where not exists (select 1 from public.xml_entrega_emails e where e.encerrado_em is null and e.codigo = f.codigo and e.org_id is not distinct from f.org_id);
  return query
    with minhas as (
      update public.xml_entrega_emails e set reservado_em = clock_timestamp()
       where e.encerrado_em is null and e.enviado_em is null and coalesce(e.reservado_em, '-infinity') < clock_timestamp() - interval '15 minutes'
      returning e.id, e.codigo, e.org_id, e.desde)
    select m.id, m.codigo, m.desde, f.empresas from minhas m
      join public.xml_entrega_falhas_abertas() f on f.codigo = m.codigo and f.org_id is not distinct from m.org_id;
end $$;

-- Só o envio aceito encerra a reserva. Recusado, a próxima chamada tenta de novo.
create or replace function public.xml_entrega_emails_concluir(p_id uuid, p_enviado boolean) returns void
language sql security definer set search_path = pg_catalog, pg_temp as $$
  update public.xml_entrega_emails e set enviado_em = case when p_enviado then clock_timestamp() end, reservado_em = case when p_enviado then e.reservado_em end
   where e.id = p_id and e.enviado_em is null
$$;

revoke all on function public.xml_entrega_falhas_abertas(), public.xml_entrega_emails_reservar(), public.xml_entrega_emails_concluir(uuid, boolean)
  from public, anon, authenticated, service_role;
grant execute on function public.xml_entrega_emails_reservar(), public.xml_entrega_emails_concluir(uuid, boolean) to service_role;

notify pgrst, 'reload schema';
commit;

-- Spec 04, item 10: o PDF do CT-e que se perdeu entre a decisão e o envio é gerado de novo. Os bytes não são os mesmos, e a linha passa a
-- esperar os novos. Sem p_novo, não há XML para gerar: a linha sai. Rodar antes de atualizar o robô.
begin;
set local lock_timeout = '5s';

create or replace function public.xml_publicacao_pdf_refeito(p_org uuid, p_reserva uuid, p_id uuid, p_md5_antigo text, p_novo jsonb) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  if p_novo is null or jsonb_typeof(p_novo) = 'null' then
    update public.xml_publicacoes a set estado = 'retirada', retirada_em = clock_timestamp(), motivo = 'sem_original', itens = '[]'
      from public.xml_pastas_entrega p
     where a.id = p_id and p.id = a.pasta_id and p.org_id = p_org and a.estado = 'criar' and a.md5 = p_md5_antigo and a.itens->0->>'id' like 'doc:dacte:%';
  else
    update public.xml_publicacoes a set md5 = p_novo->>'md5', tamanho = (p_novo->>'tamanho')::bigint, origem = p_novo->>'origem',
           itens = jsonb_set(a.itens, '{0,conteudo}', p_novo->'origem')
      from public.xml_pastas_entrega p
     where a.id = p_id and p.id = a.pasta_id and p.org_id = p_org and a.estado = 'criar' and a.md5 = p_md5_antigo and a.itens->0->>'id' like 'doc:dacte:%';
  end if;
  return found;
end $$;
revoke all on function public.xml_publicacao_pdf_refeito(uuid, uuid, uuid, text, jsonb) from public, anon, authenticated, service_role;
grant execute on function public.xml_publicacao_pdf_refeito(uuid, uuid, uuid, text, jsonb) to service_role;

notify pgrst, 'reload schema';
commit;

-- Spec 04, item 2: trava de liberação. Na entrega antiga, a NFS-e, os documentos e os monitores vão ao Drive pela cópia automática, que não
-- confirma nada por pedido. Os monitores ainda não têm entrega confirmada em rota nenhuma: aparecem sempre, até ela existir. A V1 só pode ser liberada com esta consulta vazia: select * from xml_rotas_faltando();
begin;
set local lock_timeout = '5s';

create or replace function public.xml_rotas_faltando() returns table (org_id uuid, nome text, rota text, situacao text)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select o.id, o.nome, r.rota, coalesce(nullif(o.drive_rotas->>r.rota, ''), 'antiga')
    from public.organizacoes o cross join (values ('sefaz_pb'), ('nfse_nacional'), ('monitores')) r(rota)
         cross join lateral (select exists (select 1 from public.xml_nfe_monitor m where m.org_id = o.id and m.ativo)
           or exists (select 1 from public.xml_nfe_emit_monitor m where m.org_id = o.id and m.ativo)
           or exists (select 1 from public.xml_nfce_monitor m where m.org_id = o.id and m.ativo) as ligado) monitor
   where o.ativo and coalesce(o.drive_rotas->>r.rota, '') <> 'nova'
     and case r.rota  -- as outras dependem da do ATF
       when 'monitores' then monitor.ligado
       when 'nfse_nacional' then exists (select 1 from public.xml_nfse_empresas e where e.org_id = o.id)
       else monitor.ligado or exists (select 1 from public.xml_nfse_empresas e where e.org_id = o.id)
         or exists (select 1 from public.xml_empresas e where e.org_id = o.id) end
   order by o.nome, r.rota desc;
$$;
revoke all on function public.xml_rotas_faltando() from public, anon, authenticated, service_role;
grant execute on function public.xml_rotas_faltando() to service_role;

notify pgrst, 'reload schema';
commit;

-- Spec 04, item 8 (E10): o que o banco sabe de cada mês da pasta do ATF, para a lista de limpeza de 60 dias (robo/limpeza.py). Só leitura:
-- nada aqui apaga nem autoriza apagar.
begin;
set local lock_timeout = '5s';

create or replace function public.xml_limpeza_situacao(p_org uuid) returns jsonb
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select jsonb_build_object('ativo', o.ativo, 'rota', coalesce(o.drive_rotas->>'sefaz_pb', ''),
    'meses', coalesce((select jsonb_object_agg(p.ie || '|' || to_char(m.competencia, 'YYYY-MM'), jsonb_build_object(
        'publicado', m.versao > 0,
        'pela_metade', exists (select 1 from public.xml_publicacoes a where a.pasta_id = p.id and a.competencia = m.competencia and a.estado in ('criar', 'retirar')),
        -- mesmo resolvida: a versão que não vale só existe no servidor
        'conferencia', exists (select 1 from public.xml_pasta_conferencias c where c.pasta_id = p.id and c.competencia = m.competencia),
        'arquivos', coalesce((select jsonb_agg(jsonb_build_object('caminho', a.caminho, 'origem', a.origem, 'solto', a.solto, 'md5', a.md5,
            'drive_id', a.drive_id, 'publicada_em', a.publicada_em, 'aviso', a.texto is not null) order by a.ordem)
          from public.xml_publicacoes a where a.pasta_id = p.id and a.competencia = m.competencia and a.estado = 'publicada'), '[]'::jsonb)))
      from public.xml_pastas_entrega p join public.xml_pasta_meses m on m.pasta_id = p.id where p.org_id = o.id and extract(day from m.competencia) = 1), '{}'::jsonb),
    'abertos', coalesce((select jsonb_agg(distinct t.ie || '|' || to_char(a.data_inicio, 'YYYY-MM')) from public.xml_tarefas t join public.xml_agendamentos a on a.id = t.agendamento_id
      where t.org_id = o.id and a.origem <> 'nfse' and t.status in ('pendente', 'processando', 'entregando')), '[]'::jsonb),
    'entregas', coalesce((select jsonb_object_agg(e.caminho || '|' || e.md5, jsonb_build_array(e.estado, e.confirmada_em, e.motivo))
      from public.xml_entregas e where e.org_id = o.id), '{}'::jsonb))
    from public.organizacoes o where o.id = p_org;
$$;
revoke all on function public.xml_limpeza_situacao(uuid) from public, anon, authenticated, service_role;
grant execute on function public.xml_limpeza_situacao(uuid) to service_role;

notify pgrst, 'reload schema';
commit;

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

-- Spec 03, passo 7c-b (PO-78-42 a 45): o banco dos monitores na pasta da Domínio. Nada muda para nenhum escritório: as rotas dos monitores
-- só poderão ser ligadas quando o robô e o portal estiverem prontos (xml_monitor_na_pasta).
begin;
set local lock_timeout = '5s';

-- ------------------------------------------------------------------------------------------------ rotas
alter table public.organizacoes drop constraint if exists organizacoes_drive_rotas_check;
alter table public.organizacoes add constraint organizacoes_drive_rotas_check check (drive_rotas is null or coalesce(
  jsonb_typeof(drive_rotas) = 'object' and drive_rotas <> '{}'::jsonb
  and drive_rotas - array['sefaz_pb', 'nfse_nacional', 'nfe_recebidas', 'nfe_emitidas', 'nfce_monitor'] = '{}'::jsonb
  and coalesce(drive_rotas->'sefaz_pb', '"nova"') in ('"preparando"', '"nova"', '"pausada"')
  and coalesce(drive_rotas->'nfse_nacional', '"nova"') in ('"preparando"', '"nova"', '"pausada"')
  and coalesce(drive_rotas->'nfe_recebidas', '"nova"') in ('"preparando"', '"nova"', '"pausada"')
  and coalesce(drive_rotas->'nfe_emitidas', '"nova"') in ('"preparando"', '"nova"', '"pausada"')
  and coalesce(drive_rotas->'nfce_monitor', '"nova"') in ('"preparando"', '"nova"', '"pausada"'), false));
-- Quando cada origem foi ligada pela primeira vez: é o que separa a nota nova da antiga (PO-78-44)
alter table public.organizacoes add column if not exists drive_rotas_desde jsonb not null default '{}'::jsonb;

create or replace function public.xml_monitor_na_pasta() returns boolean language sql immutable set search_path = pg_catalog, pg_temp as $$ select false $$;
revoke all on function public.xml_monitor_na_pasta() from public, anon, authenticated, service_role;

create or replace function public.xml_drive_rota_mudar() returns trigger
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_origem text; v_de text; v_para text;
begin
  new.drive_rotas_desde := case when tg_op = 'UPDATE' then old.drive_rotas_desde else '{}'::jsonb end;
  foreach v_origem in array array['sefaz_pb', 'nfse_nacional', 'nfe_recebidas', 'nfe_emitidas', 'nfce_monitor'] loop
    v_de := case when tg_op = 'UPDATE' then coalesce(old.drive_rotas->>v_origem, '') else '' end;
    v_para := coalesce(new.drive_rotas->>v_origem, '');
    continue when v_de = v_para;
    -- depois de "nova" não há volta para a cópia periódica: ela recolocaria na pasta o que saiu dela
    if (v_de, v_para) not in (('', 'preparando'), ('preparando', ''), ('preparando', 'nova'), ('nova', 'pausada'), ('pausada', 'nova')) then
      raise exception 'Rota do Drive: de "%" para "%" não é permitido.', v_de, v_para;
    end if;
    if v_origem in ('nfe_recebidas', 'nfe_emitidas', 'nfce_monitor') and not public.xml_monitor_na_pasta() then
      raise exception 'Rota do Drive: a de "%" ainda não pode ser ligada.', v_origem;
    end if;
    -- todas dividem a pasta da empresa e o mesmo publicador. Pausar a do ATF para também as outras
    if v_origem <> 'sefaz_pb' and v_para = 'nova' and new.drive_rotas->>'sefaz_pb' is distinct from 'nova' then
      raise exception 'Rota do Drive: a de "%" só pode ser ligada com a do ATF em "nova".', v_origem;
    end if;
    if v_para = 'nova' and not new.drive_rotas_desde ? v_origem then
      new.drive_rotas_desde := new.drive_rotas_desde || jsonb_build_object(v_origem, clock_timestamp());
    end if;
  end loop;
  return new;
end $$;
revoke all on function public.xml_drive_rota_mudar() from public, anon, authenticated, service_role;
drop trigger if exists xml_drive_rota_mudar on public.organizacoes;
create trigger xml_drive_rota_mudar before insert or update of drive_rotas, drive_rotas_desde on public.organizacoes  -- a data também não se escreve por fora
  for each row execute function public.xml_drive_rota_mudar();

-- ------------------------------------------------------------------------------------------------ mês e acervo do ATF
alter table public.xml_pasta_meses drop constraint if exists xml_pasta_meses_competencia_check;
alter table public.xml_pasta_meses add constraint xml_pasta_meses_competencia_check check (extract(day from competencia) in (1, 2, 3, 4)  -- 4: Consulta Monitor Fiscal
  or (extract(month from competencia) = 12 and extract(day from competencia) = 31));  -- 31/12: o Dossiê MEI do ano
do $$
begin
  -- só ao criar a coluna: rodar de novo marcaria como levado o acervo do ATF de um mês que o monitor abriu
  if not exists (select 1 from pg_attribute where attrelid = 'public.xml_pasta_meses'::regclass and attname = 'acervo_atf' and not attisdropped) then
    alter table public.xml_pasta_meses add column acervo_atf boolean not null default false;  -- o que o servidor já tinha do ATF foi levado à pasta
    update public.xml_pasta_meses set acervo_atf = true where versao > 0 and extract(day from competencia) in (1, 31);
  end if;
end $$;

-- ------------------------------------------------------------------------------------------------ o que o monitor sabe da nota
-- A mesma nota recebida pode ser vista por duas empresas do escritório (transportadora, autorizada a baixar), e a tabela guarda só a primeira.
create table if not exists public.xml_nfe_notas_empresas (
  org_id   uuid not null references public.organizacoes(id) on delete cascade,
  chave    text not null check (chave ~ '^[0-9]{44}$'),
  cnpj     text not null,
  vista_em timestamptz not null default now(),
  primary key (org_id, cnpj, chave)
);
alter table public.xml_nfe_notas_empresas enable row level security;
revoke all on public.xml_nfe_notas_empresas from public, anon, authenticated, service_role;
insert into public.xml_nfe_notas_empresas (org_id, chave, cnpj, vista_em) select n.org_id, n.chave, n.cnpj, n.encontrada_em from public.xml_nfe_notas n on conflict do nothing;

-- Quando a nota ficou pronta para a pasta. O resumo de um mês antigo que ganha o XML hoje é nota nova (PO-78-44)
alter table public.xml_nfe_notas add column if not exists pronta_em timestamptz;
alter table public.xml_nfe_emit_notas add column if not exists pronta_em timestamptz;
alter table public.xml_nfce_notas add column if not exists pronta_em timestamptz;
create or replace function public.xml_nota_pronta() returns trigger
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_agora boolean; v_antes boolean := false;
begin
  if tg_table_name = 'xml_nfe_notas' then
    if tg_op = 'INSERT' then  -- roda também quando a nota já existe e o comando vira atualização: é aí que a segunda empresa aparece
      insert into public.xml_nfe_notas_empresas (org_id, chave, cnpj, vista_em) values (new.org_id, new.chave, new.cnpj, new.encontrada_em) on conflict do nothing;
    else v_antes := old.completa; end if;
    v_agora := new.completa;
  elsif tg_table_name = 'xml_nfe_emit_notas' then
    if tg_op = 'UPDATE' then v_antes := old.xml is not null; end if;
    v_agora := new.xml is not null;
  else
    if tg_op = 'UPDATE' then v_antes := old.xml_importacao is not null and old.conferencia = ''; end if;
    v_agora := new.xml_importacao is not null and new.conferencia = '';
  end if;
  if v_agora and new.pronta_em is null then  -- a que já estava pronta antes desta coluna não vira nota nova
    new.pronta_em := case when tg_op = 'INSERT' or v_antes then new.encontrada_em else clock_timestamp() end;
  end if;
  return new;
end $$;
revoke all on function public.xml_nota_pronta() from public, anon, authenticated, service_role;
do $$
declare t text;
begin
  foreach t in array array['xml_nfe_notas', 'xml_nfe_emit_notas', 'xml_nfce_notas'] loop
    execute format('drop trigger if exists xml_nota_pronta on public.%I', t);
    execute format('create trigger xml_nota_pronta before insert or update on public.%I for each row execute function public.xml_nota_pronta()', t);
  end loop;
end $$;

-- A NFC-e já lida que não tem XML para importar: a conta não fechou na leitura, ou faltou o XML de referência da empresa
create or replace function public.xml_nfce_parada(n public.xml_nfce_notas) returns text language sql immutable set search_path = pg_catalog, pg_temp as $$
  select case when n.situacao <> 'autorizada' then '' when n.conferencia <> '' then 'conta_nao_fechou' when n.pdf_sefaz and n.xml_importacao is null then 'sem_xml' else '' end;
$$;
revoke all on function public.xml_nfce_parada(public.xml_nfce_notas) from public, anon, authenticated, service_role;

-- As três origens com as mesmas colunas. `presa`: não vai à pasta (só o resumo, conta que não fechou, situação ainda sem resposta). `motivo`: o que a LotiVisse
-- precisa resolver para ela ir; vazio, só falta o monitor chegar nela. `salva`: o robô já gravou o arquivo no servidor
create or replace function public.xml_monitor_notas(p_org uuid, p_origem text, p_cnpj text, p_mes date default null)
returns table (chave text, situacao text, presa boolean, motivo text, salva boolean)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select n.chave, n.situacao, not n.completa or n.situacao not in ('autorizada', 'cancelada'), '', true
    from public.xml_nfe_notas_empresas v join public.xml_nfe_notas n on n.org_id = v.org_id and n.chave = v.chave
   where p_origem = 'nfe_recebidas' and v.org_id = p_org and v.cnpj = p_cnpj
     and (p_mes is null or substr(n.chave, 3, 4) = to_char(p_mes, 'YYMM'))
  union all
  select n.chave, n.situacao, not n.xml_pronto or n.situacao not in ('autorizada', 'cancelada'), '', n.arquivos
    from public.xml_nfe_emit_notas n where p_origem = 'nfe_emitidas' and n.org_id = p_org and n.cnpj = p_cnpj
     and (p_mes is null or substr(n.chave, 3, 4) = to_char(p_mes, 'YYMM'))
  union all
  select n.chave, n.situacao, not n.xml_pronto or n.situacao not in ('autorizada', 'cancelada'), public.xml_nfce_parada(n), true
    from public.xml_nfce_notas n where p_origem = 'nfce_monitor' and n.org_id = p_org and n.cnpj = p_cnpj
     and (p_mes is null or substr(n.chave, 3, 4) = to_char(p_mes, 'YYMM'));
$$;

create index if not exists xml_nfe_notas_canceladas_idx on public.xml_nfe_notas (org_id, substr(chave, 3, 4)) where situacao = 'cancelada';
create index if not exists xml_nfe_emit_notas_canceladas_idx on public.xml_nfe_emit_notas (org_id, substr(chave, 3, 4)) where situacao = 'cancelada';
create index if not exists xml_nfce_notas_canceladas_idx on public.xml_nfce_notas (org_id, substr(chave, 3, 4)) where situacao = 'cancelada';
-- As canceladas do mês no escritório (PO-78-43). Só das origens já ligadas: quem não ligou o monitor não vê diferença no ATF. Pausar não faz
-- a nota voltar a valer.
create or replace function public.xml_notas_canceladas(p_org uuid, p_mes date) returns table (chave text, origem text, numero text, serie text, valor numeric)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with r as (select o.drive_rotas as rotas from public.organizacoes o where o.id = p_org)
  select distinct on (c.chave) c.* from (
    select n.chave, 'nfe_emitidas' as origem, n.numero::text, n.serie, n.valor from public.xml_nfe_emit_notas n
     where n.org_id = p_org and substr(n.chave, 3, 4) = to_char(p_mes, 'YYMM') and n.situacao = 'cancelada'
    union all
    select n.chave, 'nfce_monitor', n.numero::text, n.serie, n.valor from public.xml_nfce_notas n
     where n.org_id = p_org and substr(n.chave, 3, 4) = to_char(p_mes, 'YYMM') and n.situacao = 'cancelada'
    union all
    select n.chave, 'nfe_recebidas', n.numero, n.serie, n.valor from public.xml_nfe_notas n
     where n.org_id = p_org and substr(n.chave, 3, 4) = to_char(p_mes, 'YYMM') and n.situacao = 'cancelada') c
    join r on r.rotas->>c.origem in ('nova', 'pausada')
   order by c.chave, c.valor is null, c.origem;  -- vai para o aviso: vale a linha que sabe o valor
$$;

-- O que já foi tratado de cada nota do monitor, gravado junto com a decisão (7c-7). Perder o índice do robô não reabre meses antigos.
create table if not exists public.xml_monitor_entregas (
  org_id      uuid not null references public.organizacoes(id) on delete cascade,
  origem      text not null check (origem in ('nfe_recebidas', 'nfe_emitidas', 'nfce_monitor')),
  cnpj        text not null check (cnpj ~ '^[0-9]{14}$'),
  item        text not null check (item ~ '^(nota:[0-9]{44}|evento:[0-9]{44}:[0-9]+:[0-9]+)$'),
  competencia date not null check (extract(day from competencia) = 1),
  md5         text not null check (md5 ~ '^[0-9a-f]{32}$'),   -- do arquivo salvo pelo monitor: mudou, volta a ser conferido
  destino     text not null check (destino in ('pasta', 'conferencia')),  -- na pasta, por este ou por outro arquivo; ou à espera da LotiVisse
  gravado_em  timestamptz not null default now(),
  primary key (org_id, origem, cnpj, item)
);
create index if not exists xml_monitor_entregas_mes_idx on public.xml_monitor_entregas (org_id, origem, cnpj, competencia);
alter table public.xml_monitor_entregas enable row level security;
revoke all on public.xml_monitor_entregas from public, anon, authenticated, service_role;

-- O que não foi, e por quê: nada fica parado em silêncio. O robô regrava a cada conferência do mês
create table if not exists public.xml_monitor_pendencias (
  org_id      uuid not null references public.organizacoes(id) on delete cascade,
  origem      text not null check (origem in ('nfe_recebidas', 'nfe_emitidas', 'nfce_monitor', 'retirada')),  -- retirada: nota que devia sair da pasta
  cnpj        text not null check (cnpj ~ '^[0-9]{14}$' or origem = 'retirada' and cnpj = ''),
  competencia date not null check (extract(day from competencia) = 1),
  motivo      text not null check (motivo in ('sem_pasta', 'monitor_inscricao', 'sem_arquivo', 'nao_abre', 'fora_da_tabela', 'zip_perdido', 'recusada', 'falhou', 'conta_nao_fechou', 'sem_xml')),
  quantidade  integer not null check (quantidade > 0),
  exemplos    text[] not null default '{}',   -- algumas das chaves. Na retirada, as pastas
  desde       timestamptz not null default now(),
  primary key (org_id, origem, cnpj, competencia, motivo)
);
alter table public.xml_monitor_pendencias enable row level security;
revoke all on public.xml_monitor_pendencias from public, anon, authenticated, service_role;

-- ------------------------------------------------------------------------------------------------ de qual pasta é a nota
alter table public.xml_pastas_entrega add column if not exists monitor_cnpj text check (monitor_cnpj ~ '^[0-9]{14}$');  -- indicação da LotiVisse
create unique index if not exists xml_pastas_entrega_monitor_idx on public.xml_pastas_entrega (org_id, monitor_cnpj);

-- CNPJ com mais de uma inscrição e nota que não diz qual: a LotiVisse indica uma vez, para o CNPJ inteiro. O que já foi entregue fica onde está
create or replace function public.xml_monitor_indicar_pasta(p_org uuid, p_cnpj text, p_ie text) returns text
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_pasta uuid;
begin
  if not public.sou_admin() then raise exception 'Só a LotiVisse indica a inscrição do monitor.' using errcode = '42501'; end if;
  perform pg_advisory_xact_lock(hashtextextended('entrega:' || p_org::text, 0));
  if not exists (select 1 from public.xml_empresas e where e.org_id = p_org and e.cnpj = p_cnpj and e.ie = p_ie) then return 'sem_empresa'; end if;
  select p.id into v_pasta from public.xml_pastas_entrega p where p.org_id = p_org and p.ie = p_ie;
  if v_pasta is null then return 'sem_pasta'; end if;
  update public.xml_pastas_entrega p set monitor_cnpj = null where p.org_id = p_org and p.monitor_cnpj = p_cnpj and p.id <> v_pasta;
  update public.xml_pastas_entrega p set monitor_cnpj = p_cnpj where p.id = v_pasta;
  return 'ok';
end $$;

-- ------------------------------------------------------------------------------------------------ o que o robô lê
-- Os meses de cada monitor ligado (PO-78-44): do mês anterior à ligação em diante; antes disso, só o que recebeu nota nova depois dela. O mais
-- antigo também abre quando é pedido no ATF, e só para a inscrição pedida (`ies`). `carimbo`: enquanto não muda, não há o que reler.
create or replace function public.xml_monitor_meses(p_org uuid) returns jsonb
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with r as (
    select x.origem, x.tipo, (o.drive_rotas_desde->>x.origem)::timestamptz as desde from public.organizacoes o
      cross join (values ('nfe_recebidas', 'nfe_entrada'), ('nfe_emitidas', 'nfe_saida'), ('nfce_monitor', 'nfce')) x(origem, tipo)
     where o.id = p_org and o.ativo and o.drive_rotas->>'sefaz_pb' = 'nova' and o.drive_rotas->>x.origem = 'nova'),
  notas as (  -- só o resumo não conta, mas o mês aparece: a carta de correção pode ser de nota que o ATF trouxe
    select 'nfe_recebidas' as origem, v.cnpj, substr(n.chave, 3, 4) as mes, 0::bigint as paradas, max(greatest(n.pronta_em, n.encontrada_em, v.vista_em)) filter (where n.completa) as ultima,
           count(*) as n, count(*) filter (where n.situacao = 'autorizada') as valem, count(*) filter (where n.situacao = 'cancelada') as canceladas
      from public.xml_nfe_notas_empresas v join public.xml_nfe_notas n on n.org_id = v.org_id and n.chave = v.chave where v.org_id = p_org group by 2, 3
    union all
    select 'nfe_emitidas', n.cnpj, substr(n.chave, 3, 4), 0, max(greatest(n.pronta_em, n.encontrada_em)) filter (where n.xml_pronto),
           count(*), count(*) filter (where n.situacao = 'autorizada'), count(*) filter (where n.situacao = 'cancelada')
      from public.xml_nfe_emit_notas n where n.org_id = p_org group by 2, 3
    union all
    select 'nfce_monitor', n.cnpj, substr(n.chave, 3, 4), count(*) filter (where public.xml_nfce_parada(n) <> ''), max(greatest(n.pronta_em, n.encontrada_em)) filter (where n.xml_pronto),
           count(*), count(*) filter (where n.situacao = 'autorizada'), count(*) filter (where n.situacao = 'cancelada')
      from public.xml_nfce_notas n where n.org_id = p_org group by 2, 3),
  tratadas as (select e.origem, e.cnpj, e.competencia, count(*) as n, max(e.gravado_em) as ultima from public.xml_monitor_entregas e where e.org_id = p_org group by 1, 2, 3),
  pedidos as (  -- só o que terminou depois da ligação
    select r.origem, e.cnpj, date_trunc('month', g.data_inicio)::date as mes, array_agg(distinct t.ie order by t.ie) as ies
      from r join public.xml_tarefas t on t.org_id = p_org and t.status in ('concluido', 'sem_notas') and r.tipo = any(t.tipos) and t.concluido_em >= r.desde
      join public.xml_agendamentos g on g.id = t.agendamento_id join public.xml_empresas e on e.org_id = p_org and e.ie = t.ie group by 1, 2, 3),
  pastas as (  -- a pasta aberta pelo CNPJ tem o CNPJ no lugar da inscrição
    select x.cnpj, string_agg(concat_ws('=', p.ie, p.monitor_cnpj), ',' order by p.ie) as pastas
      from (select e.cnpj, e.ie from public.xml_empresas e where e.org_id = p_org union select p.ie, p.ie from public.xml_pastas_entrega p where p.org_id = p_org) x
      join public.xml_pastas_entrega p on p.org_id = p_org and p.ie = x.ie group by 1)
  select coalesce(jsonb_agg(jsonb_build_object('origem', n.origem, 'cnpj', n.cnpj, 'competencia', m.mes, 'ies', a.ies,
           'carimbo', concat_ws('|', n.n, n.valem, n.canceladas, n.paradas, n.ultima, t.n, t.ultima, f.pastas, a.ies::text)) order by m.mes desc, n.origem, n.cnpj), '[]'::jsonb)
    from notas n join r on r.origem = n.origem
    cross join lateral (select to_date('20' || n.mes, 'YYYYMM') as mes) m
    left join pedidos d on d.origem = n.origem and d.cnpj = n.cnpj and d.mes = m.mes
    left join tratadas t on t.origem = n.origem and t.cnpj = n.cnpj and t.competencia = m.mes
    left join pastas f on f.cnpj = n.cnpj
    cross join lateral (select m.mes >= date_trunc('month', r.desde at time zone 'America/Fortaleza')::date - interval '1 month' or coalesce(n.ultima >= r.desde, false) as todo) x
    cross join lateral (select case when not x.todo then d.ies end as ies) a
   where x.todo or d.ies is not null;
$$;

-- Um mês de um monitor: a situação de cada nota, o que já foi tratado e as pastas da empresa. Nulo: a reserva do escritório não vale mais, ou a rota fechou
create or replace function public.xml_monitor_ler(p_org uuid, p_reserva uuid, p_origem text, p_cnpj text, p_mes date) returns jsonb
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_pastas text[];
begin
  if not public.xml_publicador_travar(p_org, p_reserva) or not exists (select 1 from public.organizacoes o where o.id = p_org and o.drive_rotas->>p_origem = 'nova') then return null; end if;
  select coalesce(array_agg(p.ie order by p.ie), '{}') into v_pastas from public.xml_pastas_entrega p
   where p.org_id = p_org and (p.ie = p_cnpj or p.ie in (select e.ie from public.xml_empresas e where e.org_id = p_org and e.cnpj = p_cnpj));
  return jsonb_build_object(
    'notas', coalesce((select jsonb_object_agg(n.chave, jsonb_build_object('presa', n.presa, 'motivo', case when o.chave is null then n.motivo else '' end, 'salva', n.salva,
        'situacao', case when c.chave is null then n.situacao else 'cancelada' end))  -- só o monitor de quem emitiu pode saber do cancelamento
      from public.xml_monitor_notas(p_org, p_origem, p_cnpj, p_mes) n left join public.xml_notas_canceladas(p_org, p_mes) c on c.chave = n.chave
      left join (  -- a NFC-e cujo XML original o ATF já entregou não depende mais do montado
        select distinct split_part(i->>'id', ':', 2) as chave from public.xml_pastas_entrega p join public.xml_publicacoes a on a.pasta_id = p.id
         cross join jsonb_array_elements(a.itens) i where p_origem = 'nfce_monitor' and p.org_id = p_org and p.ie = any(v_pastas) and a.competencia = p_mes
           and a.estado = 'publicada' and i->>'id' like 'nota:%' and (i->>'qualidade')::integer > 0) o on o.chave = n.chave), '{}'::jsonb),
    'itens', coalesce((select jsonb_object_agg(e.item, e.md5) from public.xml_monitor_entregas e
      where e.org_id = p_org and e.origem = p_origem and e.cnpj = p_cnpj and e.competencia = p_mes), '{}'::jsonb),
    'pastas', to_jsonb(v_pastas));
end $$;

-- `p_pendencias`: {motivo: {"quantidade", "exemplos"}}. No fim da conferência do mês (`p_fim`), o que não vier foi resolvido
create or replace function public.xml_monitor_pendencias_gravar(p_org uuid, p_reserva uuid, p_origem text, p_cnpj text, p_mes date, p_pendencias jsonb, p_fim boolean default true) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if jsonb_typeof(p_pendencias) is distinct from 'object' then raise exception 'Pendências do monitor inválidas.' using errcode = '22023'; end if;
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  delete from public.xml_monitor_pendencias x where p_fim and x.org_id = p_org and x.origem = p_origem and x.cnpj = p_cnpj and x.competencia = p_mes and not p_pendencias ? x.motivo;
  insert into public.xml_monitor_pendencias as x (org_id, origem, cnpj, competencia, motivo, quantidade, exemplos)
  select p_org, p_origem, p_cnpj, p_mes, k.key, (k.value->>'quantidade')::integer, array(select jsonb_array_elements_text(k.value->'exemplos') limit 20) from jsonb_each(p_pendencias) k
  on conflict (org_id, origem, cnpj, competencia, motivo) do update set quantidade = excluded.quantidade, exemplos = excluded.exemplos
   where (x.quantidade, x.exemplos) is distinct from (excluded.quantidade, excluded.exemplos);
  return true;
end $$;

-- As notas de monitor de uma pasta (ou de todas as do escritório) que o ATF entregou na pasta de outra inscrição do mesmo CNPJ, e o nome dela. Só no
-- mesmo sentido: na transferência entre as duas inscrições, a saída de uma é a entrada da outra
create or replace function public.xml_notas_em_outra(p_org uuid, p_competencia date, p_pasta uuid default null) returns table (pasta_id uuid, chave text, nome text)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with d as materialized (  -- a pasta aberta pelo CNPJ tem o CNPJ no lugar da inscrição
    select p.id, p.ie, p.nome, coalesce(nullif(e.cnpj, ''), p.ie) as cnpj from public.xml_pastas_entrega p left join public.xml_empresas e on e.org_id = p.org_id and e.ie = p.ie where p.org_id = p_org),
  pares as materialized (select d.id, q.id as outra, q.ie, q.nome from d join d q on q.cnpj = d.cnpj and q.id <> d.id where p_pasta is null or d.id = p_pasta),
  i as materialized (
    select a.pasta_id, a.servico like 'mon\_%' as monitor, a.servico in ('nfe_entrada', 'mon_recebidas') as entrada, split_part(z->>'id', ':', 2) as chave
      from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) z
     where a.pasta_id in (select id from pares union select outra from pares) and a.competencia = p_competencia
       and (a.estado = 'publicada' or a.estado = 'retirar' and a.servico like 'mon\_%') and z->>'id' like 'nota:%')
  select distinct on (x.id, m.chave) x.id, m.chave, x.nome
    from pares x join i m on m.pasta_id = x.id and m.monitor join i f on f.pasta_id = x.outra and f.chave = m.chave and f.entrada = m.entrada and not f.monitor
   order by x.id, m.chave, x.ie;
$$;

-- Os meses em que pode haver nota a retirar. Enquanto o carimbo não muda, não há o que procurar
create or replace function public.xml_monitor_retirar_meses(p_org uuid) returns jsonb
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select coalesce(jsonb_agg(jsonb_build_object('competencia', x.competencia, 'carimbo', x.carimbo) order by x.competencia desc), '[]'::jsonb) from (
  select m.competencia, concat_ws('|', sum(m.versao), max(c.n), min(concat_ws(',', o.drive_rotas->>'nfe_recebidas', '', o.drive_rotas->>'nfe_emitidas', '', o.drive_rotas->>'nfce_monitor'))) as carimbo
    from public.organizacoes o join public.xml_pastas_entrega p on p.org_id = o.id join public.xml_pasta_meses m on m.pasta_id = p.id and extract(day from m.competencia) = 1
    left join (
      select x.mes, count(*) as n from (
        select substr(n.chave, 3, 4) as mes from public.xml_nfe_notas n where n.org_id = p_org and n.situacao = 'cancelada'
        union all select substr(n.chave, 3, 4) from public.xml_nfe_emit_notas n where n.org_id = p_org and n.situacao = 'cancelada'
        union all select substr(n.chave, 3, 4) from public.xml_nfce_notas n where n.org_id = p_org and n.situacao = 'cancelada') x group by 1) c on c.mes = to_char(m.competencia, 'YYMM')
   where o.id = p_org and o.ativo and o.drive_rotas->>'sefaz_pb' = 'nova' and 'nova' in (o.drive_rotas->>'nfe_recebidas', o.drive_rotas->>'nfe_emitidas', o.drive_rotas->>'nfce_monitor')
   group by 1 having bool_or(m.versao > 0)) x;
$$;

-- As pastas do mês em que há: cancelada solta ou o evento dela; cancelada em ZIP, ou em duas versões à espera da LotiVisse, ainda sem aviso; cancelada
-- avisada ainda sem o XML em Canceladas; ou nota do monitor que o ATF entregou na outra inscrição. A nota cujo próprio XML já diz cancelada não conta
create or replace function public.xml_monitor_retirar(p_org uuid, p_mes date) returns jsonb
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with c as materialized (select c.chave from public.xml_notas_canceladas(p_org, p_mes) c),
  i as materialized (  -- só as notas e os eventos das canceladas
    select a.pasta_id as id, a.nome ilike '%.xml' as avulso, c.chave, z->>'id' like 'nota:%' as nota, z->>'situacao' in ('101', '151', '155') as ja_diz
      from public.xml_pastas_entrega p join public.xml_publicacoes a on a.pasta_id = p.id and a.competencia = p_mes and a.estado = 'publicada'
      cross join jsonb_array_elements(a.itens) z join c on c.chave = split_part(z->>'id', ':', 2)
     where p.org_id = p_org and exists (select 1 from c) and z->>'id' ~ '^(nota|evento):'),
  dizem as materialized (select i.id, i.chave from i where i.nota group by 1, 2 having bool_or(i.ja_diz)),
  avisos as materialized (
    select p.id, p.ie, coalesce(m.avisos->'monitor'->'canceladas', '[]'::jsonb) as canceladas, coalesce(k.avisos->'monitor'->'sem_xml', '[]'::jsonb) as sem_xml
      from public.xml_pastas_entrega p join public.xml_pasta_meses m on m.pasta_id = p.id and m.competencia = p_mes
      left join public.xml_pasta_meses k on k.pasta_id = p.id and k.competencia = p_mes + 3 where p.org_id = p_org),
  em_canceladas as materialized (
    select a.pasta_id as id, a.itens->0->>'id' as doc from public.xml_pastas_entrega p join public.xml_publicacoes a on a.pasta_id = p.id and a.competencia = p_mes + 3
     where p.org_id = p_org and a.estado in ('criar', 'publicada') and a.subpasta = 'Canceladas')
  select coalesce(jsonb_agg(x.ie order by x.ie), '[]'::jsonb) from (
  select v.ie from i join avisos v on v.id = i.id
   where (i.avulso or i.nota and not v.canceladas ? i.chave) and not exists (select 1 from dizem d where d.id = i.id and d.chave = i.chave)
  union
  select v.ie from avisos v join public.xml_pasta_conferencias k on k.pasta_id = v.id and k.competencia = p_mes and k.vale is null join c on c.chave = split_part(k.item, ':', 2)
   where k.item like 'nota:%' and not v.canceladas ? c.chave
  union
  select v.ie from avisos v cross join jsonb_array_elements_text(v.canceladas) x
   where not v.sem_xml ? x and not exists (select 1 from em_canceladas a where a.id = v.id and a.doc = 'doc:Canceladas/' || x || '.xml')
  union
  select v.ie from public.xml_notas_em_outra(p_org, p_mes) o join avisos v on v.id = o.pasta_id) x;
$$;

-- A pasta de cada nota: {chave: inscrição que está no XML} vira {chave: {"ie", "motivo"}}. `ie`: como o robô abre a pasta (a inscrição, ou o CNPJ
-- quando a empresa não tem nenhuma). `p_emitente`: a inscrição do XML é a de quem emitiu, sempre certa; se o cadastro não a tem, a nota espera a indicação,
-- e não vai para a única que há. Lê a pasta uma vez só, e não uma por nota
create or replace function public.xml_monitor_pastas(p_org uuid, p_cnpj text, p_notas jsonb, p_emitente boolean default false) returns jsonb
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with n as materialized (select e.key as chave, e.value as ie from jsonb_each_text(p_notas) e),
  c as materialized (select coalesce(array_agg(e.ie order by e.ie), '{}') as ies from public.xml_empresas e where e.org_id = p_org and e.cnpj = p_cnpj),
  sem_cnpj as (select e.ie from public.xml_empresas e where e.org_id = p_org and e.cnpj = ''),  -- cadastro incompleto: vale a inscrição do XML
  na_pasta as materialized (  -- no mesmo sentido: a que a outra inscrição recebeu não foi entregue como saída. Vale também a pasta aberta pelo CNPJ
    select distinct on (i->>'id') i->>'id' as item, p.ie from c
      join public.xml_pastas_entrega p on p.org_id = p_org and p.ie = any(c.ies || p_cnpj) and cardinality(c.ies) > 0
      join public.xml_publicacoes a on a.pasta_id = p.id and a.estado in ('criar', 'publicada') and (a.servico in ('nfe_entrada', 'mon_recebidas')) <> p_emitente
       and a.competencia in (select distinct to_date('20' || substr(n.chave, 3, 4), 'YYYYMM') from n)
      cross join jsonb_array_elements(a.itens) i where i->>'id' like 'nota:%' order by i->>'id', a.ordem),
  destino as (
    select n.chave, case when a.ie = p_cnpj then p_cnpj when n.ie = any(c.ies) or n.ie in (select s.ie from sem_cnpj s) then n.ie when cardinality(c.ies) = 0 then p_cnpj when cardinality(c.ies) = 1 and (n.ie = '' or not p_emitente) then c.ies[1]
             else coalesce(a.ie, (select p.ie from public.xml_pastas_entrega p where p.org_id = p_org and p.monitor_cnpj = p_cnpj and p.ie = any(c.ies))) end as ie
      from n cross join c left join na_pasta a on a.item = 'nota:' || n.chave)
  select coalesce(jsonb_object_agg(d.chave, jsonb_build_object('ie', d.ie, 'motivo', case when d.ie is null then 'monitor_inscricao'
           when not exists (select 1 from public.xml_pastas_entrega p where p.org_id = p_org and p.ie = d.ie) then 'sem_pasta' else '' end)), '{}'::jsonb) from destino d;
$$;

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
  update public.xml_pastas_drive d set caminho = 'Consulta Monitor Fiscal/' || v_nome || substr(d.caminho, length('Consulta Monitor Fiscal/' || v_pasta.nome) + 1)
   where d.org_id = p_org and starts_with(d.caminho || '/', 'Consulta Monitor Fiscal/' || v_pasta.nome || '/');
  return 'ok';
exception when check_violation or not_null_violation then return 'invalido';
end $$;

create or replace function public.xml_pasta_ler(p_org uuid, p_reserva uuid, p_ie text, p_competencia date, p_tarefa uuid default null) returns jsonb
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_pasta public.xml_pastas_entrega; v_nfse record;
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return null; end if;
  if p_ie ~ '^[0-9]{14}$' and extract(day from p_competencia) in (2, 3) then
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
    'acervo_atf', coalesce((select m.acervo_atf from public.xml_pasta_meses m where m.pasta_id = v_pasta.id and m.competencia = p_competencia), false),
    'em_outra', case when extract(day from p_competencia) = 1 and exists (select 1 from public.xml_publicacoes a where a.pasta_id = v_pasta.id and a.competencia = p_competencia
        and a.estado = 'publicada' and a.servico like 'mon\_%') then coalesce((select jsonb_object_agg(o.chave, o.nome) from public.xml_notas_em_outra(p_org, p_competencia, v_pasta.id) o), '{}'::jsonb) else '{}'::jsonb end,
    'canceladas', case when extract(day from p_competencia) = 1 then coalesce((select jsonb_object_agg(c.chave, jsonb_build_object('valor', c.valor, 'copia', r.copia))
      from public.xml_notas_canceladas(p_org, p_competencia) c left join (  -- a cópia que saiu da pasta: está na lixeira do Drive, e pode ser a única
        select distinct on (chave) substring(a.nome from '[0-9]{44}') as chave, jsonb_build_object('drive_id', a.drive_id, 'md5', a.md5, 'caminho', a.caminho) as copia from public.xml_publicacoes a
         where a.pasta_id = v_pasta.id and a.competencia = p_competencia and a.estado in ('retirar', 'retirada') and a.nome ~* '^[^0-9]*[0-9]{44}[^0-9]*\.xml$'
         order by chave, a.ordem desc) r on r.chave = c.chave), '{}'::jsonb) else '{}'::jsonb end,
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
      where d.org_id = p_org and (d.caminho in ('.', 'Empresas', 'Consulta NFS-e', 'Consulta Monitor Fiscal') or starts_with(d.caminho || '/', 'Empresas/' || v_pasta.nome || '/')
        or starts_with(d.caminho || '/', 'Consulta NFS-e/' || v_pasta.nome || '/') or starts_with(d.caminho || '/', 'Consulta Monitor Fiscal/' || v_pasta.nome || '/'))), '{}'::jsonb));
end $$;

-- ------------------------------------------------------------------------------------------------ a decisão
-- Interna: o que toda decisão confere e grava, de um pedido, de uma escolha da LotiVisse ou de um monitor. Quem chama já travou o escritório
create or replace function public.xml_pasta_gravar(p_org uuid, p_escolha boolean, p_coleta uuid, p_acervo_atf boolean, p_pasta uuid, p_competencia date,
  p_versao integer, p_arquivos jsonb, p_conferencias jsonb, p_ausentes jsonb, p_sem_original jsonb, p_avisos jsonb)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
  v_consulta constant boolean := extract(day from p_competencia) in (2, 3, 4);  -- nada sai sem dizer por quê
  v_saem jsonb; v_antes text[]; v_depois text[]; v_ficam uuid[]; v_canceladas text[] := '{}';
  c_nota constant text := '^(nota|evento|xml):';  -- não sai da pasta. Aviso resolvido e lote derivado saem
begin
  if jsonb_typeof(p_arquivos) is distinct from 'array' or jsonb_typeof(p_conferencias) is distinct from 'object'
     or jsonb_typeof(p_ausentes) is distinct from 'object' or jsonb_typeof(p_sem_original) is distinct from 'array'
     or jsonb_typeof(p_avisos) is distinct from 'object' then
    raise exception 'Decisão da pasta inválida.' using errcode = '22023';
  end if;
  select coalesce(jsonb_object_agg(x->>'sai', x->>'motivo') filter (where x ? 'sai'), '{}'), coalesce(jsonb_agg(x order by n) filter (where not x ? 'sai'), '[]')
    into v_saem, p_arquivos from jsonb_array_elements(p_arquivos) with ordinality y(x, n);
  perform 1 from public.xml_pastas_entrega p where p.id = p_pasta and p.org_id = p_org;
  if not found then return false; end if;
  if extract(day from p_competencia) = 1 then
    select coalesce(array_agg(c.chave), '{}') into v_canceladas from public.xml_notas_canceladas(p_org, p_competencia) c;
  end if;
  -- N1: a última trava. Quem calcula já tira a cancelada; se chegou aqui, ela foi cancelada no meio do cálculo, e ele refaz
  if extract(day from p_competencia) = 1 and exists (
       select 1 from jsonb_array_elements(p_arquivos) x cross join jsonb_array_elements(x->'itens') i
        where not x ? 'id' and i->>'id' like 'nota:%' and split_part(i->>'id', ':', 2) = any(v_canceladas)
          and coalesce(i->>'situacao', '') not in ('101', '151', '155')) then return false; end if;
  insert into public.xml_pasta_meses (pasta_id, competencia) values (p_pasta, p_competencia) on conflict do nothing;
  update public.xml_pasta_meses m set versao = m.versao + 1, ausentes = p_ausentes, avisos = p_avisos,
         acervo_atf = m.acervo_atf or p_acervo_atf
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
  if v_consulta and exists (select 1 from public.xml_publicacoes a where a.pasta_id = p_pasta and a.competencia = p_competencia
        and a.estado = 'publicada' and a.id <> all(v_ficam) and coalesce(v_saem->>a.id::text, '') <> all(case when extract(day from p_competencia) = 4 then array['cancelada', 'outra_inscricao'] else array['cancelada', 'sem_notas'] end)
        and not exists (select 1 from jsonb_array_elements(p_arquivos) x where x->>'substitui' = a.id::text)) then
    raise exception 'A decisão tiraria da pasta um arquivo sem motivo.' using errcode = '23514';
  end if;
  select coalesce(array_agg(i->>'id'), '{}') into v_antes from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) i
   where a.pasta_id = p_pasta and a.competencia = p_competencia and a.estado = 'publicada' and i->>'id' ~ c_nota and not p_sem_original ? a.id::text;

  update public.xml_publicacoes a set estado = 'retirar', motivo = coalesce(v_saem->>a.id::text, '')
   where a.pasta_id = p_pasta and a.competencia = p_competencia and a.estado = 'publicada' and a.id <> all(v_ficam);
  insert into public.xml_publicacoes (pasta_id, competencia, subpasta, nome, servico, origem, caminho, solto, md5, tamanho, itens, texto, drive_id, substitui, coleta)
  select p_pasta, p_competencia, coalesce(x.subpasta, ''), x.nome, x.servico, x.origem, x.caminho, x.solto, x.md5, x.tamanho, x.itens, x.texto,
         coalesce(s.drive_id, x.drive_id), s.id, p_coleta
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
  -- só falta, e com o motivo dito, a nota que o monitor sabe cancelada (e cujo XML ainda diz autorizada), ou a do monitor que o ATF já entregou
  -- na pasta da outra inscrição do mesmo CNPJ. O evento acompanha a nota
  if exists (
       select 1 from (select unnest(v_antes) as id except select unnest(v_depois)) f where not exists (
         select 1 from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) i
          where a.pasta_id = p_pasta and a.competencia = p_competencia and a.estado = 'retirar' and i->>'id' = f.id
            and (a.motivo = 'cancelada' and split_part(f.id, ':', 2) = any(v_canceladas)
                 and (f.id not like 'nota:%' or coalesce(i->>'situacao', '') not in ('101', '151', '155'))  -- no evento, 155 é só o cancelamento fora do prazo
              or a.motivo = 'outra_inscricao' and a.servico like 'mon\_%' and split_part(f.id, ':', 2) in (select o.chave from public.xml_notas_em_outra(p_org, p_competencia, p_pasta) o)))) then
    raise exception 'A decisão tiraria da pasta uma nota já entregue.' using errcode = '23514';
  end if;

  -- só o recálculo aplica as escolhas, todas de uma vez: o pedido em curso pode nem tratar daquelas notas
  update public.xml_pasta_conferencias c set aplicada = true
   where p_escolha and c.pasta_id = p_pasta and c.competencia = p_competencia and c.vale is not null and not c.aplicada;
  insert into public.xml_pasta_conferencias as c (pasta_id, competencia, item, versoes)
  select p_pasta, p_competencia, k.key, k.value from jsonb_each(p_conferencias) k
  on conflict (pasta_id, competencia, item) do update set versoes = excluded.versoes, vale = null, aplicada = false, criado_em = now()
   -- versão que ninguém conferiu ainda, ou a escolhida se perdeu: volta a esperar
   where c.versoes <> excluded.versoes or exists (
     select 1 from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) i
      where a.pasta_id = p_pasta and p_sem_original ? a.id::text and i->>'id' = c.item);
  return true;
end $$;

create or replace function public.xml_pasta_decidir(p_org uuid, p_reserva uuid, p_tarefa uuid, p_tentativa uuid, p_pasta uuid,
  p_competencia date, p_versao integer, p_arquivos jsonb, p_conferencias jsonb default '{}'::jsonb, p_ausentes jsonb default '{}'::jsonb,
  p_sem_original jsonb default '[]'::jsonb,  -- arquivos que o escritório apagou e cujo original não existe mais: não há como devolver as notas
  p_avisos jsonb default '{}'::jsonb)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_nfse constant boolean := extract(day from p_competencia) in (2, 3); v_tarefa public.xml_tarefas; v_antecipada boolean := false;
begin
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
  return public.xml_pasta_gravar(p_org, p_tarefa is null, case when v_antecipada then p_tentativa end,
    p_tarefa is not null and not v_nfse,
    p_pasta, p_competencia, p_versao, p_arquivos, p_conferencias, p_ausentes, p_sem_original, p_avisos);
end $$;

-- A decisão que leva notas dos monitores, ou que retira as canceladas: no lugar do pedido, vale a rota da origem aberta. Cada nota precisa estar na tabela do
-- monitor daquele CNPJ. `p_itens`: [{"origem", "cnpj", "item", "md5", "destino"}]. Sem `p_arquivos`, a pasta não muda: só se anota o que já está nela
create or replace function public.xml_pasta_decidir_monitor(p_org uuid, p_reserva uuid, p_pasta uuid, p_competencia date, p_versao integer,
  p_arquivos jsonb, p_itens jsonb, p_conferencias jsonb default '{}'::jsonb, p_ausentes jsonb default '{}'::jsonb, p_sem_original jsonb default '[]'::jsonb,
  p_avisos jsonb default '{}'::jsonb) returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_mes date := date_trunc('month', p_competencia)::date; v_rotas jsonb;
begin
  p_arquivos := nullif(p_arquivos, 'null'::jsonb);
  if extract(day from p_competencia) not in (1, 4) or jsonb_typeof(p_itens) is distinct from 'array' or p_arquivos is not null and jsonb_typeof(p_arquivos) <> 'array'
     or p_itens = '[]'::jsonb and p_arquivos is null or extract(day from p_competencia) = 4 and p_itens <> '[]'::jsonb
     or (select count(*) <> count(distinct (i->>'origem', i->>'cnpj', i->>'item')) from jsonb_array_elements(p_itens) i) then
    raise exception 'Decisão do monitor inválida.' using errcode = '22023';
  end if;
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  select o.drive_rotas into v_rotas from public.organizacoes o where o.id = p_org;
  if 'nova' not in (coalesce(v_rotas->>'nfe_recebidas', ''), coalesce(v_rotas->>'nfe_emitidas', ''), coalesce(v_rotas->>'nfce_monitor', ''))
     or exists (select 1 from jsonb_array_elements(p_itens) i where i->>'origem' not in ('nfe_recebidas', 'nfe_emitidas', 'nfce_monitor') or v_rotas->>(i->>'origem') is distinct from 'nova') then
    return false;
  end if;
  -- nota de outro CNPJ, de outro escritório, que saiu da tabela ou que não vale: o robô lê de novo
  if exists (
       with i as materialized (select x.*, split_part(x.item, ':', 2) as chave from jsonb_to_recordset(p_itens) x(origem text, cnpj text, item text, destino text)),
       n as materialized (select g.*, x.chave, x.presa, x.situacao from (select distinct i.origem, i.cnpj from i) g cross join lateral public.xml_monitor_notas(p_org, g.origem, g.cnpj, v_mes) x)
       select 1 from i left join n on n.origem = i.origem and n.cnpj = i.cnpj and n.chave = i.chave
        where n.situacao = 'cancelada' or (n.chave is null or n.presa) and not (i.item like 'evento:%' and exists (  -- a carta de correção segue a nota que o ATF trouxe
          select 1 from public.xml_publicacoes a cross join jsonb_array_elements(a.itens) z
           where a.pasta_id = p_pasta and a.competencia = p_competencia and a.estado = 'publicada' and z->>'id' = 'nota:' || i.chave))) then return false; end if;
  -- sem pedido, só entra a nota dita em `p_itens`; de outro serviço, só o que já estava na pasta e saiu de um ZIP desfeito
  if extract(day from p_competencia) = 1 and exists (
       select 1 from jsonb_array_elements(p_arquivos) x cross join jsonb_array_elements(x->'itens') a
        where not x ? 'id' and not x ? 'sai' and a->>'id' not like 'doc:%' and not case when x->>'servico' like 'mon\_%'
              then exists (select 1 from jsonb_array_elements(p_itens) i where i->>'item' = a->>'id' and i->>'destino' = 'pasta'
                              and x->>'servico' = case i->>'origem' when 'nfe_recebidas' then 'mon_recebidas' when 'nfe_emitidas' then 'mon_emitidas' else 'mon_nfce' end)
              else exists (select 1 from public.xml_publicacoes b cross join jsonb_array_elements(b.itens) z
                            where b.pasta_id = p_pasta and b.competencia = p_competencia and b.estado = 'publicada' and z->>'id' = a->>'id') end) then
    raise exception 'A decisão põe na pasta uma nota de monitor sem dizer de qual.' using errcode = '22023';
  end if;
  if p_arquivos is not null and not public.xml_pasta_gravar(p_org, false, null, false, p_pasta, p_competencia, p_versao, p_arquivos, p_conferencias, p_ausentes, p_sem_original, p_avisos) then
    return false;
  end if;
  -- o que se anota como tratado deixa de ser devido: só vale se for verdade depois desta decisão
  if exists (
       with aqui as materialized (select z->>'id' as item from public.xml_pastas_entrega p join public.xml_publicacoes a on a.pasta_id = p.id cross join jsonb_array_elements(a.itens) z
         where p.id = p_pasta and p.org_id = p_org and a.competencia = p_competencia and a.estado in ('criar', 'publicada'))
       select 1 from jsonb_array_elements(p_itens) i
        where case i->>'destino' when 'pasta' then i->>'item' not in (select aqui.item from aqui)
                else not exists (select 1 from public.xml_pasta_conferencias k join public.xml_pastas_entrega p on p.id = k.pasta_id and p.org_id = p_org
                                  where k.pasta_id = p_pasta and k.competencia = p_competencia and k.item = i->>'item') end) then
    raise exception 'O que o monitor anotou não confere com a pasta.' using errcode = '22023';
  end if;
  insert into public.xml_monitor_entregas as e (org_id, origem, cnpj, item, competencia, md5, destino)
  select p_org, i.origem, i.cnpj, i.item, v_mes, i.md5, i.destino from jsonb_to_recordset(p_itens) i(origem text, cnpj text, item text, md5 text, destino text)
  on conflict (org_id, origem, cnpj, item) do update set competencia = excluded.competencia, md5 = excluded.md5, destino = excluded.destino, gravado_em = now()
   where (e.md5, e.destino, e.competencia) is distinct from (excluded.md5, excluded.destino, excluded.competencia);
  return true;
end $$;

do $$
declare f text;
begin
  foreach f in array array['xml_monitor_notas(uuid, text, text, date)', 'xml_notas_canceladas(uuid, date)', 'xml_notas_em_outra(uuid, date, uuid)', 'xml_monitor_indicar_pasta(uuid, text, text)',
    'xml_pasta_gravar(uuid, boolean, uuid, boolean, uuid, date, integer, jsonb, jsonb, jsonb, jsonb, jsonb)'] loop
    execute format('revoke all on function public.%s from public, anon, authenticated, service_role', f);
  end loop;
  foreach f in array array['xml_monitor_meses(uuid)', 'xml_monitor_ler(uuid, uuid, text, text, date)', 'xml_monitor_pastas(uuid, text, jsonb, boolean)', 'xml_monitor_retirar_meses(uuid)',
    'xml_monitor_retirar(uuid, date)', 'xml_monitor_pendencias_gravar(uuid, uuid, text, text, date, jsonb, boolean)', 'xml_pasta_ler(uuid, uuid, text, date, uuid)',
    'xml_pasta_decidir(uuid, uuid, uuid, uuid, uuid, date, integer, jsonb, jsonb, jsonb, jsonb, jsonb)',
    'xml_pasta_decidir_monitor(uuid, uuid, uuid, date, integer, jsonb, jsonb, jsonb, jsonb, jsonb, jsonb)'] loop
    execute format('revoke all on function public.%s from public, anon, authenticated, service_role', f);
    execute format('grant execute on function public.%s to service_role', f);
  end loop;
  grant execute on function public.xml_monitor_indicar_pasta(uuid, text, text) to authenticated;
end $$;

notify pgrst, 'reload schema';
commit;

-- Monitores de NF-e emitidas e de NFC-e:
-- 1. "Consultar de novo" termina. A lista não dizia quais notas já tinham sido conferidas no pedido: com mais notas do que cabem numa rodada, a empresa
--    repetia as mesmas consultas a cada 15 minutos, sem fim.
-- 2. Nota do mês anterior é conferida mais uma vez, a partir do dia 3, por último: o cancelamento depois das 48 horas passa a ser visto (PO-78-43).
-- 3. NFC-e de empresa sem XML de referência não é lida de novo para sempre: sem ele não há XML a montar, e cada leitura custa um captcha.
-- Aplicar depois de atualizar o robô: o antigo baixaria de novo, pago, o documento de cada nota conferida.
begin;
set local lock_timeout = '5s';

alter table public.xml_nfce_monitor add column if not exists reconsultar_em timestamptz;      -- quando o escritório pediu
alter table public.xml_nfe_emit_monitor add column if not exists reconsultar_em timestamptz;
update public.xml_nfce_monitor set reconsultar_em = now() where reconsultar and reconsultar_em is null;
update public.xml_nfe_emit_monitor set reconsultar_em = now() where reconsultar and reconsultar_em is null;

-- A nota do mês anterior conferida antes disto é conferida de novo. O dia 3 dá as 48 horas à nota do último dia do mês. Nos dias 1 e 2, nulo.
create or replace function public.xml_conferir_desde(p_agora timestamptz) returns timestamptz
language sql stable set search_path = pg_catalog, pg_temp as $$
  select case when extract(day from p_agora at time zone 'America/Fortaleza') >= 3
    then (date_trunc('month', p_agora at time zone 'America/Fortaleza') + interval '2 days') at time zone 'America/Fortaleza' end;
$$;
revoke all on function public.xml_conferir_desde(timestamptz) from public, anon, authenticated, service_role;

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
                                         and substring(h.chave, 3, 4) < substring(s.chave_referencia, 3, 4)))
                                     order by s.serie)
                     from public.xml_nfce_series s where s.monitor_id = m.id), '[]'::jsonb),
         -- números já encontrados, por série: não são procurados de novo
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfce_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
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
   where m.id = any(v_ids);
end $$;

create or replace function public.xml_nfce_pedir_reconsulta(p_id uuid) returns boolean
language plpgsql security definer set search_path = public as $$
begin
  update public.xml_nfce_monitor set reconsultar_em = case when reconsultar then reconsultar_em else now() end, reconsultar = true, proxima_consulta = now(),
         status = case when status in ('erro', 'certificado', 'referencia') then 'fila' else status end
   where id = p_id and ativo and status <> 'processando'
     and (org_id = (select public.minha_org()) or public.sou_admin());
  return found;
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
                                         and substring(h.chave, 3, 4) < substring(s.chave_referencia, 3, 4)))
                                     order by s.serie)
                     from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa), '[]'::jsonb),
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfe_emit_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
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
   where m.id = any(v_ids);
end $$;

create or replace function public.xml_nfe_emit_pedir_reconsulta(p_id uuid) returns boolean
language plpgsql security definer set search_path = public as $$
begin
  update public.xml_nfe_emit_monitor set reconsultar_em = case when reconsultar then reconsultar_em else now() end, reconsultar = true, proxima_consulta = now(),
         status = case when status in ('erro', 'certificado', 'referencia') then 'fila' else status end
   where id = p_id and ativo and status <> 'processando'
     and (org_id = (select public.minha_org()) or public.sou_admin());
  return found;
end $$;

notify pgrst, 'reload schema';
commit;

-- Monitores na pasta da Domínio, parte do portal (7c-e). A entrega continua trancada: quem abre é a migração seguinte.
-- 1. A empresa que só tem monitor ganha pasta pelo CNPJ, como a que só tem NFS-e.
-- 2. "Entregar este mês" (PO-78-45): o que o escritório apagou, e o que ainda não foi, volta para a pasta.
-- 3. O portal passa a dizer o que não entrou na pasta, e por quê.
-- 4. Nota cancelada que chegou em duas versões deixa de ser pedida à LotiVisse.
-- Aplicar depois da 20261231150000. O robô funciona com ou sem ela.
begin;
set local lock_timeout = '5s';

-- ------------------------------------------------------------------------------------------------ a empresa que só tem monitor
-- Interna: as empresas de cada monitor, nos escritórios em que a entrega de algum monitor já foi preparada
create or replace function public.xml_monitor_empresas() returns table (org_id uuid, origem text, cnpj text, nome text, codigo text)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select m.* from (
    select r.org_id, 'nfe_recebidas', r.cnpj, r.nome, btrim(r.codigo) from public.xml_nfe_monitor r
    union all select s.org_id, 'nfe_emitidas', s.cnpj, s.nome, btrim(s.codigo) from public.xml_nfe_emit_monitor s
    union all select c.org_id, 'nfce_monitor', c.cnpj, c.nome, btrim(c.codigo) from public.xml_nfce_monitor c) m(org_id, origem, cnpj, nome, codigo)
    join public.organizacoes o on o.id = m.org_id and o.drive_rotas ?| array['nfe_recebidas', 'nfe_emitidas', 'nfce_monitor'];
$$;

-- Interna: a identidade da pasta (inscrição ou, sem ela, o CNPJ da NFS-e ou de um monitor) está no cadastro do escritório.
create or replace function public.xml_pasta_no_cadastro(p_org uuid, p_ie text) returns boolean
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select exists (select 1 from public.xml_empresas e where e.org_id = p_org and e.ie = p_ie)
      or exists (select 1 from public.xml_nfse_empresas n where n.org_id = p_org and n.cnpj = p_ie)
      or p_ie ~ '^[0-9]{14}$' and exists (select 1 from public.xml_monitor_empresas() m where m.org_id = p_org and m.cnpj = p_ie);
$$;

create or replace function public.xml_pastas_portal() returns table (
  org_id uuid, escritorio text, ie text, cnpj text, empresa text, no_cadastro boolean, codigo_cadastro text, codigo text, apelido text,
  nome_pasta text, renomear_de text, confirmada_nome text, confirmada_em timestamptz, entregue boolean, esperando integer, codigo_de text,
  codigo_de_removida boolean, pode_mudar boolean)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with quem as (select public.sou_admin() as admin, public.minha_org() as org),
  orgs as (select o.id, o.nome, q.admin, o.drive_rotas ? 'nfse_nacional' as nfse from quem q join public.organizacoes o on q.admin or o.id = q.org
            where o.drive_rotas ?| array['sefaz_pb', 'nfse_nacional']),
  monitores as materialized (  -- a que só tem monitor aparece pelo CNPJ. O nome e o código são os do primeiro monitor que os tem
    select m.org_id, m.cnpj, (array_agg(m.nome order by m.nome = '', m.ordem))[1] as nome, (array_agg(m.codigo order by m.codigo = '', m.ordem))[1] as codigo
      from (select x.*, array_position(array['nfe_recebidas', 'nfe_emitidas', 'nfce_monitor'], x.origem) as ordem from public.xml_monitor_empresas() x) m join orgs o on o.id = m.org_id
     where not exists (select 1 from public.xml_empresas e where e.org_id = m.org_id and e.cnpj = m.cnpj) group by 1, 2),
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
    union select m.org_id, m.cnpj from monitores m
    union select p.org_id, p.ie from public.xml_pastas_entrega p join orgs o on o.id = p.org_id
           where exists (select 1 from public.xml_pasta_meses m where m.pasta_id = p.id)
    union select t.org_id, t.ie from esperando t)
  select i.org_id, o.nome, i.ie, coalesce(e.cnpj, x.cnpj, k.cnpj, ''), coalesce(e.nome, x.nome, k.nome, p.apelido, t.nome, ''), e.id is not null or x.id is not null or k.cnpj is not null,
         c.codigo, p.codigo, p.apelido, p.nome, coalesce(p.renomear_de, ''), p.confirmada_nome, p.confirmada_em, m.tem, coalesce(t.n, 0), r.nome,
         coalesce(r.removida, false), (o.admin or not m.tem) and n.motivo is distinct from 'nfse_codigo'
    from identidades i join orgs o on o.id = i.org_id
    left join public.xml_empresas e on e.org_id = i.org_id and e.ie = i.ie
    left join public.xml_nfse_empresas x on x.org_id = i.org_id and x.cnpj = i.ie
    left join monitores k on k.org_id = i.org_id and k.cnpj = i.ie
    left join notas n on n.org_id = i.org_id and n.cnpj = i.ie and n.ie = i.ie
    left join public.xml_pastas_entrega p on p.org_id = i.org_id and p.ie = i.ie
    cross join lateral (select coalesce(e.codigo, nullif(x.codigo, ''), k.codigo, '') as codigo) c
    cross join lateral (select exists (select 1 from public.xml_pasta_meses y where y.pasta_id = p.id) as tem) m
    left join esperando t on p.id is null and t.org_id = i.org_id and t.ie = i.ie
    -- de quem é a pasta que já usa o código do cadastro desta empresa (PO-78-35). A que nasceu pelo CNPJ dela não é de outra
    left join lateral (select y.nome, not z.tem as removida
                         from public.xml_pastas_entrega y cross join lateral (select public.xml_pasta_no_cadastro(y.org_id, y.ie) as tem) z
                        where p.id is null and y.org_id = i.org_id and y.ie is distinct from e.cnpj and lower(y.codigo) = lower(btrim(c.codigo))
                          and (z.tem or public.xml_pasta_pedidos(y.org_id, y.ie) > 0 or exists (select 1 from public.xml_pasta_meses w where w.pasta_id = y.id))) r on true
   order by o.nome, 5, i.ie;
$$;

create or replace function public.xml_pasta_nomear(p_org uuid, p_ie text, p_codigo text, p_apelido text, p_visto text, p_assumir boolean default false)
returns text language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare
  v_admin boolean := public.sou_admin(); v_pasta public.xml_pastas_entrega; v_outra public.xml_pastas_entrega; v_entregue boolean; v_quem public.perfis; v_nome_de_quem text;
  v_codigo text := normalize(btrim(p_codigo), nfc); v_apelido text := normalize(btrim(p_apelido), nfc); v_nome text := v_codigo || '-' || v_apelido;
begin
  if not v_admin and p_org is distinct from public.minha_org() then return 'sem_empresa'; end if;
  perform pg_advisory_xact_lock(hashtextextended('entrega:' || p_org::text, 0));
  perform 1 from public.organizacoes o where o.id = p_org and case when p_ie ~ '^[0-9]{14}$' then o.drive_rotas ?| array['nfse_nacional', 'nfe_recebidas', 'nfe_emitidas', 'nfce_monitor'] else o.drive_rotas ?| array['sefaz_pb', 'nfse_nacional'] end;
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
  update public.xml_pastas_drive d set caminho = 'Consulta Monitor Fiscal/' || v_nome || substr(d.caminho, length('Consulta Monitor Fiscal/' || v_pasta.nome) + 1)
   where d.org_id = p_org and starts_with(d.caminho || '/', 'Consulta Monitor Fiscal/' || v_pasta.nome || '/');
  return 'ok';
exception when check_violation or not_null_violation then return 'invalido';
end $$;

-- Para a mesma tela: as empresas que só têm monitor. `codigos`: os que os monitores dizem, quando são diferentes. `completar`: a empresa do cadastro
-- com o mesmo nome ou código e sem CNPJ. É provavelmente a mesma, e completar o CNPJ evita duas pastas
create or replace function public.xml_pastas_monitor_portal() returns table (org_id uuid, cnpj text, codigos text[], completar text)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with quem as (select public.sou_admin() as admin, public.minha_org() as org)
  select m.org_id, m.cnpj, coalesce(array_agg(distinct m.codigo) filter (where m.codigo <> ''), '{}'),
         coalesce((select min(e.nome) from public.xml_empresas e where e.org_id = m.org_id and e.cnpj = ''
                     and (lower(btrim(e.nome)) = any(array_agg(lower(btrim(m.nome)))) or btrim(e.codigo) <> '' and lower(btrim(e.codigo)) = any(array_agg(lower(m.codigo))))), '')
    from public.xml_monitor_empresas() m join quem q on q.admin or m.org_id = q.org
   where not exists (select 1 from public.xml_empresas e where e.org_id = m.org_id and e.cnpj = m.cnpj)
   group by m.org_id, m.cnpj order by 1, 2;
$$;

-- ------------------------------------------------------------------------------------------------ entregar este mês
create table if not exists public.xml_monitor_pedidos (
  id           uuid primary key default gen_random_uuid(),
  org_id       uuid not null references public.organizacoes(id) on delete cascade,
  origem       text not null check (origem in ('nfe_recebidas', 'nfe_emitidas', 'nfce_monitor')),
  cnpj         text not null check (cnpj ~ '^[0-9]{14}$'),
  competencia  date not null check (extract(day from competencia) = 1),
  criado_em    timestamptz not null default clock_timestamp(),  -- só volta o que foi entregue antes disto
  pedido_por   uuid references public.perfis(id) on delete set null,
  pedido_nome  text not null default '',
  encerrado_em timestamptz,
  desfecho     text not null default '' check (desfecho in ('', 'atendido', 'parou')),
  entregues    integer not null default 0,   -- notas que entraram ou voltaram para a pasta
  pendentes    integer not null default 0,   -- as que não entraram: aparecem em Pastas no Drive, com o motivo
  no_atf       integer not null default 0,   -- as que o escritório apagou e que vieram do ATF: só voltam com pedido do ATF
  nao_voltaram integer not null default 0,   -- arquivos que o sistema não tem mais, nem na lixeira do Drive
  incompleto   boolean not null default false,  -- fechou pelo prazo de um dia, com parte do mês sem conferir
  andamento    jsonb not null default '{}',  -- do robô: até onde conferiu o que foi apagado, para não recomeçar a cada passada
  check ((encerrado_em is null) = (desfecho = ''))
);
create unique index if not exists xml_monitor_pedidos_aberto_idx on public.xml_monitor_pedidos (org_id, origem, cnpj, competencia) where encerrado_em is null;
create index if not exists xml_monitor_pedidos_empresa_idx on public.xml_monitor_pedidos (org_id, origem, cnpj, criado_em desc);
alter table public.xml_monitor_pedidos enable row level security;
revoke all on public.xml_monitor_pedidos from public, anon, authenticated, service_role;

-- Interna: por que a empresa não pode pedir agora, ou vazio
create or replace function public.xml_monitor_entrega_situacao(p_org uuid, p_origem text, p_cnpj text) returns text
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select case when not o.ativo then 'suspenso'
              when coalesce(o.drive_rotas->>p_origem, '') in ('', 'preparando') then 'desligada'
              when o.drive_rotas->>p_origem <> 'nova' or o.drive_rotas->>'sefaz_pb' is distinct from 'nova' then 'pausada'
              when not exists (select 1 from public.xml_pastas_entrega p where p.org_id = p_org
                                 and (p.ie = p_cnpj or p.ie in (select e.ie from public.xml_empresas e where e.org_id = p_org and e.cnpj = p_cnpj))) then 'sem_pasta'
              else '' end
    from public.organizacoes o where o.id = p_org;
$$;

-- Devolve 'ok', 'ja_pedido', 'sem_empresa', 'invalido' ou a situação acima
create or replace function public.xml_monitor_pedir(p_org uuid, p_origem text, p_cnpj text, p_mes date) returns text
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_admin boolean := public.sou_admin(); v_situacao text; v_quem public.perfis;
begin
  if auth.uid() is null or not v_admin and p_org is distinct from public.minha_org() then return 'sem_empresa'; end if;
  if p_mes is null or extract(day from p_mes) <> 1 or p_mes < date '2006-01-01' or p_mes > (clock_timestamp() at time zone 'America/Fortaleza')::date then return 'invalido'; end if;
  perform 1 from public.organizacoes o where o.id = p_org for share;  -- a suspensão no mesmo instante vê o pedido, ou o pedido vê a suspensão
  if not exists (select 1 from public.xml_monitor_empresas() m where m.org_id = p_org and m.origem = p_origem and m.cnpj = p_cnpj) then return 'sem_empresa'; end if;
  v_situacao := public.xml_monitor_entrega_situacao(p_org, p_origem, p_cnpj);
  if v_situacao <> '' then return v_situacao; end if;
  select q.* into v_quem from public.perfis q where q.id = auth.uid();
  insert into public.xml_monitor_pedidos (org_id, origem, cnpj, competencia, pedido_por, pedido_nome)
  values (p_org, p_origem, p_cnpj, p_mes, v_quem.id, coalesce(nullif(v_quem.nome, ''), case when v_admin then 'LotiVisse' else v_quem.email end, ''))
  on conflict (org_id, origem, cnpj, competencia) where encerrado_em is null do nothing;
  return case when found then 'ok' else 'ja_pedido' end;
end $$;

-- O que a tela da empresa mostra: a situação, as pastas em que as notas entram, as inscrições ainda sem pasta e os últimos pedidos
create or replace function public.xml_monitor_entrega(p_org uuid, p_origem text, p_cnpj text) returns jsonb
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select jsonb_build_object('situacao', public.xml_monitor_entrega_situacao(p_org, p_origem, p_cnpj),
    'pastas', coalesce((select jsonb_agg(p.nome order by p.nome) from public.xml_pastas_entrega p where p.org_id = p_org
      and (p.ie = p_cnpj or p.ie in (select e.ie from public.xml_empresas e where e.org_id = p_org and e.cnpj = p_cnpj))), '[]'::jsonb),
    'sem_pasta', coalesce((select jsonb_agg(e.ie order by e.ie) from public.xml_empresas e where e.org_id = p_org and e.cnpj = p_cnpj
      and not exists (select 1 from public.xml_pastas_entrega p where p.org_id = p_org and p.ie = e.ie)), '[]'::jsonb),
    'pedidos', coalesce((select jsonb_agg(to_jsonb(x) - 'org_id' - 'origem' - 'cnpj' - 'pedido_por' - 'andamento' order by x.criado_em desc) from (select * from public.xml_monitor_pedidos k
      where k.org_id = p_org and k.origem = p_origem and k.cnpj = p_cnpj order by k.criado_em desc limit 5) x), '[]'::jsonb))
   where (public.sou_admin() or p_org = public.minha_org())
     and exists (select 1 from public.xml_monitor_empresas() m where m.org_id = p_org and m.origem = p_origem and m.cnpj = p_cnpj);
$$;

create or replace function public.xml_monitor_pedido_andar(p_org uuid, p_reserva uuid, p_pedido uuid, p_andamento jsonb) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  update public.xml_monitor_pedidos k set andamento = p_andamento where k.id = p_pedido and k.org_id = p_org and k.encerrado_em is null;
  return found;
end $$;

-- O robô conferiu o mês inteiro. Quantas entraram se vê na pasta, e não no que ele diz: ele pode ter reiniciado no meio
create or replace function public.xml_monitor_pedido_fechar(p_org uuid, p_reserva uuid, p_pedido uuid, p_pendentes integer, p_incompleto boolean) returns boolean
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if not public.xml_publicador_travar(p_org, p_reserva) then return false; end if;
  update public.xml_monitor_pedidos k set encerrado_em = clock_timestamp(), desfecho = 'atendido', pendentes = p_pendentes, incompleto = p_incompleto,
         no_atf = coalesce((k.andamento->>'no_atf')::integer, 0), nao_voltaram = coalesce((k.andamento->>'nao_voltaram')::integer, 0),
         entregues = (select count(distinct i->>'id') from public.xml_pastas_entrega p join public.xml_publicacoes a on a.pasta_id = p.id cross join jsonb_array_elements(a.itens) i
           where p.org_id = k.org_id and (p.ie = k.cnpj or p.ie in (select e.ie from public.xml_empresas e where e.org_id = k.org_id and e.cnpj = k.cnpj))
             and a.competencia = k.competencia and a.estado = 'publicada' and a.publicada_em >= k.criado_em and i->>'id' like 'nota:%'
             and a.servico = case k.origem when 'nfe_recebidas' then 'mon_recebidas' when 'nfe_emitidas' then 'mon_emitidas' else 'mon_nfce' end)
   where k.id = p_pedido and k.org_id = p_org and k.encerrado_em is null;
  return true;
end $$;

-- Suspender o escritório ou pausar a entrega encerra o pedido: ninguém o atenderia, e "já pedido" ficaria na tela para sempre. Depois, é pedir de novo
create or replace function public.xml_monitor_pedidos_parar() returns trigger
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  update public.xml_monitor_pedidos k set encerrado_em = clock_timestamp(), desfecho = 'parou'
   where k.org_id = new.id and k.encerrado_em is null
     and (not new.ativo or new.drive_rotas->>'sefaz_pb' is distinct from 'nova' or new.drive_rotas->>k.origem is distinct from 'nova');
  return null;
end $$;
drop trigger if exists xml_monitor_pedidos_parar on public.organizacoes;
create trigger xml_monitor_pedidos_parar after update of ativo, drive_rotas on public.organizacoes
  for each row when (old.ativo is distinct from new.ativo or old.drive_rotas is distinct from new.drive_rotas) execute function public.xml_monitor_pedidos_parar();

-- Com o pedido aberto, o mês inteiro entra, para todas as inscrições, mesmo sem nota nenhuma: é o robô que o encerra
create or replace function public.xml_monitor_meses(p_org uuid) returns jsonb
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with r as (
    select x.origem, x.tipo, (o.drive_rotas_desde->>x.origem)::timestamptz as desde from public.organizacoes o
      cross join (values ('nfe_recebidas', 'nfe_entrada'), ('nfe_emitidas', 'nfe_saida'), ('nfce_monitor', 'nfce')) x(origem, tipo)
     where o.id = p_org and o.ativo and o.drive_rotas->>'sefaz_pb' = 'nova' and o.drive_rotas->>x.origem = 'nova'),
  notas as (  -- só o resumo não conta, mas o mês aparece: a carta de correção pode ser de nota que o ATF trouxe
    select 'nfe_recebidas' as origem, v.cnpj, substr(n.chave, 3, 4) as mes, 0::bigint as paradas, max(greatest(n.pronta_em, n.encontrada_em, v.vista_em)) filter (where n.completa) as ultima,
           count(*) as n, count(*) filter (where n.situacao = 'autorizada') as valem, count(*) filter (where n.situacao = 'cancelada') as canceladas
      from public.xml_nfe_notas_empresas v join public.xml_nfe_notas n on n.org_id = v.org_id and n.chave = v.chave where v.org_id = p_org group by 2, 3
    union all
    select 'nfe_emitidas', n.cnpj, substr(n.chave, 3, 4), 0, max(greatest(n.pronta_em, n.encontrada_em)) filter (where n.xml_pronto),
           count(*), count(*) filter (where n.situacao = 'autorizada'), count(*) filter (where n.situacao = 'cancelada')
      from public.xml_nfe_emit_notas n where n.org_id = p_org group by 2, 3
    union all
    select 'nfce_monitor', n.cnpj, substr(n.chave, 3, 4), count(*) filter (where public.xml_nfce_parada(n) <> ''), max(greatest(n.pronta_em, n.encontrada_em)) filter (where n.xml_pronto),
           count(*), count(*) filter (where n.situacao = 'autorizada'), count(*) filter (where n.situacao = 'cancelada')
      from public.xml_nfce_notas n where n.org_id = p_org group by 2, 3),
  tratadas as (select e.origem, e.cnpj, e.competencia, count(*) as n, max(e.gravado_em) as ultima from public.xml_monitor_entregas e where e.org_id = p_org group by 1, 2, 3),
  pedidos as (  -- só o que terminou depois da ligação
    select r.origem, e.cnpj, date_trunc('month', g.data_inicio)::date as mes, array_agg(distinct t.ie order by t.ie) as ies
      from r join public.xml_tarefas t on t.org_id = p_org and t.status in ('concluido', 'sem_notas') and r.tipo = any(t.tipos) and t.concluido_em >= r.desde
      join public.xml_agendamentos g on g.id = t.agendamento_id join public.xml_empresas e on e.org_id = p_org and e.ie = t.ie group by 1, 2, 3),
  pastas as (  -- a pasta aberta pelo CNPJ tem o CNPJ no lugar da inscrição
    select x.cnpj, string_agg(concat_ws('=', p.ie, p.monitor_cnpj), ',' order by p.ie) as pastas
      from (select e.cnpj, e.ie from public.xml_empresas e where e.org_id = p_org union select p.ie, p.ie from public.xml_pastas_entrega p where p.org_id = p_org) x
      join public.xml_pastas_entrega p on p.org_id = p_org and p.ie = x.ie group by 1)
  select coalesce(jsonb_agg(jsonb_build_object('origem', b.origem, 'cnpj', b.cnpj, 'competencia', m.mes, 'ies', a.ies, 'pedido', case when k.id is not null then jsonb_build_object('id', k.id, 'em', k.criado_em, 'vencido', k.criado_em < clock_timestamp() - interval '24 hours', 'andamento', k.andamento) end,
           'carimbo', concat_ws('|', k.id, n.n, n.valem, n.canceladas, n.paradas, n.ultima, t.n, t.ultima, f.pastas, a.ies::text)) order by k.criado_em, m.mes desc, b.origem, b.cnpj), '[]'::jsonb)
    from (select n.origem, n.cnpj, n.mes from notas n union select a.origem, a.cnpj, to_char(a.competencia, 'YYMM') from public.xml_monitor_pedidos a where a.org_id = p_org and a.encerrado_em is null) b
    join r on r.origem = b.origem
    left join notas n on n.origem = b.origem and n.cnpj = b.cnpj and n.mes = b.mes
    cross join lateral (select to_date('20' || b.mes, 'YYYYMM') as mes) m
    left join public.xml_monitor_pedidos k on k.org_id = p_org and k.origem = b.origem and k.cnpj = b.cnpj and k.competencia = m.mes and k.encerrado_em is null
    left join pedidos d on d.origem = b.origem and d.cnpj = b.cnpj and d.mes = m.mes
    left join tratadas t on t.origem = b.origem and t.cnpj = b.cnpj and t.competencia = m.mes
    left join pastas f on f.cnpj = b.cnpj
    -- o mês antigo que alguém pediu continua sendo visto enquanto houver o que não entrou: resolvido o motivo, o robô entrega sem outro pedido
    cross join lateral (select exists (select 1 from public.xml_monitor_pendencias q where q.org_id = p_org and q.origem = b.origem and q.cnpj = b.cnpj and q.competencia = m.mes)
      and exists (select 1 from public.xml_monitor_pedidos a where a.org_id = p_org and a.origem = b.origem and a.cnpj = b.cnpj and a.competencia = m.mes and a.desfecho = 'atendido') as falta) f2
    cross join lateral (select k.id is not null or f2.falta or m.mes >= date_trunc('month', r.desde at time zone 'America/Fortaleza')::date - interval '1 month' or coalesce(n.ultima >= r.desde, false) as todo) x
    cross join lateral (select case when not x.todo then d.ies end as ies) a
   where x.todo or d.ies is not null;
$$;

-- No pedido, a nota anotada como entregue que não está em pasta nenhuma (o ATF a tinha num ZIP que se perdeu) volta a ser devida
create or replace function public.xml_monitor_ler(p_org uuid, p_reserva uuid, p_origem text, p_cnpj text, p_mes date) returns jsonb
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_pastas text[];
begin
  if not public.xml_publicador_travar(p_org, p_reserva) or not exists (select 1 from public.organizacoes o where o.id = p_org and o.drive_rotas->>p_origem = 'nova') then return null; end if;
  select coalesce(array_agg(p.ie order by p.ie), '{}') into v_pastas from public.xml_pastas_entrega p
   where p.org_id = p_org and (p.ie = p_cnpj or p.ie in (select e.ie from public.xml_empresas e where e.org_id = p_org and e.cnpj = p_cnpj));
  return jsonb_build_object(
    'notas', coalesce((select jsonb_object_agg(n.chave, jsonb_build_object('presa', n.presa, 'motivo', case when o.chave is null then n.motivo else '' end, 'salva', n.salva,
        'situacao', case when c.chave is null then n.situacao else 'cancelada' end))  -- só o monitor de quem emitiu pode saber do cancelamento
      from public.xml_monitor_notas(p_org, p_origem, p_cnpj, p_mes) n left join public.xml_notas_canceladas(p_org, p_mes) c on c.chave = n.chave
      left join (  -- a NFC-e cujo XML original o ATF já entregou não depende mais do montado
        select distinct split_part(i->>'id', ':', 2) as chave from public.xml_pastas_entrega p join public.xml_publicacoes a on a.pasta_id = p.id
         cross join jsonb_array_elements(a.itens) i where p_origem = 'nfce_monitor' and p.org_id = p_org and p.ie = any(v_pastas) and a.competencia = p_mes
           and a.estado = 'publicada' and i->>'id' like 'nota:%' and (i->>'qualidade')::integer > 0) o on o.chave = n.chave), '{}'::jsonb),
    'itens', coalesce((select jsonb_object_agg(e.item, e.md5) from public.xml_monitor_entregas e
      where e.org_id = p_org and e.origem = p_origem and e.cnpj = p_cnpj and e.competencia = p_mes
        and (e.destino <> 'pasta' or not exists (select 1 from public.xml_monitor_pedidos k where k.org_id = p_org and k.origem = p_origem and k.cnpj = p_cnpj and k.competencia = p_mes and k.encerrado_em is null)
          or e.item in (select i->>'id' from public.xml_pastas_entrega p join public.xml_publicacoes a on a.pasta_id = p.id cross join jsonb_array_elements(a.itens) i
            where p.org_id = p_org and p.ie = any(v_pastas) and a.competencia = p_mes and a.estado in ('criar', 'publicada')))), '{}'::jsonb),
    'pastas', to_jsonb(v_pastas));
end $$;

-- ------------------------------------------------------------------------------------------------ o que não entrou na pasta
-- `inscricoes`: as do CNPJ, com a pasta de cada uma, para a LotiVisse indicar. Na origem "retirada", `exemplos` são as pastas em que a cancelada continua
create or replace function public.xml_monitor_pendencias_portal() returns table (org_id uuid, escritorio text, origem text, cnpj text, empresa text, competencia date, motivo text,
  quantidade integer, exemplos text[], desde timestamptz, inscricoes jsonb)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with quem as (select public.sou_admin() as admin, public.minha_org() as org)
  select x.org_id, o.nome, x.origem, x.cnpj,
         coalesce((select max(m.nome) from public.xml_monitor_empresas() m where m.org_id = x.org_id and m.cnpj = x.cnpj),
                  (select min(e.nome) from public.xml_empresas e where e.org_id = x.org_id and e.cnpj = x.cnpj and x.cnpj <> ''), ''),
         x.competencia, x.motivo, x.quantidade,
         case when x.origem = 'retirada' then coalesce((select array_agg(p.nome order by p.nome) from public.xml_pastas_entrega p where p.org_id = x.org_id and p.ie = any(x.exemplos)), '{}') else x.exemplos end,
         x.desde,
         case when x.motivo = 'monitor_inscricao' then coalesce((select jsonb_agg(jsonb_build_object('ie', e.ie, 'pasta', p.nome, 'indicada', p.monitor_cnpj is not distinct from x.cnpj) order by e.ie)
           from public.xml_empresas e left join public.xml_pastas_entrega p on p.org_id = e.org_id and p.ie = e.ie where e.org_id = x.org_id and e.cnpj = x.cnpj), '[]'::jsonb) else '[]'::jsonb end
    from quem q join public.xml_monitor_pendencias x on q.admin or x.org_id = q.org join public.organizacoes o on o.id = x.org_id
   -- "tenta de novo sozinho" só vale para o mês que o robô ainda olha: o antigo, cujo pedido foi interrompido, espera outro pedido
   where x.motivo not in ('falhou', 'recusada') or x.origem = 'retirada'
      or x.competencia >= date_trunc('month', (o.drive_rotas_desde->>x.origem)::timestamptz at time zone 'America/Fortaleza')::date - interval '1 month'
      or coalesce((select bool_or(k.desfecho <> 'parou') from public.xml_monitor_pedidos k
            where k.org_id = x.org_id and k.origem = x.origem and k.cnpj = x.cnpj and k.competencia = x.competencia), true)
   order by x.origem <> 'retirada', x.desde, x.org_id, x.cnpj, x.competencia, x.origem, x.motivo;
$$;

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
   where c.vale is not null or extract(day from c.competencia) <> 1  -- a cancelada não vai à pasta: não há o que escolher
      or not exists (select 1 from public.xml_notas_canceladas(p.org_id, c.competencia) k where k.chave = split_part(c.item, ':', 2))
   order by c.aplicada, c.criado_em desc, c.item;
$$;

do $$
declare f text;
begin
  foreach f in array array['xml_monitor_empresas()', 'xml_monitor_entrega_situacao(uuid, text, text)', 'xml_monitor_pedidos_parar()', 'xml_pasta_no_cadastro(uuid, text)'] loop
    execute format('revoke all on function public.%s from public, anon, authenticated, service_role', f);
  end loop;
  foreach f in array array['xml_monitor_meses(uuid)', 'xml_monitor_ler(uuid, uuid, text, text, date)', 'xml_monitor_pedido_andar(uuid, uuid, uuid, jsonb)', 'xml_monitor_pedido_fechar(uuid, uuid, uuid, integer, boolean)'] loop
    execute format('revoke all on function public.%s from public, anon, authenticated, service_role', f);
    execute format('grant execute on function public.%s to service_role', f);
  end loop;
  foreach f in array array['xml_pastas_portal()', 'xml_pastas_monitor_portal()', 'xml_pasta_nomear(uuid, text, text, text, text, boolean)', 'xml_monitor_pedir(uuid, text, text, date)',
    'xml_monitor_entrega(uuid, text, text)', 'xml_monitor_pendencias_portal()', 'xml_conferencias_portal()'] loop
    execute format('revoke all on function public.%s from public, anon, authenticated, service_role', f);
    execute format('grant execute on function public.%s to authenticated', f);
  end loop;
end $$;

notify pgrst, 'reload schema';
commit;

-- Spec 03, 7c-e: abre a rota dos monitores. Não liga nenhuma: cada escritório continua sendo ligado um a um.
-- Só depois do robô que conhece as três rotas e do portal com as telas (ver web/IMPLANTACAO.md).
begin;

do $$ begin
  if to_regprocedure('public.xml_monitor_entrega(uuid,text,text)') is null then
    raise exception 'Rode antes a migração 20261231160000_monitores_portal.sql.';
  end if;
end $$;

create or replace function public.xml_monitor_na_pasta() returns boolean language sql immutable set search_path = pg_catalog, pg_temp as $$ select true $$;
revoke all on function public.xml_monitor_na_pasta() from public, anon, authenticated, service_role;

-- A linha única "monitores" vira uma por monitor ativo.
create or replace function public.xml_rotas_faltando() returns table (org_id uuid, nome text, rota text, situacao text)
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  with ligados as (
    select m.org_id, 'nfe_recebidas' as rota from public.xml_nfe_monitor m where m.ativo
    union select m.org_id, 'nfe_emitidas' from public.xml_nfe_emit_monitor m where m.ativo
    union select m.org_id, 'nfce_monitor' from public.xml_nfce_monitor m where m.ativo
    union select e.org_id, 'nfse_nacional' from public.xml_nfse_empresas e),
  precisa as (  -- as outras dependem da do ATF
    select l.org_id, l.rota from ligados l union select l.org_id, 'sefaz_pb' from ligados l union select e.org_id, 'sefaz_pb' from public.xml_empresas e)
  select o.id, o.nome, p.rota, coalesce(nullif(o.drive_rotas->>p.rota, ''), 'antiga')
    from public.organizacoes o join precisa p on p.org_id = o.id
   where o.ativo and coalesce(o.drive_rotas->>p.rota, '') <> 'nova'
   order by o.nome, o.id, array_position(array['sefaz_pb', 'nfse_nacional', 'nfe_recebidas', 'nfe_emitidas', 'nfce_monitor'], p.rota);
$$;
revoke all on function public.xml_rotas_faltando() from public, anon, authenticated, service_role;
grant execute on function public.xml_rotas_faltando() to service_role;

notify pgrst, 'reload schema';
commit;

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

-- "Reconsultar" (NFC-e e NF-e emitidas): o pedido fechava mesmo quando a SEFAZ não respondia sobre alguma nota, e o cancelamento dela deixava de ser
-- visto. O robô novo mantém o pedido aberto só para essas notas; aqui ele termina na terceira consulta completa sem resposta, como a busca de nota
-- (PO-78-47), para a tela não ficar presa em "reconsulta pedida". Vale com o robô antigo, que fecha o pedido sozinho.
begin;
set local lock_timeout = '5s';

alter table public.xml_nfce_monitor add column if not exists reconsulta_sem_resposta smallint not null default 0;      -- consultas completas do pedido aberto
alter table public.xml_nfe_emit_monitor add column if not exists reconsulta_sem_resposta smallint not null default 0;

create or replace function public.xml_monitor_reconsulta_limite() returns trigger
language plpgsql set search_path = pg_catalog, pg_temp as $$
begin
  if not new.reconsultar then
    new.reconsulta_sem_resposta := 0;
  elsif old.status = 'processando' and new.status = 'ok' and new.proxima_consulta >= now() + interval '50 minutes' then  -- antes disso, a mesma lista continua
    new.reconsulta_sem_resposta := old.reconsulta_sem_resposta + 1;
    if new.reconsulta_sem_resposta >= 3 then
      new.reconsultar := false;
      new.reconsulta_sem_resposta := 0;
    end if;
  end if;
  return new;
end $$;
revoke all on function public.xml_monitor_reconsulta_limite() from public, anon, authenticated, service_role;

drop trigger if exists xml_nfce_reconsulta_limite on public.xml_nfce_monitor;
create trigger xml_nfce_reconsulta_limite before update on public.xml_nfce_monitor
  for each row when (old.reconsultar or new.reconsultar) execute function public.xml_monitor_reconsulta_limite();
drop trigger if exists xml_nfe_emit_reconsulta_limite on public.xml_nfe_emit_monitor;
create trigger xml_nfe_emit_reconsulta_limite before update on public.xml_nfe_emit_monitor
  for each row when (old.reconsultar or new.reconsultar) execute function public.xml_monitor_reconsulta_limite();

notify pgrst, 'reload schema';
commit;
