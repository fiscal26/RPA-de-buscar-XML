-- Suspender o escritório cancela a coleta, mas preserva a entrega já registrada.
-- Não usar xml_pedido_cancelar aqui: ele também cancela as entregas.
begin;
create or replace function public.xml_suspender_coletas() returns trigger
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  update public.xml_tarefas
     set status = 'cancelado', concluido_em = now(),
         mensagem = 'Coleta cancelada pela suspensão do escritório. Para continuar, faça um novo pedido.',
         parada_tentativa = case when status = 'processando' then tentativa_id end,
         parada_ate = case when status = 'processando' then reserva_ate end,
         tentativa_id = null, reserva_ate = null, tentar_novamente_em = null
   where org_id = new.id and status in ('pendente', 'processando');
  return new;
end $$;
revoke all on function public.xml_suspender_coletas() from public, anon, authenticated;
drop trigger if exists xml_suspender_coletas on public.organizacoes;
create trigger xml_suspender_coletas after update of ativo on public.organizacoes
  for each row when (old.ativo and not new.ativo) execute function public.xml_suspender_coletas();

-- O pedido concorrente deve entrar antes da suspensão ou ser recusado, inclusive às 22h.
create or replace function public.xml_conferir_fila_ativa() returns trigger
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  perform 1 from public.organizacoes where id=new.org_id and ativo for share;
  if not found then raise exception 'Escritório inativo'; end if;
  return new;
end $$;
revoke all on function public.xml_conferir_fila_ativa() from public, anon, authenticated;
drop trigger if exists xml_conferir_fila_ativa on public.xml_tarefas;
create trigger xml_conferir_fila_ativa before insert on public.xml_tarefas
  for each row when (new.status in ('pendente','processando')) execute function public.xml_conferir_fila_ativa();

commit;
