-- Spec 04, item 8 (E10): o que o banco sabe de cada mês da pasta do ATF, para a lista de limpeza de 60 dias (robo/limpeza.py). Só leitura:
-- nada aqui apaga nem autoriza apagar.
begin;
set local lock_timeout = '5s';

create or replace function public.xml_limpeza_situacao(p_org uuid) returns jsonb
language sql stable security definer set search_path = pg_catalog, pg_temp as $$
  select jsonb_build_object('ativo', o.ativo, 'rota', coalesce(o.drive_rotas->>'sefaz_pb', ''),
    'meses', coalesce((select jsonb_object_agg(p.ie || '|' || to_char(m.competencia, 'YYYY-MM'), jsonb_build_object(
        'publicado', m.versao > 0,
        'pela_metade', exists (select 1 from public.xml_publicacoes a where a.pasta_id = p.id and a.competencia = m.competencia and a.estado in ('criar', 'retirar')),
        -- mesmo resolvida: a versão que não vale só existe no servidor
        'conferencia', exists (select 1 from public.xml_pasta_conferencias c where c.pasta_id = p.id and c.competencia = m.competencia),
        'arquivos', coalesce((select jsonb_agg(jsonb_build_object('caminho', a.caminho, 'origem', a.origem, 'solto', a.solto, 'md5', a.md5,
            'drive_id', a.drive_id, 'publicada_em', a.publicada_em, 'aviso', a.texto is not null) order by a.ordem)
          from public.xml_publicacoes a where a.pasta_id = p.id and a.competencia = m.competencia and a.estado = 'publicada'), '[]'::jsonb)))
      from public.xml_pastas_entrega p join public.xml_pasta_meses m on m.pasta_id = p.id where p.org_id = o.id and extract(day from m.competencia) = 1), '{}'::jsonb),
    'abertos', coalesce((select jsonb_agg(distinct t.ie || '|' || to_char(a.data_inicio, 'YYYY-MM')) from public.xml_tarefas t join public.xml_agendamentos a on a.id = t.agendamento_id
      where t.org_id = o.id and a.origem <> 'nfse' and t.status in ('pendente', 'processando', 'entregando')), '[]'::jsonb),
    'entregas', coalesce((select jsonb_object_agg(e.caminho || '|' || e.md5, jsonb_build_array(e.estado, e.confirmada_em, e.motivo))
      from public.xml_entregas e where e.org_id = o.id), '{}'::jsonb))
    from public.organizacoes o where o.id = p_org;
$$;
revoke all on function public.xml_limpeza_situacao(uuid) from public, anon, authenticated, service_role;
grant execute on function public.xml_limpeza_situacao(uuid) to service_role;

notify pgrst, 'reload schema';
commit;
