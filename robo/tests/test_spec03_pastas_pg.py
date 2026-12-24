"""Spec 03, passo 2: disputa pela pasta do escritório em PostgreSQL real. Dados fictícios."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor

from test_spec02_entrega_e2e_pg import A, _coleta, amb, pg, pytestmark  # noqa: F401

PASTA = "00000000-0000-4000-8000-0000000000f1"


def _juntos(amb, comandos):  # noqa: F811
    with ThreadPoolExecutor(len(comandos)) as fila:
        return list(fila.map(amb.sql, comandos))


def _arquivo(n: int) -> dict:
    return {"nome": f"{n}.zip", "servico": "nfce", "origem": "a" * 64, "caminho": f"acervo/{n}.zip", "solto": False, "md5": "b" * 32,
            "tamanho": 1, "drive_id": f"drv-{n}", "itens": [{"id": "nota:1", "conteudo": "c"}]}


def test_so_um_publicador_e_uma_decisao_vencem_a_disputa(amb):  # noqa: F811
    amb.sql(f"""alter table organizacoes disable trigger xml_drive_rota_mudar;
        update organizacoes set drive_rotas='{{"sefaz_pb":"nova"}}' where id='{A}';
        alter table organizacoes enable trigger xml_drive_rota_mudar""")
    tarefa, _ = _coleta(amb)
    ie, mes = amb.sql("select ie || ' ' || competencia from xml_entregas limit 1").split()
    amb.sql(f"insert into xml_pastas_entrega(id,org_id,ie,codigo,apelido) values('{PASTA}','{A}','{ie}','7','Padaria São João')")

    reservas = [r for r in _juntos(amb, [f"select xml_publicador_reservar('{A}')"] * 8) if r]
    assert len(reservas) == 1
    decidir = [f"select xml_pasta_decidir('{A}','{reservas[0]}','{tarefa['id']}','{tarefa['tentativa_id']}','{PASTA}','{mes}',0,"
               f"'{json.dumps([_arquivo(n)])}')" for n in range(6)]
    assert sorted(_juntos(amb, decidir)) == ["f"] * 5 + ["t"]
    assert amb.sql("select count(*) from xml_publicacoes") == "1"
    pasta = json.loads(amb.sql(f"select xml_pasta_ler('{A}','{reservas[0]}','{ie}','{mes}')"))
    assert (pasta["nome"], pasta["versao"], len(pasta["arquivos"])) == ("7-Padaria São João", 1, 1)
