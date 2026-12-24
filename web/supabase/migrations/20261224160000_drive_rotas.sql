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
