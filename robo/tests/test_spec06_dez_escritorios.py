"""Spec 06, R67 em laboratório: dez escritórios, duas competências cada, da fila (banco real, PostgreSQL) à pasta nova
(Drive de mentira), pela coleta e entrega reais do robô, com o processo morto no meio de uma passada. Todos os escritórios têm a MESMA
empresa (IE, CNPJ, código 7 e apelido Padaria). Oráculo próprio: abre os bytes do Drive e confere cada nota uma vez, no escritório e no
mês certos; conta estados no banco e bytes entregues. Dados fictícios."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from collections import Counter, defaultdict
from datetime import date

import pytest

import arquivos
import robo_xml
from armazenamento import ContextoArmazenamento, abrir_empresa, pasta_da_competencia
from drive_de_mentira import DriveDeMentira
from entrega_drive import EntregaDrive, assinatura
from publicador_pasta import PublicadorPasta
from test_spec02_entrega_e2e_pg import A, amb, pg, pytestmark  # noqa: F401
from util import nfe

IE, CNPJ, OUTRO = "160100003", "11222333000181", "99888777000166"
ORGS = [A] + [f"00000000-0000-4000-8000-0000000001{i:02d}" for i in range(1, 10)]
NOME = {o: f"Esc {i}" for i, o in enumerate(ORGS)}


class Queda(BaseException):
    pass


class DriveQueCai:
    """O Drive de mentira, com o processo morto logo DEPOIS da criação de número `cai` (o arquivo existe, a resposta se perdeu)."""

    def __init__(self, real: DriveDeMentira, cai: int):
        self.real, self.cai, self.criados = real, cai, 0

    def __getattr__(self, nome):
        alvo = getattr(self.real, nome)
        if nome != "criar":
            return alvo

        def criar(*a, **k):
            saida = alvo(*a, **k)
            if not k.get("e_pasta") and not (len(a) > 4 and a[4]):
                self.criados += 1
                if self.criados == self.cai:
                    raise Queda("robô morto depois de criar o arquivo")
            return saida
        return criar


def zipar(xmls):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for i, x in enumerate(xmls):
            z.writestr(zipfile.ZipInfo(f"{i}.xml"), x)
    return b.getvalue()


def _mes(meses_atras):
    d = date.today().replace(day=1)
    for _ in range(meses_atras):
        d = (d.replace(day=1) - __import__("datetime").timedelta(days=1)).replace(day=1)
    return f"{d:%Y-%m}"


class R67:
    def __init__(self, amb, cai):
        self.amb, self.real = amb, DriveDeMentira()
        sql = []
        for i, o in enumerate(ORGS):
            if o != A:
                sql.append(f"""insert into organizacoes(id,nome) values('{o}','{NOME[o]}');
                  insert into xml_acessos(org_id,login,senha_cifrada) values('{o}','login{i}','v1:x');
                  insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos)
                    select '{o}','{IE}','{CNPJ}','Emp',id,array['nfe_saida'] from xml_acessos where org_id='{o}';""")
            sql.append(f"insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('{o}','{IE}','7','Padaria');")
            self.real.pastas(self.base(o))
        amb.sql("\n".join(sql))
        amb.sql("update xml_empresas set ie='{IE}', cnpj='{CNPJ}'".format(IE=IE, CNPJ=CNPJ))
        for v in ("preparando", "nova"):
            amb.sql(f"""update organizacoes set drive_rotas='{{"sefaz_pb":"{v}"}}'""")
        self.drive = DriveQueCai(self.real, cai)
        self.reiniciar()
        self.esperado: dict[str, tuple[str, str]] = {}   # chave -> (org, competência)
        self.bytes_produzidos: dict[str, bytes] = {}      # sha -> bytes do ZIP coletado

    @staticmethod
    def base(o):
        return f"pasta/Arquivos por empresa v2/portal/org_{o}--{NOME[o]}"

    def reiniciar(self):
        """Processo novo: nada em memória sobrevive, só o disco e o banco."""
        self.amb.publicador = EntregaDrive(self.amb.raiz, "gdrive:pasta")
        self.amb.publicador.pasta = PublicadorPasta(self.amb.raiz, "gdrive:pasta", self.drive, self.amb.portal)
        self.robo = robo_xml.Robo.__new__(robo_xml.Robo)
        self.robo.portal, self.robo.entrega_drive, self.robo.em_curso, self.robo.tarefas_atuais = (
            self.amb.portal, self.amb.publicador, {}, [])

    def agendar_tudo(self):
        for o in ORGS:
            for meses_atras in (0, 1):
                self.amb.sql(f"""select xml_agendar_periodo('{o}'::uuid, null, (date_trunc('month', now()) - interval '{meses_atras} month')::date,
                  (date_trunc('month', now()) - interval '{meses_atras} month')::date, now(), 'sefaz', 'x',
                  (select jsonb_agg(jsonb_build_object('id', id, 'tipos', array['nfe_saida'])) from xml_empresas where org_id='{o}'), null)""")

    def coletar(self, t):
        o, mes = t["org_id"], t["data_inicio"][:7]
        i, m = ORGS.index(o), int(mes[5:])
        notas = [nfe(CNPJ, OUTRO, 1000 * i + 10 * m + j, data=f"{mes}-0{j + 1}", valor=10.0 * (j + 1)) for j in range(3)]
        for x in notas:
            self.esperado[arquivos.ler_xml(x).chave] = (o, mes)
        dados = zipar(notas)
        self.bytes_produzidos[hashlib.sha256(dados).hexdigest()] = dados
        ctx = ContextoArmazenamento("portal", o, "sefaz_pb", "ie", IE, "Padaria", "15", NOME[o])
        with abrir_empresa(self.amb.raiz, ctx) as empresa:
            pasta = pasta_da_competencia(empresa, mes)
            arq = pasta / f"NF-e Saida {mes}.zip"
            arq.write_bytes(dados)
            gravados = {"nfe_saida": {arq.relative_to(self.amb.raiz).as_posix(): assinatura(arq)}}
        detalhes = {"nfe_saida": {"situacao": "concluido", "mensagem": "ok", "importacao_xml": {"x": 1}}}
        r = robo_xml.Resultado("concluido", "fim", 3, detalhes, "", gravados=gravados, entrega=gravados)
        assert self.robo._finalizar(t, r)

    def passada(self):
        self.amb.publicador._espera.clear()
        self.amb.publicador.processar(self.amb.portal.atualizar_tarefa_reservada, motivo=self.amb.portal.motivo_recusa,
                                      banco=self.amb.portal)

    def reservar(self):
        return json.loads(self.amb.sql("select coalesce(json_agg(r), '[]')::text from xml_atf_reservar_lote('r1', '', 15) r"))


def _oraculo(c: R67):
    onde: dict[str, list[tuple[str, str]]] = defaultdict(list)
    entregues, estranhos, internos = [], [], []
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
        if not (len(partes) == 4 and partes[:2] == ["Empresas", "7-Padaria"] and partes[3].endswith(".zip")):
            if not resto.lower().endswith(".txt"):  # aviso da pasta: conferido nos testes do produtor
                estranhos.append(("inesperado", caminho))
            continue
        mmaaaa = partes[2]
        mes = f"{mmaaaa[2:]}-{mmaaaa[:2]}"
        entregues.append(dados)
        for nome, x in arquivos.extrair(dados, partes[3]):
            info = arquivos.ler_xml(x)
            onde[info.chave].append((org, mes))
    return onde, entregues, estranhos, internos


@pytest.mark.parametrize("cai", [0, 1, 7, 20], ids=["controle", "queda-no-1", "queda-no-7", "queda-no-20"])
def test_dez_escritorios_duas_competencias_com_queda(amb, cai):  # noqa: F811
    c = R67(amb, cai)
    c.agendar_tudo()
    assert amb.sql("select count(*) from xml_tarefas where status='pendente'") == "20"
    quedas, rodadas = 0, 0
    while True:
        rodadas += 1
        assert rodadas < 60, "não terminou"
        lote = c.reservar()
        for t in lote:
            c.coletar(t)
        try:
            c.passada()
        except Queda:
            quedas += 1
            c.reiniciar()
        if not lote and amb.sql("select count(*) from xml_tarefas where status <> 'concluido'") == "0":
            c.passada()  # uma passada a mais não muda nada
            break
    estados = amb.sql("select string_agg(status || '=' || n, ',' order by status) from (select status, count(*) n from xml_tarefas group by 1) s")
    onde, entregues, estranhos, internos = _oraculo(c)
    print(f"\ncai={cai} quedas={quedas} rodadas={rodadas} estados={estados} arquivos={len(entregues)} "
          f"bytes={sum(map(len, entregues))}/{sum(map(len, c.bytes_produzidos.values()))} chaves={len(onde)}/{len(c.esperado)}")
    assert quedas == (1 if cai else 0)
    assert estados == "concluido=20", estados
    assert not internos and not estranhos, (internos, estranhos)
    assert len(c.esperado) == 60
    erradas = {k: v for k, v in onde.items() if v != [c.esperado.get(k)]}
    faltam = sorted(set(c.esperado) - set(onde))
    assert not erradas and not faltam, (erradas, faltam)
    assert Counter(hashlib.sha256(d).hexdigest() for d in entregues) == Counter(set(c.bytes_produzidos)), "bytes diferentes do coletado"
    assert not amb.drive.exists(), "nada pela entrega antiga"
    assert not list(amb.publicador.fila.glob("*.json")) and not list(amb.publicador.registradas.glob("*.json"))
