"""Spec 03, passo 3: o publicador da pasta do escritório contra o banco real e um Drive de mentira, com queda em cada
chamada ao banco e ao Drive, antes e depois do efeito. Dados fictícios."""
from __future__ import annotations

import copy
import hashlib
import io
import json
import zipfile
from collections import Counter

import pytest

import arquivos
import aviso_pasta
import publicador_pasta
import selecao
from armazenamento import ContextoArmazenamento, abrir_empresa, pasta_da_competencia
from drive_de_mentira import DriveDeMentira
from publicador_pasta import Pendente, PublicadorPasta
from test_spec02_entrega_e2e_pg import A, _coleta, _lit, _psql, amb, pg, pytestmark  # noqa: F401
from util import evento, nfe

CNPJ, OUTRO, IE, MES = "11222333000181", "99888777000166", "160100003", "2026-09"
BASE = f"RPA/Arquivos por empresa v2/portal/org_{A}--Contábil"
PASTA = f"{BASE}/Empresas/7-Padaria/092026"


class Queda(BaseException):
    """O processo morreu: nem os `finally` chegam ao banco."""


class Vigia:
    """Conta as chamadas ao banco e ao Drive e derruba o processo na de número `cai`, antes ou depois do efeito."""

    def __init__(self):
        self.n, self.cai, self.depois, self.morto, self.nomes = 0, 0, False, False, []

    def chamar(self, nome, funcao):
        if self.morto:
            raise Queda
        self.n += 1
        self.nomes.append(nome)
        fatal = self.n == self.cai
        if fatal and not self.depois:
            self.morto = True
            raise Queda
        saida = funcao()
        if fatal:
            self.morto = True
            raise Queda
        return saida


def fora_da_pasta(entregue):
    """Os caminhos do pedido que não foram inteiros para a pasta."""
    return sorted(caminho for caminho, a in entregue.items() if a["estado"] != "confirmada")


def vistas(item: str) -> str:
    """As versões que a pessoa vê na tela quando escolhe."""
    return f"array(select v->>'versao' from xml_pasta_conferencias c, jsonb_array_elements(c.versoes) v where c.item = '{item}')"


class Lab:
    def __init__(self, sock, banco, raiz, drive, tarefa):
        self.sock, self.banco, self.raiz, self.real, self.tarefa = sock, banco, raiz, drive, tarefa
        self.vigia, self.antes = Vigia(), {}
        lab = self

        class Drive:
            def __getattr__(self, nome):
                def chamar(*a, **k):
                    if acao := lab.antes.pop(nome, None):
                        acao()
                    return lab.vigia.chamar(nome, lambda: getattr(lab.real, nome)(*a, **k))
                return chamar
        self.robo = PublicadorPasta(raiz, "gdrive:RPA", Drive(), self)

    def sql(self, s):
        return _psql(self.sock, self.banco, s)

    def rpc(self, funcao, **k):
        if acao := self.antes.pop(funcao, None):
            acao()
        args = ", ".join(f"{n} => {_lit(v)}" for n, v in k.items())

        def consultar():
            texto = self.sql(f"select coalesce(json_agg(r), '[]') from public.{funcao}({args}) r" if funcao == "xml_pastas_pendentes"
                             else f"select coalesce(to_json(public.{funcao}({args}))::text, 'null')")
            return json.loads(texto or "null")
        return self.vigia.chamar(funcao, consultar)

    def pastas_pendentes(self):
        return self.rpc("xml_pastas_pendentes")

    def acervo(self, nome, dados, pasta=""):
        with abrir_empresa(self.raiz, ContextoArmazenamento("portal", A, "sefaz_pb", "ie", IE, "Padaria", "7", "Contábil")) as empresa:
            destino = pasta_da_competencia(empresa, MES) / pasta
        destino.mkdir(exist_ok=True)
        (destino / nome).write_bytes(dados)
        return destino / nome

    def pedido(self, *arqs, servico="nfe_saida"):
        saida = []
        for nome, dados in arqs:
            caminho = self.acervo(nome, dados)
            saida.append((servico, caminho.relative_to(self.raiz).as_posix(), hashlib.md5(dados).hexdigest()))
        return saida

    def entregar(self, *arqs, servico="nfe_saida"):
        return fora_da_pasta(self.robo.entregar(self.tarefa, MES, self.pedido(*arqs, servico=servico)))

    def visivel(self):
        """O que o escritório vê na competência: {nome: bytes}. Falha se houver dois arquivos com o mesmo nome. O aviso, que
        acompanha a pasta desde o passo 4, fica de fora: ele é conferido em test_spec03_documentos_pg.py."""
        arvore = {c.removeprefix(f"{PASTA}/"): d for c, d in self.real.arvore().items() if c.startswith(f"{PASTA}/")}
        assert all(len(d) == 1 for d in arvore.values()), "dois arquivos com o mesmo nome"
        return {c: d[0] for c, d in arvore.items() if c != aviso_pasta.NOME}

    def notas(self):
        return Counter(arquivos.ler_xml(x).chave[25:34].lstrip("0") for n, d in self.visivel().items()
                       for _, x in arquivos.extrair(d, n) if not arquivos.ler_xml(x).evento)

    def pendentes(self):
        return self.sql("select count(*) from xml_publicacoes where estado in ('criar','retirar')")

    def separados(self):
        return [p for p in (self.raiz / "_diagnostico" / "publicacao").rglob("*") if p.is_file()]


_n = [0]


@pytest.fixture
def lab(amb, pg):  # noqa: F811
    tarefa, _ = _coleta(amb)
    amb.sql(f"""alter table organizacoes disable trigger xml_drive_rota_mudar;
        update organizacoes set drive_rotas='{{"sefaz_pb":"nova"}}' where id='{A}';
        alter table organizacoes enable trigger xml_drive_rota_mudar;
        insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('{A}','{IE}','7','Padaria')""")
    drive = DriveDeMentira()
    drive.pastas(BASE)
    _n[0] += 1
    return Lab(pg, amb.sql("select current_database()"), amb.raiz, drive, tarefa)


def zipar(*xmls):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as z:
        for i, x in enumerate(xmls):
            z.writestr(zipfile.ZipInfo(f"{i}.xml"), x)
    return b.getvalue()


def nota(n, valor=100.0, status=""):
    x = nfe(CNPJ, OUTRO, n, valor=valor)
    return x.replace(b"<cStat>100", f"<cStat>{status}".encode()) if status else x


UM_DOIS = ("a.zip", zipar(nota(1), nota(2)))
TRES = ("b.zip", zipar(nota(3)))
TODAS = ("c.zip", zipar(nota(1), nota(2), nota(3)))
DUAS_E_NOVA_1 = ("d.zip", zipar(nota(1, status="101"), nfe(OUTRO, OUTRO, 50)))  # 1 cancelada e uma nota de fora: não sai inteiro


def test_entrega_troca_e_repeticao(lab):
    assert lab.entregar(UM_DOIS, TRES) == []
    assert lab.visivel() == {"a.zip": UM_DOIS[1], "b.zip": TRES[1]}
    ids = {lab.real.achar("a.zip"), lab.real.achar("b.zip")}
    assert lab.entregar(TODAS) == []
    assert (list(lab.visivel().values()), lab.notas()) == ([TODAS[1]], Counter("123"))
    assert lab.real.achar("a.zip") in ids, "a troca atualiza o arquivo que o escritório já conhece"
    antes = lab.vigia.nomes.count("criar")
    assert lab.entregar(TODAS) == [] and lab.vigia.nomes.count("criar") == antes
    assert (lab.pendentes(), lab.separados()) == ("0", [])


def test_nota_que_melhora_desfaz_o_zip_e_avisa_da_nota_de_fora(lab):
    lab.entregar(UM_DOIS)
    [aviso] = lab.entregar(DUAS_E_NOVA_1)
    assert aviso.endswith("d.zip")
    assert lab.notas() == Counter("12")
    assert all(n.endswith(".xml") for n in lab.visivel())
    assert any(b"<cStat>101" in d for d in lab.visivel().values())


def _mudancas(lab):
    return {"primeira entrega": ((), (UM_DOIS, TRES)), "troca e retirada": ((UM_DOIS, TRES), (TODAS,)),
            "zip desfeito": ((UM_DOIS, TRES), (DUAS_E_NOVA_1,))}


@pytest.mark.parametrize("depois", [False, True], ids=["antes", "depois"])
@pytest.mark.parametrize("caso", ["primeira entrega", "troca e retirada", "zip desfeito"])
def test_queda_em_qualquer_chamada_chega_ao_mesmo_resultado(lab, pg, caso, depois):  # noqa: F811
    inicio, mudanca = _mudancas(lab)[caso]
    if inicio:
        lab.entregar(*inicio)
    modelo, drive = lab.banco, lab.real

    def copia(nome):
        _psql(pg, "postgres", f"drop database if exists {nome}; create database {nome} template {modelo}")
        return Lab(pg, nome, lab.raiz, copy.deepcopy(drive), lab.tarefa)
    certo = copia(f"{modelo}_c")
    certo.entregar(*mudanca)
    esperado, total = certo.visivel(), certo.vigia.n
    assert total > 10
    for k in range(1, total + 1):
        x = copia(f"{modelo}_k")
        x.vigia.cai, x.vigia.depois = k, depois
        with pytest.raises(Queda):
            x.entregar(*mudanca)
        onde = f"{caso}, chamada {k} ({x.vigia.nomes[-1]})"
        assert {i for i in x.notas()} >= {i for i in lab.notas()}, f"nota sumiu no meio: {onde}"
        x.vigia = Vigia()
        x.sql("update xml_publicadores set ate = now() - interval '1 minute'")
        if k % 2:  # metade volta pela retomada do robô, sem o pedido
            x.robo.retomar()
            assert x.pendentes() == "0", onde
        x.entregar(*mudanca)
        assert x.visivel() == esperado, onde
        assert (x.pendentes(), x.separados()) == ("0", []), onde


def test_arquivo_que_o_escritorio_mexeu_nao_e_tocado(lab):
    lab.entregar(UM_DOIS, TRES)
    alterado, movido = lab.real.achar("a.zip"), lab.real.achar("b.zip")
    lab.real.f[alterado]["dados"] = b"planilha do escritorio"
    lab.real.f[movido]["pai"] = lab.real.pastas("RPA/Minhas coisas")
    lab.entregar(TODAS)
    assert lab.real.f[alterado]["dados"] == b"planilha do escritorio" and not lab.real.f[alterado]["lixeira"]
    assert lab.real.f[movido]["dados"] == TRES[1] and not lab.real.f[movido]["lixeira"]
    assert TODAS[1] in [d for ds in lab.real.arvore().values() for d in ds]
    assert sorted(lab.sql("select string_agg(motivo, ',') from xml_publicacoes where estado='retirada'").split(",")) == ["alterada", "movida"]


def test_o_que_foi_apagado_so_volta_quando_o_escritorio_pede_de_novo(lab):
    lab.entregar(UM_DOIS, TRES)
    lab.real.lixeira(lab.real.achar("a.zip"))
    lab.entregar(TRES)
    assert set(lab.visivel()) == {"b.zip"}, "o pedido não era deste arquivo"
    lab.entregar(UM_DOIS)
    assert lab.visivel() == {"a.zip": UM_DOIS[1], "b.zip": TRES[1]}
    del lab.real.f[lab.real.achar("b.zip")]  # apagado de vez
    lab.entregar(TRES)
    assert lab.notas() == Counter("123")


def test_pasta_apagada_e_refeita(lab):
    lab.entregar(UM_DOIS)
    lab.real.lixeira(next(i for i in lab.real.f if lab.real.caminho(i) == PASTA))
    lab.entregar(TRES)
    assert set(lab.visivel()) == {"b.zip"}
    lab.entregar(UM_DOIS)
    assert lab.notas() == Counter("123")


def test_apagado_enquanto_a_troca_acontece_entra_em_arquivo_novo(lab):
    lab.entregar(UM_DOIS)
    id_ = lab.real.achar("a.zip")
    lab.antes["xml_publicacao_autorizar"] = lambda: lab.real.lixeira(id_)
    lab.entregar(TODAS)
    assert lab.notas() == Counter("123") and lab.real.f[id_]["lixeira"]


def test_versoes_divergentes_esperam_a_escolha_e_o_recalculo_aplica(lab):
    lab.entregar(UM_DOIS)
    lab.entregar(("e.zip", zipar(nota(1, valor=999.0), nota(5))))
    assert lab.notas() == Counter("125") and lab.visivel()["a.zip"] == UM_DOIS[1]
    item, versoes = lab.sql("select item || ' ' || versoes::text from xml_pasta_conferencias").split(" ", 1)
    versoes = json.loads(versoes)
    assert [v["caminho"].rsplit("/", 1)[-1] for v in versoes] == ["a.zip", "e.zip"]
    lab.robo.retomar()
    assert "a.zip" in lab.visivel()
    pasta = lab.sql("select id from xml_pastas_entrega")
    assert lab.sql(f"select xml_pasta_escolher_versao('{pasta}','{MES}-01','{item}','{versoes[1]['versao']}', {vistas(item)})") == "t"
    lab.robo.retomar()
    assert lab.notas() == Counter("125") and any(b"999.00" in d for d in lab.visivel().values())
    assert lab.sql("select aplicada from xml_pasta_conferencias") == "t"
    chamadas = lab.vigia.n
    lab.robo.retomar()
    assert lab.vigia.n == chamadas + 1, "nada mais a refazer"


def test_escolha_da_versao_que_ja_esta_na_pasta_encerra_sem_mexer(lab):
    lab.entregar(UM_DOIS)
    lab.entregar(("e.zip", zipar(nota(1, valor=999.0))))
    item, versao = lab.sql("select item || ' ' || (versoes->0->>'versao') from xml_pasta_conferencias").split()
    lab.sql(f"select xml_pasta_escolher_versao((select id from xml_pastas_entrega),'{MES}-01','{item}','{versao}', {vistas(item)})")
    lab.robo.retomar()
    assert lab.visivel() == {"a.zip": UM_DOIS[1]}
    assert lab.sql("select aplicada from xml_pasta_conferencias") == "t"


def test_escolha_feita_durante_o_calculo_faz_calcular_de_novo(lab):
    lab.entregar(UM_DOIS)
    lab.entregar(("e.zip", zipar(nota(1, valor=999.0))))
    item, versao = lab.sql("select item || ' ' || (versoes->1->>'versao') from xml_pasta_conferencias").split()
    lab.antes["xml_pasta_decidir"] = lambda: lab.sql(
        f"select xml_pasta_escolher_versao((select id from xml_pastas_entrega),'{MES}-01','{item}','{versao}', {vistas(item)})")
    lab.entregar(TRES)
    assert lab.vigia.nomes.count("xml_pasta_decidir") == 4
    lab.robo.retomar()
    assert lab.notas() == Counter("123") and any(b"999.00" in d for d in lab.visivel().values())


def test_acervo_que_muda_no_meio_nao_prende_a_troca(lab):
    pedido = lab.pedido(UM_DOIS)

    def sumir():
        for arq in lab.raiz.rglob("a.zip"):
            arq.unlink()
    lab.antes["xml_pasta_drive"] = sumir  # logo depois da decisão
    lab.robo.entregar(lab.tarefa, MES, pedido)
    assert lab.visivel() == {"a.zip": UM_DOIS[1]} and lab.separados() == []
    # o ZIP que está na pasta já não existe no acervo: as notas dele saem do próprio arquivo publicado
    lab.entregar(DUAS_E_NOVA_1)
    assert lab.notas() == Counter("12")


def test_original_trocado_ou_ausente_no_acervo_nao_e_publicado(lab):
    [(servico, caminho, md5)] = lab.pedido(UM_DOIS)
    for estragar in (lambda: (lab.raiz / caminho).write_bytes(TRES[1]), lambda: (lab.raiz / caminho).unlink()):
        estragar()
        assert lab.robo.entregar(lab.tarefa, MES, [(servico, caminho, md5)]) == {caminho: {"estado": "ausente", "md5": [md5]}}
    de_outro = caminho.replace(A, "00000000-0000-4000-8000-0000000000a2")
    (lab.raiz / de_outro).parent.mkdir(parents=True)
    (lab.raiz / de_outro).write_bytes(UM_DOIS[1])
    with pytest.raises(Pendente, match="Fora da pasta"):
        lab.robo.entregar(lab.tarefa, MES, [(servico, de_outro, md5)])
    assert lab.visivel() == {}


def test_pasta_do_tipo_renomeada_no_acervo_e_reencontrada_pelo_conteudo(lab):
    origem = lab.acervo("a.zip", UM_DOIS[1], "NF-e Saida - R$ 1")
    lab.robo.entregar(lab.tarefa, MES, [("nfe_saida", origem.relative_to(lab.raiz).as_posix(), hashlib.md5(UM_DOIS[1]).hexdigest())])
    origem.parent.rename(origem.parent.with_name("NF-e Saida - R$ 2"))
    lab.entregar(DUAS_E_NOVA_1)
    assert lab.notas() == Counter("12") and "baixar" not in lab.vigia.nomes


def test_ilegivel_avisa_e_o_resto_do_pedido_segue(lab):
    [aviso] = lab.entregar(("ruim.zip", UM_DOIS[1][:-30]), TRES)
    assert aviso.endswith("ruim.zip") and lab.visivel() == {"b.zip": TRES[1]}


def test_evento_de_nota_recebida_segue_a_nota_que_ja_esta_na_pasta(lab):
    recebida = nfe(OUTRO, CNPJ, 9)
    cancelamento = ("ev.xml", evento(OUTRO, arquivos.ler_xml(recebida).chave))
    [aviso] = lab.entregar(cancelamento, servico="nfe_entrada")
    assert aviso.endswith("ev.xml") and lab.visivel() == {}
    lab.entregar(("r.xml", recebida), servico="nfe_entrada")
    assert lab.entregar(cancelamento, servico="nfe_entrada") == []
    assert set(lab.visivel()) == {"r.xml", "ev.xml"}


def test_arquivos_diferentes_com_o_mesmo_nome_convivem(lab):
    lab.entregar(("nf.zip", UM_DOIS[1]))
    lab.entregar(("NF.zip", TRES[1]))
    assert lab.visivel() == {"nf.zip": UM_DOIS[1], "NF (2).zip": TRES[1]}


def test_suspenso_cancelado_sem_pasta_ou_ocupado_nada_sai(lab):
    lab.sql("update xml_pastas_entrega set ie='160200008'")
    with pytest.raises(Pendente) as erro:
        lab.entregar(UM_DOIS)
    assert erro.value.motivo == "sem_pasta"
    lab.sql(f"update xml_pastas_entrega set ie='{IE}'")
    reserva = lab.rpc("xml_publicador_reservar", p_org=A)
    with pytest.raises(Pendente) as erro:
        lab.entregar(UM_DOIS)
    assert erro.value.motivo == "ocupado"
    lab.rpc("xml_publicador_soltar", p_org=A, p_reserva=reserva)
    lab.sql(f"update organizacoes set ativo=false where id='{A}'")
    with pytest.raises(Pendente):
        lab.entregar(UM_DOIS)
    lab.sql(f"update organizacoes set ativo=true where id='{A}'")
    lab.sql(f"update xml_tarefas set status='cancelado' where id='{lab.tarefa['id']}'")
    with pytest.raises(Pendente):
        lab.entregar(UM_DOIS)
    assert lab.visivel() == {}


def test_suspensao_no_meio_para_antes_do_proximo_arquivo_e_a_reativacao_termina(lab):
    lab.antes["criar"] = lambda: lab.sql(f"update organizacoes set ativo=false where id='{A}'")
    with pytest.raises(Pendente):
        lab.entregar(UM_DOIS, TRES)
    assert len(lab.visivel()) == 1
    lab.robo.retomar()
    assert len(lab.visivel()) == 1
    lab.sql(f"update organizacoes set ativo=true where id='{A}'")
    lab.sql("update xml_publicadores set ate = now() - interval '1 minute'")
    lab.robo.retomar()
    assert lab.notas() == Counter("123")


def test_resposta_da_criacao_perdida_nao_cria_outro(lab):
    real = lab.real.criar

    def criar(*a):
        real(*a)
        lab.real.criar = real
        raise OSError("a resposta se perdeu")
    lab.real.criar = criar
    with pytest.raises(OSError):
        lab.entregar(UM_DOIS)
    invisivel, ver = [True], lab.real.ver
    lab.real.ver = lambda id_: None if (v := ver(id_)) and v["md5"] and invisivel and invisivel.pop() else v
    lab.robo.retomar()
    assert lab.visivel() == {"a.zip": UM_DOIS[1]} and len(lab.real.usados) == len(lab.real.f)


def test_escritorio_novo_ganha_a_pasta_e_duas_pastas_dele_param(lab):
    raiz = next(i for i in lab.real.f if lab.real.caminho(i) == BASE)
    lab.real.f[raiz]["nome"] = f"org_{A}--Nome antigo"
    lab.entregar(UM_DOIS)
    assert f"{BASE.replace('Contábil', 'Nome antigo')}/Empresas/7-Padaria/092026/a.zip" in lab.real.arvore()
    del lab.real.f[raiz]
    lab.sql("delete from xml_pastas_drive; delete from xml_publicacoes; delete from xml_pasta_meses")
    lab.entregar(UM_DOIS)
    assert lab.visivel() == {"a.zip": UM_DOIS[1]}
    lab.real.pastas(f"{BASE} 2")
    lab.sql("delete from xml_pastas_drive")
    with pytest.raises(Pendente) as erro:
        lab.entregar(TRES)
    assert erro.value.motivo == "drive"


def test_pelo_portal_e_pelo_adaptador_reais(lab, amb, monkeypatch):  # noqa: F811
    import drive_api
    from drive_de_mentira import DrivePorHttp
    servidor = DrivePorHttp(lab.real)
    monkeypatch.setattr(drive_api, "_rclone", lambda *a: json.dumps(
        {"gdrive": {"token": json.dumps({"access_token": servidor.token, "expiry": "2999-01-01T00:00:00Z"})}}))
    robo = PublicadorPasta(lab.raiz, "gdrive:RPA", drive_api.Drive("gdrive", servidor.url), amb.portal)
    for pedido in ((UM_DOIS, TRES), (TODAS,), (DUAS_E_NOVA_1,)):
        robo.entregar(lab.tarefa, MES, lab.pedido(*pedido))
    assert lab.notas() == Counter("123") and lab.pendentes() == "0"
    servidor.srv.shutdown()


def test_zip_antigo_e_aberto_uma_vez_para_soltar_todas_as_notas(lab, monkeypatch):
    lab.entregar(("a.zip", zipar(*(nota(n) for n in range(1, 31)))))
    aberturas, ler = [], selecao.ler
    monkeypatch.setattr(selecao, "ler", lambda *a: aberturas.append(a[1]) or ler(*a))
    lab.entregar(DUAS_E_NOVA_1)
    assert lab.notas() == Counter(map(str, range(1, 31))) and aberturas == ["d.zip", "a.zip"]


def test_uma_pasta_com_defeito_nao_impede_a_retomada_das_outras(lab, monkeypatch):
    lab.antes["criar"] = lambda: lab.sql(f"update organizacoes set ativo=false where id='{A}'")
    with pytest.raises(Pendente):
        lab.entregar(UM_DOIS)
    lab.sql(f"""update organizacoes set ativo=true where id='{A}'; delete from xml_publicadores;
        with p as (insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('{A}','000000001','1','Outra') returning id),
             m as (insert into xml_pasta_meses(pasta_id,competencia) select id,'{MES}-01' from p returning pasta_id)
        insert into xml_publicacoes(pasta_id,competencia,nome,servico,origem,caminho,solto,md5,tamanho,itens,drive_id)
          select pasta_id,'{MES}-01','x.xml','nfe_saida',repeat('a',64),'x',true,repeat('b',32),1,'[{{"id":"nota:1","conteudo":"c"}}]','x1' from m""")
    convergir = lab.robo._convergir

    def com_defeito(mes):
        if mes.ie == "000000001":
            raise RuntimeError("defeito fictício")
        convergir(mes)
    monkeypatch.setattr(lab.robo, "_convergir", com_defeito)
    lab.robo.retomar()
    assert lab.visivel() == {"a.zip": UM_DOIS[1]}


def _escolher(lab, posicao, chave):
    linha = lab.sql(f"select item || ' ' || (versoes->{posicao}->>'versao') from xml_pasta_conferencias where item like '%{chave}%'")
    item, versao = linha.split()
    assert lab.sql(f"select xml_pasta_escolher_versao((select id from xml_pastas_entrega),'{MES}-01','{item}','{versao}', {vistas(item)})") == "t"


def test_escolha_ja_aplicada_nao_depende_mais_do_original(lab):
    lab.entregar(UM_DOIS)
    lab.entregar(("e.zip", zipar(nota(1, valor=999.0))), ("f.zip", zipar(nota(2, valor=888.0))))
    _escolher(lab, 1, "0000000011")
    lab.robo.retomar()
    [e] = lab.raiz.rglob("e.zip")
    e.unlink()
    _escolher(lab, 1, "0000000021")
    lab.robo.retomar()
    assert lab.notas() == Counter("12") and all(b"999.00" in d or b"888.00" in d for d in lab.visivel().values())


def test_tres_versoes_no_mesmo_pedido_vao_juntas_para_conferencia(lab):
    lab.entregar(UM_DOIS)
    lab.entregar(("e.zip", zipar(nota(1, valor=999.0))), ("f.zip", zipar(nota(1, valor=888.0))))
    assert lab.sql("select string_agg(right(v->>'caminho', 5), ',') from xml_pasta_conferencias, jsonb_array_elements(versoes) v") == "a.zip,e.zip,f.zip"


def test_ausentes_contam_o_que_nao_veio_e_o_recalculo_nao_mexe(lab):
    def ausentes():
        return json.loads(lab.sql("select ausentes from xml_pasta_meses"))
    lab.entregar(UM_DOIS, TRES)
    assert ausentes() == {}
    lab.entregar(TRES)
    assert ausentes() == {"nfe_saida": 2}
    lab.entregar(("e.zip", zipar(nota(1, valor=999.0))))
    assert ausentes() == {"nfe_saida": 2}
    lab.entregar(("e.zip", zipar(nota(1, valor=999.0))), UM_DOIS)
    assert ausentes() == {"nfe_saida": 1}
    _escolher(lab, 1, "0000000011")
    lab.robo.retomar()
    assert ausentes() == {"nfe_saida": 1}
    lab.entregar(TODAS)
    assert ausentes() == {}


def test_dois_arquivos_do_pedido_disputam_o_mesmo_nome(lab):
    lab.entregar(TRES)
    dados = UM_DOIS[1]
    outro = lab.acervo("b.zip", dados, "NF-e Saida - R$ 1").relative_to(lab.raiz).as_posix()
    lab.robo.entregar(lab.tarefa, MES, [("nfe_saida", outro, hashlib.md5(dados).hexdigest()),
                                        *lab.pedido(("g.zip", zipar(nota(3), nota(4))))])
    assert lab.notas() == Counter("1234") and lab.visivel()["b.zip"] == dados


def test_cada_arquivo_atualiza_o_que_ele_contem(lab):
    lab.entregar(TRES, UM_DOIS)
    lab.entregar(("g.zip", zipar(nota(1), nota(2), nota(7))), ("h.zip", zipar(nota(3), nota(8))))
    assert set(lab.visivel()) == {"a.zip", "b.zip"} and lab.notas() == Counter("12378")


def test_zip_de_uma_nota_que_vira_xml_solto_ganha_nome_de_xml(lab):
    lab.entregar(("a.zip", zipar(nota(1))))
    lab.entregar(DUAS_E_NOVA_1)
    assert [n[-4:] for n in lab.visivel()] == [".xml"] and lab.notas() == Counter("1")


def test_renomeado_ou_movido_continua_entregue_e_nao_e_atualizado(lab):
    lab.entregar(UM_DOIS, TRES)
    renomeado, movido = lab.real.achar("a.zip"), lab.real.achar("b.zip")
    lab.real.f[renomeado]["nome"] = "conferido.zip"
    lab.real.f[movido]["pai"] = lab.real.pastas("RPA/Minhas coisas")
    lab.entregar(UM_DOIS, TRES)
    assert set(lab.visivel()) == {"conferido.zip"} and lab.vigia.nomes.count("xml_pasta_decidir") == 1
    lab.entregar(TODAS)
    assert lab.real.f[renomeado]["dados"] == UM_DOIS[1] and lab.real.f[movido]["dados"] == TRES[1]


def test_identificador_ja_usado_e_apagado_de_vez_e_trocado_depois_de_dez_minutos(lab, monkeypatch):
    agora = [1000.0]
    monkeypatch.setattr(publicador_pasta.time, "monotonic", lambda: agora[0])

    def insistir(*arqs):
        for passou in (0, 599):
            agora[0] += passou
            with pytest.raises(Pendente, match="ainda não mostra"):
                lab.entregar(*arqs)
        agora[0] += 1
        lab.entregar(*arqs)
    lab.antes["criar"] = lambda: lab.real.usados.update(f"id{n}" for n in range(lab.real.n + 1))
    insistir(UM_DOIS)
    assert lab.visivel() == {"a.zip": UM_DOIS[1]}
    [mes] = [i for i in lab.real.f if lab.real.caminho(i) == PASTA]
    del lab.real.f[lab.real.achar("a.zip")], lab.real.f[mes]
    insistir(TRES)
    assert lab.visivel() == {"b.zip": TRES[1]}


def test_pasta_do_escritorio_apagada_ou_repetida_acima(lab):
    lab.entregar(UM_DOIS)
    lab.real.lixeira(next(i for i in lab.real.f if lab.real.caminho(i) == BASE))
    lab.real.pastas(BASE)
    lab.entregar(TRES)
    assert lab.visivel() == {"b.zip": TRES[1]}
    pai = lab.real.pastas("RPA/Arquivos por empresa v2")
    lab.real.criar_pasta("outro-portal", "portal", pai)
    lab.sql("delete from xml_pastas_drive")
    with pytest.raises(Pendente, match="há 2"):
        lab.entregar(UM_DOIS)


def test_evento_de_nota_propria_entra_antes_da_nota(lab):
    propria = ("ev.xml", evento(CNPJ, arquivos.ler_xml(nota(1)).chave))
    assert lab.entregar(propria) == [] and set(lab.visivel()) == {"ev.xml"}


def test_escolha_leva_so_a_nota_escolhida_e_nao_o_zip_em_que_ela_veio(lab):
    lab.entregar(("a.zip", zipar(nota(1))))
    lab.entregar(("e.zip", zipar(nota(1, valor=999.0), nota(5))))
    _escolher(lab, 1, "0000000011")
    lab.robo.retomar()
    assert lab.notas() == Counter("15") and any(b"999.00" in d for d in lab.visivel().values())


@pytest.mark.parametrize("posicoes", [(1, 1), (0, 1)], ids=["troca as duas", "mantem uma e troca a outra"])
def test_duas_escolhas_vindas_do_mesmo_zip(lab, posicoes):
    lab.entregar(("a.zip", zipar(nota(1), nota(2), nota(3))))
    lab.entregar(("e.zip", zipar(nota(1, valor=999.0), nota(2, valor=888.0))))
    _escolher(lab, posicoes[0], "0000000011")
    _escolher(lab, posicoes[1], "0000000021")
    lab.robo.retomar()
    todos = b"".join(lab.visivel().values())
    assert lab.notas() == Counter("123") and b"888.00" in todos and (b"999.00" in todos) == bool(posicoes[0])
    assert lab.sql("select bool_and(aplicada) from xml_pasta_conferencias") == "t"


def test_evento_e_nota_recebida_no_mesmo_pedido_em_qualquer_ordem(lab):
    recebida = nfe(OUTRO, CNPJ, 9)
    ev = ("ev.xml", evento(OUTRO, arquivos.ler_xml(recebida).chave))
    assert lab.entregar(ev, ("r.xml", recebida), servico="nfe_entrada") == []
    assert set(lab.visivel()) == {"r.xml", "ev.xml"}


@pytest.mark.parametrize("atraso", [1, 2, 3])
def test_drive_que_ainda_nao_informa_o_md5_espera_e_nao_repete_a_nota(lab, atraso):
    lab.entregar(UM_DOIS, TRES)
    lab.real.sem_md5 = atraso
    for _ in range(4):
        try:
            lab.entregar(TODAS)
        except Pendente as erro:
            assert erro.motivo == "drive"
    assert lab.notas() == Counter("123") and len(lab.visivel()) == 1
    assert "alterada" not in lab.sql("select coalesce(string_agg(motivo, ','), '') from xml_publicacoes")


def test_removido_por_quem_nao_e_dono_conta_como_apagado(lab):
    """O Drive não põe na lixeira o que um editor remove: tira da pasta e deixa na raiz do dono."""
    lab.entregar(UM_DOIS, TRES)
    lab.real.f[lab.real.achar("a.zip")]["pai"] = "root"
    lab.entregar(UM_DOIS)
    assert lab.notas() == Counter("123")
    [mes] = [i for i in lab.real.f if lab.real.caminho(i) == PASTA]
    lab.real.f[mes]["pai"] = "root"
    lab.entregar(("g.zip", zipar(nota(4))))
    assert set(lab.visivel()) == {"g.zip"}, "a pasta removida é refeita no lugar"


def test_nota_apagada_volta_pelo_arquivo_do_pedido_sem_o_original_antigo(lab):
    lab.entregar(UM_DOIS)
    lab.entregar(DUAS_E_NOVA_1)
    solta = next(n for n, d in lab.visivel().items() if b"<nNF>2<" in d)
    lab.real.lixeira(lab.real.achar(solta))
    for arq in lab.raiz.rglob("a.zip"):
        arq.unlink()
    lab.entregar(("g.zip", zipar(nota(2), nota(4), nfe(OUTRO, OUTRO, 50))))  # com nota de fora: não sai inteiro
    assert lab.notas() == Counter("124")


@pytest.mark.parametrize("efeito", ["criar", "atualizar", "lixeira"])
def test_suspenso_logo_antes_do_efeito_o_drive_nao_e_tocado(lab, efeito):
    lab.entregar(UM_DOIS, TRES)
    antes, real = lab.real.arvore(), lab.robo._autorizar
    alvo = {"criar": "criar", "atualizar": "criar", "lixeira": "retirar"}[efeito]

    def suspender(mes, a):
        if a["estado"] == alvo:
            lab.sql(f"update organizacoes set ativo=false where id='{A}'")
        real(mes, a)
    lab.robo._autorizar = suspender
    lab.vigia.nomes.clear()
    with pytest.raises(Pendente):
        lab.entregar(("g.zip", zipar(nota(4))) if efeito == "criar" else TODAS)
    assert efeito not in lab.vigia.nomes
    if efeito != "lixeira":
        assert lab.real.arvore() == antes


def test_calculo_que_falha_no_meio_nao_deixa_bytes_separados(lab):
    lab.antes["novos_ids"] = lambda: (_ for _ in ()).throw(OSError("queda da rede"))
    with pytest.raises(OSError):
        lab.entregar(UM_DOIS)
    assert lab.separados() == []


def test_escolha_pode_ser_desfeita_e_a_versao_antiga_volta(lab):
    lab.entregar(UM_DOIS)
    lab.entregar(("e.zip", zipar(nota(1, valor=999.0))))
    for posicao, tem in ((1, True), (0, False), (1, True)):
        _escolher(lab, posicao, "0000000011")
        lab.robo.retomar()
        assert lab.notas() == Counter("12") and any(b"999.00" in d for d in lab.visivel().values()) == tem


def test_nota_cancelada_apagada_nao_volta_como_autorizada(lab):
    lab.entregar(("a.zip", zipar(nota(1, status="101"))))
    lab.real.lixeira(lab.real.achar("a.zip"))
    lab.entregar(("e.zip", zipar(nota(1), nota(2))))
    assert lab.notas() == Counter("12")
    assert any(b"<cStat>101" in x for n, d in lab.visivel().items() for _, x in arquivos.extrair(d, n))


def test_drive_que_nao_informa_onde_o_arquivo_esta_nao_o_da_por_apagado(lab):
    lab.entregar(UM_DOIS)
    ver, movido = lab.real.ver, lab.real.achar("a.zip")
    lab.real.f[movido]["pai"] = lab.real.pastas("RPA/Minhas coisas")
    lab.real.ver = lambda id_: (v := ver(id_)) and {**v, "pais": []}
    lab.entregar(UM_DOIS)
    assert lab.visivel() == {}


def test_md5_que_falta_na_retirada_espera(lab):
    lab.entregar(UM_DOIS, TRES)
    lab.antes["xml_publicacao_confirmar"] = lambda: setattr(lab.real, "sem_md5", 1)
    with pytest.raises(Pendente) as erro:
        lab.entregar(TODAS)
    assert erro.value.motivo == "drive"
    lab.robo.retomar()
    assert lab.notas() == Counter("123") and len(lab.visivel()) == 1


def test_pasta_criada_com_a_resposta_perdida_nao_ganha_outra(lab):
    criar = lab.real.criar_pasta
    lab.real.criar_pasta = lambda *a: (criar(*a), criar(*a))[1]  # o adaptador repetiu o pedido
    lab.entregar(UM_DOIS)
    assert lab.visivel() == {"a.zip": UM_DOIS[1]}
    nomes = [lab.real.caminho(i) for i, f in lab.real.f.items() if f["pasta"]]
    assert len(nomes) == len(set(nomes))


# ---------------------------------------------------------------------------- reconferência do passo 3 (A1 a A6)
@pytest.mark.parametrize("nivel", ["Empresas/7-Padaria", "Empresas"])
def test_pasta_acima_da_competencia_removida_por_quem_nao_e_dono(lab, nivel):
    lab.entregar(UM_DOIS)
    lab.real.f[lab.real.pastas(f"{BASE}/{nivel}")]["pai"] = "root"
    lab.entregar(UM_DOIS)
    assert lab.notas() == Counter("12"), "repetir o pedido devolve o que saiu da vista"
    lab.real.f[lab.real.pastas(f"{BASE}/{nivel}")]["pai"] = "root"
    lab.entregar(TRES)
    assert lab.notas() == Counter("3"), "a nota nova foi para a pasta que o escritório não vê"
    lab.entregar(UM_DOIS)
    assert lab.notas() == Counter("123")


def _tem(lab, trecho):
    return any(trecho in x for n, d in lab.visivel().items() for _, x in arquivos.extrair(d, n))


@pytest.mark.parametrize("ordem", [1, -1])
def test_apagada_que_volta_com_versao_divergente_no_pedido_e_a_ja_entregue(lab, ordem):
    lab.entregar(("a.zip", zipar(nota(1))))
    lab.real.lixeira(lab.real.achar("a.zip"))
    pedido = [("e.zip", zipar(nota(1, valor=999.0))), ("g.zip", zipar(nota(1), nota(2), nfe(OUTRO, OUTRO, 50)))]
    lab.entregar(*pedido[::ordem])
    assert lab.notas() == Counter("12") and not _tem(lab, b"999.00")
    assert lab.sql("select jsonb_array_length(versoes) from xml_pasta_conferencias") == "2"


def test_apagado_sem_original_nao_prende_o_resto_do_pedido(lab):
    lab.entregar(UM_DOIS)
    next(lab.raiz.rglob("a.zip")).unlink()
    del lab.real.f[lab.real.achar("a.zip")]
    lab.entregar(("d.xml", nota(1)), TRES)
    assert lab.notas() == Counter("13") and lab.pendentes() == "0"
    assert lab.sql("select ausentes->>'nfe_saida' from xml_pasta_meses") == "1", "a nota 2 precisa ser avisada"


def test_arquivo_criado_que_demora_a_aparecer_nao_ganha_outro(lab, monkeypatch):
    criar, ver = lab.real.criar, lab.real.ver
    lab.real.criar = lambda *a: (criar(*a), criar(*a))[1] if not a[4:] else criar(*a)  # o adaptador repetiu o pedido
    lab.real.ver = lambda id_: None if (f := lab.real.f.get(id_)) and not f["pasta"] else ver(id_)
    with pytest.raises(Pendente) as erro:
        lab.entregar(UM_DOIS)
    assert erro.value.motivo == "drive"
    lab.real.ver = ver
    lab.robo.retomar()
    assert lab.visivel() == {"a.zip": UM_DOIS[1]} and lab.pendentes() == "0"


def test_raiz_do_drive_que_nao_aparece_na_busca_espera(lab):
    lab.entregar(UM_DOIS)
    lab.robo._topo = None
    listar = lab.real.listar
    lab.real.listar = lambda pasta, *a, **k: [] if pasta == "root" else listar(pasta, *a, **k)
    lab.real.f[lab.real.achar("a.zip")]["pai"] = "root"
    with pytest.raises(Pendente):
        lab.entregar(UM_DOIS)
    lab.real.listar = listar
    lab.entregar(UM_DOIS)
    assert lab.visivel() == {"a.zip": UM_DOIS[1]}


@pytest.mark.parametrize("juntas", [True, False])
def test_duas_versoes_sem_nenhuma_entregue_so_abrem_conferencia(lab, juntas):
    """PO-78-33: a pasta recebe só o aviso, venham as versões no mesmo arquivo ou em arquivos do mesmo pedido."""
    uma, outra = nota(1, valor=999.0), nota(1, valor=888.0)
    lab.entregar(*([("e.zip", zipar(uma, outra, nota(3)))] if juntas else [("e.zip", zipar(uma, nota(3))), ("f.zip", zipar(outra))]))
    assert lab.notas() == Counter("3") and lab.sql("select jsonb_array_length(versoes) from xml_pasta_conferencias") == "2"
    lab.entregar(("f.zip", zipar(outra)))  # só uma delas, com a conferência ainda aberta
    assert lab.notas() == Counter("3")
    _escolher(lab, 1, "0000000011")
    lab.robo.retomar()
    assert lab.notas() == Counter("13") and _tem(lab, b"888.00")


@pytest.mark.parametrize("nova", [nota(1), nota(1, valor=999.0, status="101")])
@pytest.mark.parametrize("escolhida", [False, True])
def test_entregue_e_perdida_nao_e_trocada_em_silencio_por_versao_pior(lab, escolhida, nova):
    """O escritório apagou, o original sumiu e o pedido traz a nota como autorizada: sabemos que ela foi cancelada."""
    lab.entregar(("a.zip", zipar(nota(1, valor=555.0 if escolhida else 100.0, status="101"))))
    if escolhida:
        lab.entregar(("e.zip", zipar(nova)))
        _escolher(lab, 0, "0000000011")
        lab.robo.retomar()
    next(lab.raiz.rglob("a.zip")).unlink()
    del lab.real.f[lab.real.achar("a.zip")]
    for _ in range(2):
        lab.entregar(("g.zip", zipar(nova, nota(2))))
        assert lab.notas() == Counter("2") and lab.pendentes() == "0"
    assert lab.sql("select jsonb_array_length(versoes) || coalesce(vale, ' aberta') from xml_pasta_conferencias") == "2 aberta"
    _escolher(lab, 1, "0000000011")
    lab.robo.retomar()
    assert lab.notas() == Counter("12")


def test_criacao_repetida_pelo_adaptador_termina_na_mesma_passada(lab):
    criar = lab.real.criar
    lab.real.criar = lambda *a: (criar(*a), criar(*a))[1] if not a[4:] else criar(*a)
    lab.entregar(UM_DOIS)
    assert lab.visivel() == {"a.zip": UM_DOIS[1]} and lab.pendentes() == "0"


def test_cancelamento_da_versao_entregue_entra_com_a_conferencia_aberta(lab):
    lab.entregar(("a.zip", zipar(nota(1))))
    lab.entregar(("e.zip", zipar(nota(1, valor=999.0))))
    lab.entregar(("c.zip", zipar(nota(1, status="101"))))
    assert lab.notas() == Counter("1") and _tem(lab, b"<cStat>101") and not _tem(lab, b"999.00")


def test_versoes_espalhadas_por_arquivos_do_mesmo_pedido(lab):
    uma, outra = nota(1, valor=999.0), nota(1, valor=888.0)
    lab.entregar(("e.zip", zipar(uma, outra, nota(2, valor=777.0))), ("f.zip", zipar(uma, nota(3))), ("g.zip", zipar(nota(2))))
    assert lab.notas() == Counter("3")
    assert lab.sql("select string_agg(jsonb_array_length(versoes)::text, ',') from xml_pasta_conferencias") == "2,2"


def test_retomada_nao_reaplica_escolha_ja_aplicada(lab):
    lab.entregar(UM_DOIS)
    lab.entregar(("e.zip", zipar(nota(1, valor=999.0))))
    _escolher(lab, 1, "0000000011")
    lab.robo.retomar()
    lab.antes["criar"] = lambda: lab.sql("update organizacoes set ativo=false")
    with pytest.raises(Pendente):
        lab.entregar(TRES)
    lab.sql("update organizacoes set ativo=true")
    lab.vigia.nomes.clear()
    lab.robo.retomar()
    assert lab.notas() == Counter("123") and "xml_pasta_decidir" not in lab.vigia.nomes
