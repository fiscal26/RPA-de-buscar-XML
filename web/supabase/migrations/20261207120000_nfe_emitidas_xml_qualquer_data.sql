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

notify pgrst, 'reload schema';
