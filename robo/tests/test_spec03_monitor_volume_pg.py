"""Spec 03, etapa 7c-c: o que o robô pergunta ao banco a cada 5 minutos precisa caber num escritório grande. Dados fictícios."""
from __future__ import annotations

import json
import time

import pytest

from test_spec03_monitor_recebidas_pg import A, Monitor, amb, lab, pg, pytestmark  # noqa: F401

EMPRESAS, MESES, NOTAS = 600, 6, 20
TETO = 3.0  # segundos. O Supabase corta a consulta do robô em 8


@pytest.fixture
def grande(lab):  # noqa: F811
    """600 empresas, 6 meses, 20 notas por mês (72 mil), todas entregues. Uma em cada 100 empresas tem duas inscrições."""
    m = Monitor(lab)
    lab.sql(f"""set session_replication_role=replica;
      create temp table e as select g as n, lpad(g::text, 9, '0') as ie, lpad((700000 + g - (g % 100 = 0)::int)::text, 14, '0') as cnpj from generate_series(1, {EMPRESAS}) g;
      insert into xml_empresas(org_id, ie, cnpj, nome) select '{A}', ie, cnpj, 'E' || n from e;
      insert into xml_pastas_entrega(org_id, ie, codigo, apelido) select '{A}', ie, 'c' || n, 'E' || n from e;
      create temp table k as select e.*, to_date('202607', 'YYYYMM') + make_interval(months => z) as mes, i,
          '25' || to_char(to_date('202607', 'YYYYMM') + make_interval(months => z), 'YYMM') || '11222333000144' || '55001' || lpad((n * 1000 + i)::text, 9, '0') || lpad(z::text, 10, '0') as chave
        from e, generate_series(0, {MESES - 1}) z, generate_series(1, {NOTAS}) i;
      insert into xml_nfe_notas(org_id, chave, cnpj, situacao, numero, serie, valor, encontrada_em, pronta_em, completa)
        select '{A}', chave, cnpj, 'autorizada', '1', '1', 1, now(), now(), true from k;
      insert into xml_nfe_notas_empresas(org_id, chave, cnpj) select '{A}', chave, cnpj from k;
      insert into xml_pasta_meses(pasta_id, competencia, versao) select distinct p.id, k.mes::date, 1 from k join xml_pastas_entrega p on p.org_id = '{A}' and p.ie = k.ie;
      insert into xml_publicacoes(pasta_id, competencia, estado, subpasta, nome, servico, origem, caminho, solto, md5, tamanho, itens, texto, drive_id)
        select p.id, k.mes::date, 'publicada', '', k.chave || '.xml', 'mon_recebidas', repeat('a', 64), 'x', false, repeat('a', 32), 1,
               jsonb_build_array(jsonb_build_object('id', 'nota:' || k.chave, 'versao', 'v', 'situacao', '100')), null, k.chave
          from k join xml_pastas_entrega p on p.org_id = '{A}' and p.ie = k.ie;
      insert into xml_monitor_entregas(org_id, origem, cnpj, item, competencia, md5, destino)
        select '{A}', 'nfe_recebidas', cnpj, 'nota:' || chave, mes::date, repeat('a', 32), 'pasta' from k;
      set session_replication_role=origin; analyze""")
    return m


def medir(lab, funcao, **k):
    t = time.monotonic()
    r = lab.rpc(funcao, **k)
    return r, time.monotonic() - t


def test_as_perguntas_de_cada_passada_cabem_num_escritorio_grande(grande):
    lab = grande.lab  # noqa: F811
    meses, a = medir(lab, "xml_monitor_meses", p_org=A)
    assert len(meses) == (EMPRESAS - EMPRESAS // 100) * MESES
    retirar, b = medir(lab, "xml_monitor_retirar_meses", p_org=A)
    assert len(retirar) == MESES
    nada, c = medir(lab, "xml_monitor_retirar", p_org=A, p_mes="2026-09-01")
    lab.sql("set session_replication_role=replica; update xml_nfe_notas set situacao='cancelada' where substr(chave,3,4)='2609' and right(substr(chave,26,9),2)='07'")
    canceladas, d = medir(lab, "xml_monitor_retirar", p_org=A, p_mes="2026-09-01")
    tempos = {"meses": a, "retirar_meses": b, "retirar sem canceladas": c, "retirar com canceladas": d}
    assert (nada, len(canceladas)) == ([], EMPRESAS)
    assert max(tempos.values()) < TETO, json.dumps(tempos)
