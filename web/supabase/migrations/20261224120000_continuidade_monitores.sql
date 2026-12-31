-- Spec 05. Mesma assinatura e privilégios das reservas. Uma oferta não equivale a download.
-- O documento continua elegível até que a conclusão confirme o resultado.
alter table public.xml_nfce_notas add column if not exists oferta_em timestamptz;
alter table public.xml_nfe_emit_notas add column if not exists oferta_em timestamptz;

create or replace function public.xml_nfce_pegar_monitor(p_robo text, p_max integer default 4)
returns table (id uuid, cnpj text, nome text, codigo text, uf text, cuf text, danfe boolean, reconsultar boolean,
               xml_referencia text, org_nome text, certificado_cnpj text, pfx_cifrado text, senha_cifrada text,
               series jsonb, conhecidos jsonb, documentos jsonb, situacao jsonb, org_id uuid, tentativa_id uuid)
language plpgsql security definer set search_path = public as $$
#variable_conflict use_column
declare
  v_ids uuid[];
begin
  update public.xml_nfce_monitor set status = 'fila', iniciado_em = null, robo = null, tentativa_id = null
   where status = 'processando'
     and (tentativa_id is null or iniciado_em is null or iniciado_em <= now() - interval '90 minutes');

  update public.xml_nfce_monitor m set status = 'certificado', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Sem certificado A1 vigente desta empresa ou da mesma raiz. Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8) and (c.validade is null or c.validade > now()));

  update public.xml_nfce_monitor m set status = 'referencia', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Informe uma NFC-e de cada série para o robô começar a busca.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfce_series s where s.monitor_id = m.id);

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfce_monitor m
     where m.ativo and m.status not in ('processando', 'certificado', 'referencia') and m.proxima_consulta <= now()
       and exists (select 1 from public.organizacoes o where o.id = m.org_id and o.ativo)
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfce_monitor set status = 'processando', iniciado_em = clock_timestamp(), robo = p_robo, tentativa_id = gen_random_uuid()
   where xml_nfce_monitor.id = any(v_ids);

  -- Selecionar antes de montar o JSON evita que as mesmas 200 falhas
  -- escondam o restante da fila. Cada empresa tem sua própria cota.
  update public.xml_nfce_notas a set oferta_em = x.iniciado_em
    from (select m.org_id, m.iniciado_em, fila.chave
            from public.xml_nfce_monitor m
            cross join lateral (
              select n.chave from public.xml_nfce_notas n
               where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada' and (n.reler or not n.pdf_sefaz or n.xml_importacao is null)
               order by n.oferta_em asc nulls first, n.reler desc, n.emissao asc nulls last, n.chave
               limit 30
            ) fila where m.id = any(v_ids)) x
   where a.org_id = x.org_id and a.chave = x.chave;

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.uf, m.cuf, m.danfe, m.reconsultar, m.xml_referencia, o.nome,
         c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('serie', s.serie, 'chave_referencia', s.chave_referencia,
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos, 'vagos_estado', s.vagos_estado,
                                     'mes_anterior', exists (select 1 from public.xml_nfce_notas h
                                       where h.org_id = m.org_id and h.cnpj = m.cnpj and h.serie = s.serie
                                         and h.numero <= substring(s.chave_referencia, 26, 9)::int
                                         and substring(h.chave, 3, 4) < substring(s.chave_referencia, 3, 4)))
                                     order by s.serie)
                     from public.xml_nfce_series s where s.monitor_id = m.id), '[]'::jsonb),
         -- números já encontrados, por série: não são procurados de novo
         coalesce((select jsonb_object_agg(k.serie, k.numeros) from (
                     select n.serie, jsonb_agg(n.numero order by n.numero) as numeros
                       from public.xml_nfce_notas n where n.org_id = m.org_id and n.cnpj = m.cnpj group by n.serie) k), '{}'::jsonb),
         -- notas autorizadas que ainda esperam o PDF da SEFAZ (ou que o cliente pediu para ler de novo)
         coalesce((select jsonb_agg(jsonb_build_object('chave', d.chave, 'numero', d.numero, 'serie', d.serie) order by d.reler desc, d.emissao desc)
                     from (select n.chave, n.numero, n.serie, n.reler, n.emissao from public.xml_nfce_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada'
                              and (n.reler or not n.pdf_sefaz or n.xml_importacao is null)
                            and n.oferta_em = m.iniciado_em) d), '[]'::jsonb),
         -- Descobertas ainda sem situação confirmada têm prioridade, independentemente da competência.
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima
                             from public.xml_nfce_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and coalesce(to_char(n.emissao at time zone 'America/Fortaleza', 'YYMM'), substring(n.chave, 3, 4))
                                             between to_char((now() at time zone 'America/Fortaleza') - interval '2 months', 'YYMM')
                                                 and to_char(now() at time zone 'America/Fortaleza', 'YYMM'))
                                            or (coalesce(n.autorizacao, n.emissao) >= now() - interval '48 hours'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours'))))
                            order by pendente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfce_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8) and (c.validade is null or c.validade > now())
       order by (c.validade is not null) desc, (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
end $$;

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
         mensagem = 'Sem certificado A1 vigente desta empresa ou da mesma raiz. Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8) and (c.validade is null or c.validade > now()));

  update public.xml_nfe_emit_monitor m set status = 'referencia', proxima_consulta = public.xml_nfe_proxima(m.org_id, m.ultima_consulta),
         mensagem = 'Falta nota de referência: informe a chave (ou o XML) de uma NF-e emitida de cada série.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfe_emit_series s where s.monitor_id = m.id and s.ativa);

  select array_agg(x.id) into v_ids from (
    select m.id from public.xml_nfe_emit_monitor m
     where m.ativo and m.status not in ('processando', 'certificado', 'referencia') and m.proxima_consulta <= now()
       and exists (select 1 from public.organizacoes o where o.id = m.org_id and o.ativo)
     order by m.proxima_consulta
     limit greatest(1, least(p_max, 20))
     for update of m skip locked) x;
  if v_ids is null then return; end if;

  update public.xml_nfe_emit_monitor set status = 'processando', iniciado_em = clock_timestamp(), robo = p_robo,
         tentativa_id = gen_random_uuid()
   where xml_nfe_emit_monitor.id = any(v_ids);

  -- Selecionar antes de montar o JSON evita que as mesmas 200 falhas
  -- escondam o restante da fila. Cada empresa tem sua própria cota.
  update public.xml_nfe_emit_notas a set oferta_em = x.iniciado_em
    from (select m.org_id, m.iniciado_em, fila.chave
            from public.xml_nfe_emit_monitor m
            cross join lateral (
              select n.chave from public.xml_nfe_emit_notas n
               where n.org_id = m.org_id and n.cnpj = m.cnpj and n.situacao = 'autorizada' and not n.arquivos
               order by n.oferta_em asc nulls first, (n.xml is not null) desc, n.emissao asc nulls last, n.chave
               limit 30
            ) fila where m.id = any(v_ids)) x
   where a.org_id = x.org_id and a.chave = x.chave;

  return query
  select m.id, m.cnpj, m.nome, m.codigo, m.uf, m.cuf, m.baixar_xml, m.reconsultar, o.nome,
         c.cnpj, c.pfx_cifrado, c.senha_cifrada,
         coalesce((select jsonb_agg(jsonb_build_object('serie', s.serie, 'chave_referencia', s.chave_referencia,
                                     'maior_numero', s.maior_numero, 'menor_consultado', s.menor_consultado, 'vagos', s.vagos, 'vagos_estado', s.vagos_estado,
                                     'mes_anterior', exists (select 1 from public.xml_nfe_emit_notas h
                                       where h.org_id = m.org_id and h.cnpj = m.cnpj and h.serie = s.serie
                                         and h.numero <= substring(s.chave_referencia, 26, 9)::int
                                         and substring(h.chave, 3, 4) < substring(s.chave_referencia, 3, 4)))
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
                            and n.oferta_em = m.iniciado_em) d), '[]'::jsonb),
         coalesce((select jsonb_agg(jsonb_build_object('chave', s.chave, 'numero', s.numero, 'serie', s.serie,
                                   'pendente', s.pendente) order by s.pendente desc, s.ultima asc nulls first, s.chave)
                     from (select n.chave, n.numero, n.serie, n.situacao = 'pendente' as pendente, n.situacao_em as ultima
                             from public.xml_nfe_emit_notas n
                            where n.org_id = m.org_id and n.cnpj = m.cnpj
                              and ((n.situacao = 'pendente' and (n.situacao_em is null or n.situacao_em < now() - interval '6 hours'))
                                   or (n.situacao = 'autorizada'
                                       and ((m.reconsultar and coalesce(to_char(n.emissao at time zone 'America/Fortaleza', 'YYMM'), substring(n.chave, 3, 4))
                                             between to_char((now() at time zone 'America/Fortaleza') - interval '2 months', 'YYMM')
                                                 and to_char(now() at time zone 'America/Fortaleza', 'YYMM'))
                                            or (coalesce(n.autorizacao, n.emissao) >= now() - interval '48 hours'
                                                and coalesce(n.situacao_em, n.encontrada_em) < now() - interval '6 hours'))))
                            order by pendente desc, ultima asc nulls first, n.chave limit 500) s), '[]'::jsonb),
         m.org_id, m.tentativa_id
    from public.xml_nfe_emit_monitor m
    join public.organizacoes o on o.id = m.org_id
    cross join lateral (
      select c.cnpj, c.pfx_cifrado, c.senha_cifrada from public.xml_nfse_certificados c
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8) and (c.validade is null or c.validade > now())
       order by (c.validade is not null) desc, (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
end $$;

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
         mensagem = 'Sem certificado A1 vigente desta empresa ou da mesma raiz. Envie em Certificados.'
   where m.ativo and m.status <> 'processando' and m.proxima_consulta <= now()
     and not exists (select 1 from public.xml_nfse_certificados c
                      where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8) and (c.validade is null or c.validade > now()));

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
       where c.org_id = m.org_id and length(c.cnpj) = 14 and left(c.cnpj, 8) = left(m.cnpj, 8) and (c.validade is null or c.validade > now())
       order by (c.validade is not null) desc, (c.cnpj = m.cnpj) desc, (substr(c.cnpj, 9, 4) = '0001') desc, c.atualizado_em desc
       limit 1) c
   where m.id = any(v_ids);
end $$;
