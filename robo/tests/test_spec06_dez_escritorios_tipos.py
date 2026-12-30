"""Spec 06, R67 ampliado: dez escritórios, duas competências, NF-e de saída e de entrada, NFC-e e CT-e, fila em pico (os 20
pedidos de uma vez, dois robôs reservando na mesma rodada) e queda do processo no meio da passada. Mesmo IE, CNPJ e código em todos.
Oráculo próprio: abre os bytes do Drive de mentira e confere cada chave uma vez, no escritório, mês e arquivo do tipo certos. Dados fictícios."""
from __future__ import annotations

import hashlib
from collections import Counter, defaultdict

import pytest

import arquivos
import robo_xml
from armazenamento import ContextoArmazenamento, abrir_empresa, pasta_da_competencia
from entrega_drive import assinatura
from test_spec02_entrega_e2e_pg import A, amb, pg, pytestmark  # noqa: F401
from test_spec06_dez_escritorios import CNPJ, IE, NOME, ORGS, OUTRO, R67, Queda, zipar
from util import cte, nfe

TRANSP = "55444333000122"
TIPOS = ["nfe_saida", "nfe_entrada", "nfce", "cte"]
ARQ = {"nfe_saida": "nfe_saida", "nfe_entrada": "nfe_entrada", "nfce": "nfce", "cte": "cte_rem"}


class R67b(R67):
    def __init__(self, amb, cai):
        super().__init__(amb, cai)
        amb.sql("update xml_empresas set tipos=array{}".format(TIPOS))
        self.tipo_de: dict[str, str] = {}

    def agendar_tudo(self):
        for o in ORGS:
            for meses_atras in (0, 1):
                self.amb.sql(f"""select xml_agendar_periodo('{o}'::uuid, null, (date_trunc('month', now()) - interval '{meses_atras} month')::date,
                  (date_trunc('month', now()) - interval '{meses_atras} month')::date, now(), 'sefaz', 'x',
                  (select jsonb_agg(jsonb_build_object('id', id, 'tipos', array{TIPOS})) from xml_empresas where org_id='{o}'), null)""")

    def _notas(self, tipo, o, mes):
        i, m = ORGS.index(o), int(mes[5:])
        n = lambda j: 1000 * i + 10 * m + j  # noqa: E731
        d = lambda j: f"{mes}-0{j + 1}"  # noqa: E731
        if tipo == "nfe_saida":
            return [nfe(CNPJ, OUTRO, n(j), data=d(j), valor=10.0 * (j + 1), ie_emit=IE) for j in range(3)]
        if tipo == "nfe_entrada":
            return [nfe(OUTRO, CNPJ, n(j), data=d(j), valor=11.0 * (j + 1), ie_dest=IE) for j in range(2)]
        if tipo == "nfce":
            return [nfe(CNPJ, "", n(j), data=d(j), modelo="65", valor=5.0, ie_emit=IE) for j in range(2)]
        return [cte(TRANSP, OUTRO, n(j), data=d(j), cnpj_rem=CNPJ, ie_rem=IE) for j in range(2)]

    def coletar(self, t):
        o, mes = t["org_id"], t["data_inicio"][:7]
        ctx = ContextoArmazenamento("portal", o, "sefaz_pb", "ie", IE, "Padaria", "15", NOME[o])
        gravados, detalhes, total = {}, {}, 0
        with abrir_empresa(self.amb.raiz, ctx) as empresa:
            pasta = pasta_da_competencia(empresa, mes)
            for tipo in t["tipos"]:
                sub = ARQ[tipo]
                notas = self._notas(tipo, o, mes)
                for x in notas:
                    k = arquivos.ler_xml(x).chave
                    assert k not in self.esperado, "chave repetida no gerador"
                    self.esperado[k], self.tipo_de[k] = (o, mes), sub
                dados = zipar(notas)
                self.bytes_produzidos[hashlib.sha256(dados).hexdigest()] = dados
                arq = pasta / f"{arquivos.TIPOS[sub]} {mes}.zip"
                arq.write_bytes(dados)
                gravados[sub] = {arq.relative_to(self.amb.raiz).as_posix(): assinatura(arq)}
                detalhes[sub] = {"situacao": "concluido", "mensagem": "ok", "importacao_xml": {"x": 1}}
                total += len(notas)
            if "cte" in t["tipos"]:
                detalhes["cte_dest"] = {"situacao": "sem_movimento", "mensagem": "sem notas"}
        r = robo_xml.Resultado("concluido", "fim", total, detalhes, "", gravados=gravados, entrega=gravados)
        assert self.robo._finalizar(t, r)


def _oraculo(c):
    onde: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    entregues, estranhos, internos, pdfs = [], [], [], []
    for caminho, versoes in c.real.arvore().items():
        if len(versoes) != 1:
            estranhos.append(("repetido", caminho))
        dados = versoes[0]
        org = next((o for o in ORGS if caminho.startswith(R67.base(o) + "/")), None)
        if org is None:
            estranhos.append(("fora de escritório", caminho))
            continue
        resto = caminho[len(R67.base(org)) + 1:]
        if any(t in resto for t in ("_diagnostico", ".json", "Conferir", ".lock", ".v2-", "_cache")):
            internos.append(caminho)
        partes = resto.split("/")
        if resto.lower().endswith(".txt"):
            continue
        if len(partes) == 5 and partes[:2] == ["Empresas", "7-Padaria"] and partes[3] == "PDF CT-e" and partes[4].endswith(".pdf"):
            pdfs.append((org, partes[2], partes[4][:-4]))
            continue
        if not (len(partes) == 4 and partes[:2] == ["Empresas", "7-Padaria"] and partes[3].endswith(".zip")):
            estranhos.append(("inesperado", caminho))
            continue
        mmaaaa = partes[2]
        mes = f"{mmaaaa[2:]}-{mmaaaa[:2]}"
        tipo = next((k for k, v in arquivos.TIPOS.items() if partes[3].startswith(v + " ")), "?")
        entregues.append(dados)
        for _, x in arquivos.extrair(dados, partes[3]):
            onde[arquivos.ler_xml(x).chave].append((org, mes, tipo))
    return onde, entregues, estranhos, internos, pdfs


@pytest.mark.parametrize("cai", [0, 1, 13, 41], ids=["controle", "queda-no-1", "queda-no-13", "queda-no-41"])
def test_quatro_tipos_fila_em_pico(amb, cai):  # noqa: F811
    c = R67b(amb, cai)
    c.agendar_tudo()
    assert amb.sql("select count(*) from xml_tarefas where status='pendente'") == "20"
    quedas, rodadas = 0, 0
    while True:
        rodadas += 1
        assert rodadas < 80, "não terminou"
        lotes = [json.loads(amb.sql(f"select coalesce(json_agg(r), '[]')::text from xml_atf_reservar_lote('{r}', '', 15) r"))
                 for r in ("r1", "r2")]
        ids = [t["id"] for lote in lotes for t in lote]
        assert len(ids) == len(set(ids)), "o mesmo pedido em dois robôs"
        assert all(len({t["org_id"] for t in lote}) <= 1 for lote in lotes), "lote com dois escritórios"
        for lote in lotes:
            for t in lote:
                c.coletar(t)
        try:
            c.passada()
        except Queda:
            quedas += 1
            c.reiniciar()
        if not any(lotes) and amb.sql("select count(*) from xml_tarefas where status <> 'concluido'") == "0":
            c.passada()
            break
    estados = amb.sql("select string_agg(status || '=' || n, ',' order by status) from (select status, count(*) n from xml_tarefas group by 1) s")
    onde, entregues, estranhos, internos, pdfs = _oraculo(c)
    print(f"\ncai={cai} quedas={quedas} rodadas={rodadas} estados={estados} arquivos={len(entregues)} pdfs={len(pdfs)} "
          f"chaves={len(onde)}/{len(c.esperado)} por tipo={Counter(c.tipo_de.values())}")
    assert quedas == (1 if cai else 0)
    assert estados == "concluido=20", estados
    assert not internos and not estranhos, (internos[:5], estranhos[:5])
    assert len(c.esperado) == 20 * (3 + 2 + 2 + 2)
    erradas = {k: v for k, v in onde.items() if v != [(*c.esperado[k], c.tipo_de[k])]} if set(onde) <= set(c.esperado) else "chave estranha"
    faltam = sorted(set(c.esperado) - set(onde))
    assert not erradas and not faltam, (erradas, faltam[:5])
    assert Counter(hashlib.sha256(d).hexdigest() for d in entregues) == Counter(set(c.bytes_produzidos)), "bytes diferentes do coletado"
    ctes = {(o, f"{m[5:]}{m[:4]}", k) for k, (o, m) in c.esperado.items() if c.tipo_de[k] == "cte_rem"}
    assert not pdfs or set(pdfs) == ctes, "PDF de CT-e fora do lugar"
    assert not amb.drive.exists(), "nada pela entrega antiga"


import json  # noqa: E402
