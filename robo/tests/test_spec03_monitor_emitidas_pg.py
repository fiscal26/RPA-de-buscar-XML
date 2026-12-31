"""Spec 03, etapa 7c-d: as notas emitidas e as NFC-e do monitor na pasta da Domínio, contra o banco real e um Drive de mentira. Dados fictícios."""
from __future__ import annotations

from collections import Counter

import pytest

import nfce
import nfe_emitidas
from armazenamento import ContextoArmazenamento, abrir_empresa, arquivo_validado, criar_subpasta_validada, pasta_da_competencia, publicar_arquivo
from test_spec03_monitor_recebidas_pg import IE_2, TERCEIRO, Monitor, amb, cce, ch, lab, pg, pytestmark, quieto, rec  # noqa: F401
from test_spec03_publicador_pg import A, BASE, CNPJ, IE, zipar
from util import chave, evento, nfe

ORIGENS = ["nfe_emitidas", "nfce_monitor"]
MODELO = {"nfe_emitidas": "55", "nfce_monitor": "65"}


class Emissor(Monitor):
    """O escritório com os três monitores ligados, e a empresa como emitente."""

    def __init__(self, lab):  # noqa: F811
        super().__init__(lab)
        self.ligar({o: "nova" for o in ("sefaz_pb", "nfe_recebidas", *ORIGENS)})

    def gravar(self, origem, *xmls, pdf=False, registrar=True, **k):
        """Como o monitor grava no servidor, e o que ele registra."""
        pasta, fim, pdfs = ((nfce.PASTA_EMITIDAS, "-nfce.xml", ("_sefaz.pdf", "_bobina.pdf")) if origem == "nfce_monitor"
                            else (nfe_emitidas.PASTA_EMITIDAS, ".xml", (".pdf",)))
        for x in xmls:
            c = x.split(b'Id="NFe')[1][:44].decode()
            with abrir_empresa(self.lab.raiz, ContextoArmazenamento("portal", A, origem, "cnpj", CNPJ, "Padaria", "7", "Contábil")) as empresa:
                lugar = criar_subpasta_validada(pasta_da_competencia(empresa, "2026-09"), pasta)
                for nome, dados in ((fim, x), *((p, b"%PDF " + c[25:34].encode()) for p in pdfs if pdf)):
                    publicar_arquivo(arquivo_validado(lugar, c + nome), lambda tmp, dados=dados: tmp.write_bytes(dados))
            if registrar:
                self.anotar(origem, int(c[25:34]), **k)

    def anotar(self, origem, n, situacao="autorizada", xml=True, salvo=True, conferencia="", valor="100"):
        """`salvo`: o robô já gravou o arquivo da emitida, ou já leu o PDF da NFC-e."""
        tabela, do_xml, do_robo = (("xml_nfce_notas", "xml_importacao", "pdf_sefaz") if origem == "nfce_monitor" else ("xml_nfe_emit_notas", "xml", "arquivos"))
        extra = {"conferencia": f"'{conferencia}'"} if origem == "nfce_monitor" else {}
        campos = {"situacao": f"'{situacao}'", "valor": valor, do_xml: "'<x/>'" if xml else "null", do_robo: str(salvo), **extra}
        self.lab.sql(f"""insert into {tabela}(org_id,chave,cnpj,serie,numero,encontrada_em,{','.join(campos)}) values('{A}','{c(origem, n)}','{CNPJ}','001',{n},
            '2026-09-15T12:00:00Z',{','.join(campos.values())}) on conflict (org_id,chave) do update set {','.join(f'{k}=excluded.{k}' for k in campos)}""")


def c(origem, n):
    return chave(CNPJ, modelo=MODELO[origem], numero=n)


def nota(origem, n, ie=IE, status="100", montado=True, dest=TERCEIRO, **k):
    """A NFC-e do monitor é montada pelo robô a partir da consulta pública; `montado=False` é a original, do ATF."""
    x = nfe(CNPJ, "" if origem == "nfce_monitor" else dest, n, modelo=MODELO[origem], ie_emit=ie, **k).replace(b"<cStat>100", f"<cStat>{status}".encode())
    return x.replace(b"<infProt>", b"<infProt><verAplic>LOTIVISSE-CONSULTA</verAplic>") if origem == "nfce_monitor" and montado else x


@pytest.fixture
def e(lab):  # noqa: F811
    return Emissor(lab)


todas = pytest.mark.parametrize("origem", ORIGENS)


@todas
def test_vai_com_o_nome_da_chave_e_so_o_danfe_da_nfe_vai_para_a_consulta(e, origem):
    e.gravar(origem, nota(origem, 1), nota(origem, 2), pdf=True)
    e.passar()
    assert e.lab.visivel() == {f"{c(origem, n)}.xml": nota(origem, n) for n in (1, 2)}
    assert e.consulta() == ({f"{c(origem, n)}.pdf": b"%%PDF 00000000%d" % n for n in (1, 2)} if origem == "nfe_emitidas" else {})
    assert e.anotadas() == {f"nota:{c(origem, n)}": "pasta" for n in (1, 2)} and e.pendencias() == {} and not e.aviso()
    quieto(e)
    e.apagar(f"{c(origem, 1)}.xml")
    e.gravar(origem, nota(origem, 1), nota(origem, 3))
    e.passar().novo_robo()
    assert e.lab.notas() == Counter("23"), "a que o escritório apagou não volta, nem gravada de novo igual"


@todas
def test_cancelada_sai_com_o_aviso_de_quem_emitiu_e_vai_para_canceladas(e, origem):
    e.gravar(origem, nota(origem, 1), nota(origem, 2))
    e.passar()
    e.anotar(origem, 1, "cancelada")
    e.passar()
    assert e.lab.notas() == Counter("2") and e.consulta() == {f"Canceladas/{c(origem, 1)}.xml": nota(origem, 1)}
    assert "baixar" not in e.lab.vigia.nomes, "o servidor tem o XML"
    assert "CANCELADAS EMITIDAS POR ESTA EMPRESA" in e.aviso() and f"- {'NFC-e' if origem == 'nfce_monitor' else 'NF-e'} número 1, série 1, R$ 100,00, chave {c(origem, 1)}" in e.aviso()
    quieto(e)


@todas
def test_empresa_sem_inscricao_vai_para_a_pasta_aberta_pelo_cnpj(e, origem):
    """O caso do RN, o único estado que estes monitores atendem hoje."""
    e.lab.sql(f"delete from xml_empresas; update xml_pastas_entrega set ie='{CNPJ}'")
    e.gravar(origem, nota(origem, 1, ie="200000001"))
    e.passar()
    assert e.lab.notas() == Counter("1") and e.pendencias() == {}
    quieto(e)


@todas
def test_emitida_por_inscricao_fora_do_cadastro_espera_a_indicacao(e, origem):
    e.gravar(origem, nota(origem, 1), nota(origem, 2, ie=IE_2), nota(origem, 3, ie=""))
    e.passar()
    assert e.lab.notas() == Counter("13") and e.pendencias() == {"monitor_inscricao": 1}
    e.lab.sql(f"update xml_pastas_entrega set monitor_cnpj='{CNPJ}' where ie='{IE}'")
    e.passar()
    assert e.lab.notas() == Counter("123") and e.pendencias() == {}


def test_nota_recebida_com_inscricao_fora_do_cadastro_continua_indo_para_a_unica_que_ha(e):
    e.salvar(rec(1, ie_dest=IE_2))
    e.passar()
    assert e.lab.notas() == Counter("1") and e.pendencias() == {}


@todas
def test_registrada_e_sem_o_arquivo_no_servidor_fica_dita(e, origem):
    e.anotar(origem, 1)
    e.passar()
    assert e.pendencias() == {"sem_arquivo": 1}


def test_xml_enviado_pelo_escritorio_espera_o_robo_gravar_sem_virar_pendencia(e):
    e.anotar("nfe_emitidas", 1, salvo=False)
    e.passar()
    assert e.pendencias() == {} and not e.lab.visivel()
    e.gravar("nfe_emitidas", nota("nfe_emitidas", 1))
    e.passar()
    assert e.lab.notas() == Counter("1") and e.pendencias() == {}


def test_nfce_sem_xml_para_importar_fica_dita_com_o_motivo(e):
    e.anotar("nfce_monitor", 1, xml=False, conferencia="os itens não fecham com o total")
    e.anotar("nfce_monitor", 2, xml=False)
    e.anotar("nfce_monitor", 3, xml=False, salvo=False)  # ainda não foi lida: é só esperar
    e.anotar("nfce_monitor", 4, "cancelada", xml=False)
    e.passar()
    assert e.pendencias() == {"conta_nao_fechou": 1, "sem_xml": 1} and not e.lab.visivel()
    e.anotar("nfce_monitor", 3, xml=False)  # lida agora, sem XML: nada mais mudou no mês
    e.passar()
    assert e.pendencias() == {"conta_nao_fechou": 1, "sem_xml": 2}
    e.gravar("nfce_monitor", *(nota("nfce_monitor", n) for n in (1, 2, 3)))
    e.passar()
    assert e.lab.notas() == Counter("123") and e.pendencias() == {}


def test_nfce_entregue_que_depois_nao_fecha_a_conta_continua_na_pasta_e_fica_dita(e):
    e.gravar("nfce_monitor", nota("nfce_monitor", 1))
    e.passar()
    e.anotar("nfce_monitor", 1, conferencia="os itens não fecham com o total")
    e.passar()
    assert e.lab.notas() == Counter("1") and e.pendencias() == {"conta_nao_fechou": 1}


def test_nfce_que_o_atf_entregou_nao_fica_dita_por_falta_do_xml_montado(e):
    o = "nfce_monitor"
    e.anotar(o, 1, xml=False)
    e.anotar(o, 2, xml=False, conferencia="os itens não fecham com o total")
    e.anotar(o, 3, xml=False)
    e.passar()
    assert e.pendencias() == {"sem_xml": 2, "conta_nao_fechou": 1}
    e.lab.entregar(("a.zip", zipar(nota(o, 1, montado=False), nota(o, 2, montado=False))), servico="nfce")
    e.novo_robo()
    assert e.pendencias() == {"sem_xml": 1}
    quieto(e)
    e.lab.sql("update xml_publicacoes set estado='retirada' where nome='a.zip'")  # deixou de estar na pasta: volta a faltar
    e.novo_robo()
    assert e.pendencias() == {"sem_xml": 2, "conta_nao_fechou": 1}


@pytest.mark.parametrize("com_montada", [True, False])
def test_dois_originais_que_divergem_esperam_a_lotivisse_mesmo_com_a_montada_na_pasta(e, com_montada):
    """PO-78-33: nenhuma das duas entra antes da escolha. O aviso diz que continua a que já estava, e tem de ser verdade."""
    o = "nfce_monitor"
    e.gravar(o, *([nota(o, 1)] if com_montada else []), nota(o, 2))
    e.passar()
    antes = e.lab.visivel()
    a, b = (nota(o, 1, montado=False, valor=v) for v in (70.0, 90.0))
    e.lab.entregar(("a.zip", zipar(a, nota(o, 4, montado=False))), ("b.zip", zipar(b, nota(o, 6, montado=False))), servico="nfce")
    assert e.lab.visivel() == antes | {f"{c(o, n)}.xml": nota(o, n, montado=False) for n in (4, 6)}
    assert "MUDARAM DE VALOR" not in e.aviso() and e.lab.sql("select count(*) from xml_pasta_conferencias where vale is null") == "1"
    quieto(e)
    e.lab.entregar(("c.zip", zipar(b)), servico="nfce")  # a mesma versão de novo não decide nada
    assert e.lab.visivel().get(f"{c(o, 1)}.xml") == antes.get(f"{c(o, 1)}.xml")
    e.lab.sql("""select xml_pasta_escolher_versao(pasta_id, competencia, item, (select v->>'versao' from jsonb_array_elements(versoes) v where v->>'qualidade' <> '0' limit 1),
        array(select v->>'versao' from jsonb_array_elements(versoes) v)) from xml_pasta_conferencias""")
    e.lab.robo.retomar()
    assert e.lab.visivel()[f"{c(o, 1)}.xml"] in (a, b) and ("MUDARAM DE VALOR" in e.aviso()) == com_montada


@pytest.mark.parametrize("valor", [100.0, 300.0])
def test_xml_montado_cede_ao_original_e_nunca_o_substitui(e, valor):
    o = "nfce_monitor"
    e.gravar(o, nota(o, 1), nota(o, 2))
    e.passar()
    original = zipar(nota(o, 1, montado=False, valor=valor), nota(o, 3, montado=False))
    e.lab.entregar(("a.zip", original), servico="nfce")
    assert e.lab.visivel() == {"a.zip": original, f"{c(o, 2)}.xml": nota(o, 2)}
    e.gravar(o, nota(o, 1, valor=555.0), nota(o, 3, valor=555.0))
    e.passar()
    assert e.lab.visivel() == {"a.zip": original, f"{c(o, 2)}.xml": nota(o, 2)} and e.anotadas()[f"nota:{c(o, 3)}"] == "pasta"
    assert e.lab.sql("select count(*) from xml_pasta_conferencias") == "0"
    quieto(e)


def test_nfce_relida_com_outro_valor_troca_o_xml_e_avisa(e):
    """PO-78-53."""
    o, titulo = "nfce_monitor", "NFC-e QUE MUDARAM DE VALOR"
    e.gravar(o, nota(o, 1), nota(o, 2))
    e.passar()
    e.gravar(o, nota(o, 1, valor=1250.5), nota(o, 2, ie=""))  # a 2 mudou, mas não de valor
    e.passar().novo_robo()
    assert e.lab.visivel() == {f"{c(o, 1)}.xml": nota(o, 1, valor=1250.5), f"{c(o, 2)}.xml": nota(o, 2, ie="")}
    assert e.aviso().count(" número ") == 1 and f"- NFC-e número 1, série 1, de R$ 100,00 para R$ 1.250,50, chave {c(o, 1)}" in e.aviso() and titulo in e.aviso()
    quieto(e)
    # de novo: o que vale para quem já importou é o primeiro valor que foi à pasta. Voltou a ele, não há o que dizer
    e.gravar(o, nota(o, 1, valor=300.0))
    e.passar()
    assert "de R$ 100,00 para R$ 300,00" in e.aviso()
    e.gravar(o, nota(o, 1))
    e.passar()
    assert not e.aviso()
    # o original do ATF com outro valor também avisa, e a cancelada só aparece como cancelada
    e.lab.entregar(("a.zip", zipar(nota(o, 1, montado=False, valor=70.0), nota(o, 3, montado=False))), servico="nfce")
    assert "de R$ 100,00 para R$ 70,00" in e.aviso()
    e.anotar(o, 1, "cancelada", valor="70")
    e.passar()
    assert titulo not in e.aviso() and "NOTAS CANCELADAS DENTRO DE UM ZIP" in e.aviso() and "emitida por esta empresa" in e.aviso()


def test_cancelamento_por_substituicao_da_nfce_vai_para_canceladas(e):
    o = "nfce_monitor"
    e.anotar(o, 1, "cancelada")
    trocada = evento(CNPJ, c(o, 1)).replace(b"110111", b"110112")
    e.lab.entregar(("a.zip", zipar(nota(o, 1, montado=False), trocada, nota(o, 2, montado=False))), servico="nfce")
    e.passar()
    assert e.lab.notas() == Counter("2")
    assert e.consulta() == {f"Canceladas/{c(o, 1)}.xml": nota(o, 1, montado=False), f"Canceladas/{c(o, 1)}-110112-1.xml": trocada}
    quieto(e)


def test_cancelada_que_so_o_monitor_de_quem_emitiu_sabe_nao_vira_recusa_de_quem_comprou(e):
    """As duas são do escritório. O monitor de quem comprou ainda diz autorizada."""
    n = nota("nfe_emitidas", 1)
    e.lab.sql(f"""insert into xml_empresas(org_id,ie,cnpj,nome) values('{A}','{IE_2}','{TERCEIRO}','Mercado');
        insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('{A}','{IE_2}','8','Mercado')""")
    e.salvar(n, cnpj=TERCEIRO)
    e.anotar("nfe_emitidas", 1, "cancelada", valor="null")
    e.passar()
    assert not e.lab.visivel() and not e.arvore("Empresas/8-Mercado/092026") and e.pendencias() == {}
    # o aviso sai com o valor de quem o sabe
    e.lab.entregar(("a.zip", zipar(n, nota("nfe_emitidas", 2))))
    e.registrar(c("nfe_emitidas", 1), TERCEIRO, "cancelada")
    e.passar()
    assert f"R$ 100,00, chave {c('nfe_emitidas', 1)}" in e.aviso()


def test_a_mesma_nota_vai_para_quem_emitiu_e_para_quem_comprou(e):
    n = nota("nfe_emitidas", 1)
    e.lab.sql(f"""insert into xml_empresas(org_id,ie,cnpj,nome) values('{A}','{IE_2}','{TERCEIRO}','Mercado');
        insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('{A}','{IE_2}','8','Mercado')""")
    e.salvar(n, cnpj=TERCEIRO)
    e.gravar("nfe_emitidas", n)
    e.passar()
    assert e.lab.visivel() == e.arvore("Empresas/8-Mercado/092026") == {f"{c('nfe_emitidas', 1)}.xml": n}
    e.anotar("nfe_emitidas", 1, "cancelada")
    e.passar()
    assert "EMITIDAS POR ESTA EMPRESA" in e.aviso() and "RECEBIDAS POR ESTA EMPRESA" in e.aviso("8-Mercado")
    assert not any(k.startswith(f"{BASE}/Empresas") and k.endswith(f"{c('nfe_emitidas', 1)}.xml") for k in e.lab.real.arvore())
    quieto(e)


def test_copia_da_cancelada_com_o_nome_do_atf_e_achada_na_lixeira(e):
    e.lab.entregar((f"NFe {ch(1)}.xml", rec(1)), (f"{ch(1)}-110110-1.xml", cce(1)), (f"{ch(2)}.xml", rec(2)), servico="nfe_entrada")
    assert f"NFe {ch(1)}.xml" in e.lab.visivel()
    for a in list(e.lab.raiz.rglob(f"*{ch(1)}*.xml")):
        a.unlink()
    e.cancelar(1)
    e.passar(2)
    assert e.lab.notas() == Counter("2") and e.consulta() == {f"Canceladas/{ch(1)}.xml": rec(1)}
    quieto(e)


def test_nota_recebida_na_outra_inscricao_nao_conta_como_saida_entregue(e):
    """A transferência é saída de uma inscrição e entrada da outra. A inscrição de quem emitiu não está no cadastro: a LotiVisse precisa indicar."""
    o = "nfe_emitidas"
    e.lab.sql(f"""insert into xml_empresas(org_id,ie,cnpj,nome) values('{A}','{IE_2}','{CNPJ}','Filial');
        insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('{A}','{IE_2}','8','Filial')""")
    x = nota(o, 1, ie="999", dest=CNPJ, ie_dest=IE_2)
    e.salvar(x)
    e.passar()
    assert e.arvore("Empresas/8-Filial/092026") == {f"{c(o, 1)}.xml": x} and e.pendencias() == {}
    e.gravar(o, x)
    e.passar()
    assert e.pendencias() == {"monitor_inscricao": 1}


@pytest.mark.parametrize("quantas", [1, 2])
def test_nota_na_pasta_do_cnpj_continua_nela_quando_aparece_inscricao_com_pasta_propria(e, quantas):
    """Relida com outro valor, não pode ficar com dois valores em duas pastas da mesma empresa."""
    o = "nfce_monitor"
    e.lab.sql(f"delete from xml_empresas; update xml_pastas_entrega set ie='{CNPJ}'")
    e.gravar(o, nota(o, 1), nota(o, 2))
    e.passar()
    e.lab.sql(f"""insert into xml_empresas(org_id,ie,cnpj,nome) values('{A}','{IE}','{CNPJ}','Padaria'),('{A}','{IE_2}','{CNPJ}','Filial');
        insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('{A}','{IE}','8','Padaria'),('{A}','{IE_2}','9','Filial')""")
    if quantas == 1:
        e.lab.sql(f"delete from xml_pastas_entrega where ie='{IE_2}'; delete from xml_empresas where ie='{IE_2}'")
    e.gravar(o, nota(o, 1, valor=300.0), nota(o, 3))
    e.passar()
    assert e.lab.visivel() == {f"{c(o, 1)}.xml": nota(o, 1, valor=300.0), f"{c(o, 2)}.xml": nota(o, 2)} and "de R$ 100,00 para R$ 300,00" in e.aviso()
    assert e.arvore("Empresas/8-Padaria/092026") == {f"{c(o, 3)}.xml": nota(o, 3)}
    quieto(e)
