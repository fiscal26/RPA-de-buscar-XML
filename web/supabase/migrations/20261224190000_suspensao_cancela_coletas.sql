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
