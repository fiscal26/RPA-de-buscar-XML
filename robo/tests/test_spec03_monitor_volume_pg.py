"""Spec 03, etapa 7c-c: o que o robô pergunta ao banco a cada 5 minutos precisa caber num escritório grande. Dados fictícios."""
from __future__ import annotations

import json
import time
from collections import Counter

import pytest

from test_spec03_monitor_recebidas_pg import A, CNPJ, IE, Monitor, amb, ch, lab, pg, pytestmark, rec  # noqa: F401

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


def test_as_telas_cabem_num_escritorio_grande(grande):
    lab = grande.lab  # noqa: F811
    lab.sql(f"""set session_replication_role=replica;
      update organizacoes set drive_rotas = '{{"sefaz_pb":"nova","nfe_recebidas":"nova","nfce_monitor":"nova"}}' where id='{A}';
      insert into xml_nfe_monitor(org_id, cnpj, nome) select '{A}', cnpj, max(nome) from xml_empresas where org_id='{A}' and cnpj <> '' group by cnpj;
      insert into xml_nfce_monitor(org_id, cnpj, nome, codigo) select '{A}', lpad((800000 + g)::text, 14, '0'), 'RN ' || g, g::text from generate_series(1, {EMPRESAS}) g;
      insert into xml_monitor_pendencias(org_id, origem, cnpj, competencia, motivo, quantidade, exemplos)
        select '{A}', 'nfce_monitor', cnpj, m, 'monitor_inscricao', 20, array_fill(repeat('1', 44), array[20]) from xml_nfce_monitor, unnest(array['2026-08-01','2026-09-01']::date[]) m;
      insert into xml_monitor_pedidos(org_id, origem, cnpj, competencia) select '{A}', 'nfe_recebidas', cnpj, '2026-09-01' from xml_nfe_monitor;
      insert into auth.users(id) values ('00000000-0000-4000-8000-0000000000aa') on conflict do nothing;
      insert into perfis(id, org_id, papel, nome, email, ativo) values ('00000000-0000-4000-8000-0000000000aa', null, 'admin', 'Adm', 'adm@ficticio.test', true) on conflict (id) do update set papel='admin', org_id=null, ativo=true;
      set session_replication_role=origin; analyze""")
    tempos = {}
    for funcao in ("xml_pastas_portal()", "xml_pastas_monitor_portal()", "xml_monitor_pendencias_portal()", f"xml_monitor_entrega('{A}', 'nfe_recebidas', '00000000700001')"):
        t = time.monotonic()
        n = int(lab.sql(f"set t.uid='00000000-0000-4000-8000-0000000000aa'; select count(*) from {funcao}").splitlines()[-1])
        tempos[funcao] = time.monotonic() - t
        assert n >= (1 if "entrega" in funcao else EMPRESAS), funcao
    meses, tempos["meses com pedidos"] = medir(lab, "xml_monitor_meses", p_org=A)
    assert sum(1 for x in meses if x["pedido"]) == EMPRESAS - EMPRESAS // 100 + 1  # e a padaria
    assert max(tempos.values()) < TETO, json.dumps(tempos)


def test_entregar_este_mes_com_3000_arquivos_movidos_confere_cada_um_uma_vez(lab, monkeypatch):  # noqa: F811
    m, n = Monitor(lab), 3000
    m.salvar(rec(1))
    m.passar()
    drive = lab.real
    pasta = drive.f[drive.achar(f"{ch(1)}.xml")]["pai"]
    lab.sql(f"""set session_replication_role=replica;
      insert into xml_publicacoes(pasta_id, competencia, estado, publicada_em, subpasta, nome, servico, origem, caminho, solto, md5, tamanho, itens, texto, drive_id)
        select p.id, '2026-09-01', 'publicada', now() - interval '1 day', '', x.chave || '.xml', 'mon_recebidas', repeat('a', 64), 'x', false, repeat('a', 32), 1,
               jsonb_build_array(jsonb_build_object('id', 'nota:' || x.chave, 'versao', 'v', 'situacao', '100', 'recebido_em', '', 'qualidade', 2, 'conteudo', 'c')), null, 'mv' || g
          from xml_pastas_entrega p, generate_series(1, {n}) g, lateral (select '25260999888777000166550020' || lpad(g::text, 8, '0') || '1000000000' as chave) x where p.org_id='{A}' and p.ie='{IE}'""")
    for g in range(1, n + 1):
        drive.f[f"mv{g}"] = {"nome": f"{g}.xml", "pai": drive.f[pasta]["pai"], "dados": b"", "pasta": False, "lixeira": False}
    vistos, ver = Counter(), drive.ver
    monkeypatch.setattr(drive, "ver", lambda id_: vistos.update([id_]) or ver(id_))
    lab.sql(f"insert into xml_monitor_pedidos(org_id,origem,cnpj,competencia) values('{A}','nfe_recebidas','{CNPJ}','2026-09-01')")
    t = time.monotonic()
    m.passar()
    gasto = time.monotonic() - t
    assert lab.sql("select desfecho || entregues from xml_monitor_pedidos") == "atendido0", gasto
    assert {vistos[f"mv{g}"] for g in range(1, n + 1)} == {1} and gasto < 40, gasto
