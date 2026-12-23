-- R65. Um aviso por tarefa e serviço, mesmo que o robô renove o mesmo resultado.
begin;
create table if not exists public.xml_avisos_pdf_suporte (
  tarefa uuid not null,
  agendamento uuid not null,
  servico text not null,
  criado_em timestamptz not null default now(),
  lote uuid,
  reservado_ate timestamptz,
  enviado_em timestamptz,
  primary key(tarefa,servico)
);
alter table public.xml_avisos_pdf_suporte enable row level security;
revoke all on public.xml_avisos_pdf_suporte from public,anon,authenticated;
grant select,update on public.xml_avisos_pdf_suporte to service_role;

create or replace function public.xml_registrar_pdf_refeito() returns trigger
language plpgsql security definer set search_path = pg_catalog, pg_temp as $$
begin
  if new.status <> 'cancelado' and jsonb_typeof(new.detalhes)='object' then
    insert into public.xml_avisos_pdf_suporte(tarefa,agendamento,servico)
      select new.id,new.agendamento_id,d.key from jsonb_each(new.detalhes) d
       where d.key in ('cte_rem','cte_dest','nfe_entrada','nfe_saida')
         and jsonb_typeof(d.value #> '{pdf,refeitos}')='array'
         and d.value #> '{pdf,refeitos}' <> '[]'::jsonb
      on conflict do nothing;
  end if;
  return new;
end $$;
revoke all on function public.xml_registrar_pdf_refeito() from public,anon,authenticated;
drop trigger if exists xml_pdf_refeito on public.xml_tarefas;
create trigger xml_pdf_refeito after insert or update of detalhes on public.xml_tarefas
 for each row execute function public.xml_registrar_pdf_refeito();

create or replace function public.xml_reservar_avisos_pdf(p_lote uuid)
returns table(agendamento uuid, servico text)
language sql security invoker set search_path = pg_catalog, pg_temp as $$
  with fila as (
    select a.tarefa,a.servico from public.xml_avisos_pdf_suporte a
     where a.enviado_em is null and (a.reservado_ate is null or a.reservado_ate <= now())
       and p_lote is not null
     order by a.criado_em,a.tarefa,a.servico limit 100 for update skip locked
  )
  update public.xml_avisos_pdf_suporte a set lote=p_lote,reservado_ate=now()+interval '5 minutes'
   from fila f where a.tarefa=f.tarefa and a.servico=f.servico
   returning a.agendamento,a.servico
$$;
revoke all on function public.xml_reservar_avisos_pdf(uuid) from public,anon,authenticated;
grant execute on function public.xml_reservar_avisos_pdf(uuid) to service_role;
commit;
