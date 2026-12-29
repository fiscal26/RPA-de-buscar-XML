-- Spec 04: por que a entrega está parada e desde quando. O sino e o e-mail da LotiVisse leem daqui.
-- Rodar antes de atualizar o robô. O robô antigo continua valendo: ele chama xml_entrega_anotar, que não muda, e não informa o motivo.
begin;
set local lock_timeout = '5s';

alter table public.xml_tarefas add column if not exists entrega_falha text;
alter table public.xml_tarefas add column if not exists entrega_falha_desde timestamptz;
alter table public.xml_tarefas add column if not exists entrega_tentar_em timestamptz; -- última vez que alguém pediu para tentar agora
alter table public.xml_tarefas drop constraint if exists xml_tarefas_entrega_falha_check;
alter table public.xml_tarefas add constraint xml_tarefas_entrega_falha_check check (entrega_falha in ('sem_destino', 'sem_espaco', 'sem_autorizacao',
  'drive_fora', 'destino_mudou', 'conflito', 'arquivo_perdido', 'sem_pasta', 'codigo_nfse', 'inesperada'));
create index if not exists xml_tarefas_entrega_falha_idx on public.xml_tarefas (org_id) where entrega_falha is not null;

-- Entregue, cancelada, suspensa ou de volta à coleta: a falha acaba com a entrega, por onde quer que ela saia.
create or replace function public.xml_entrega_falha_encerrar() returns trigger language plpgsql set search_path = pg_catalog, pg_temp as $$
begin
  new.entrega_falha := null;
  new.entrega_falha_desde := null;
  return new;
end $$;
drop trigger if exists xml_entrega_falha_encerrar on public.xml_tarefas;
create trigger xml_entrega_falha_encerrar before update of status on public.xml_tarefas
  for each row when (old.status = 'entregando' and new.status <> 'entregando') execute function public.xml_entrega_falha_encerrar();

-- xml_entrega_anotar com o motivo. p_codigo: um dos acima; vazio encerra a falha (entrega em pausa); nulo não mexe nela (pasta ocupada).
create or replace function public.xml_entrega_anotar_falha(p_tarefa uuid, p_tentativa uuid, p_mensagem text, p_codigo text, p_caminho text default null)
returns boolean language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
declare v_falha text := nullif(p_codigo, '');
begin
  if not public.xml_entrega_anotar(p_tarefa, p_tentativa, p_mensagem, p_caminho) then return false; end if;
  if p_codigo is not null then
    update public.xml_tarefas t set entrega_falha = v_falha, entrega_falha_desde = case when v_falha is not null then clock_timestamp() end
     where t.id = p_tarefa and t.status = 'entregando' and t.entrega_falha is distinct from v_falha;
  end if;
  return true;
end $$;

-- "Tentar agora": o robô lê a hora e zera a espera destes pedidos, sem coletar de novo. Uma vez por minuto. Devolve quantas empresas voltam a ser
-- tentadas. Arquivo perdido e pasta sem nome ficam de fora: tentar de novo não resolve.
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
   where t.agendamento_id = p_agendamento and t.status = 'entregando' and t.entrega_falha not in ('arquivo_perdido', 'sem_pasta', 'codigo_nfse')
     and coalesce(t.entrega_tentar_em, '-infinity') < clock_timestamp() - interval '1 minute';
  get diagnostics v_n = row_count;
  return v_n;
end $$;

revoke all on function public.xml_entrega_tentar_agora(uuid) from public, anon, authenticated, service_role;
grant execute on function public.xml_entrega_tentar_agora(uuid) to authenticated;
revoke all on function public.xml_entrega_anotar_falha(uuid, uuid, text, text, text), public.xml_entrega_falha_encerrar() from public, anon, authenticated, service_role;
grant execute on function public.xml_entrega_anotar_falha(uuid, uuid, text, text, text) to service_role;

notify pgrst, 'reload schema';
commit;
