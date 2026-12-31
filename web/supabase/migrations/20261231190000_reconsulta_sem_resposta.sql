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
