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
