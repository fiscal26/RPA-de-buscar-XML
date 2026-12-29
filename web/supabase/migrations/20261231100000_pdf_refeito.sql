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
