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
