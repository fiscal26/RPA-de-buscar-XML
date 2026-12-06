"""Consulta de NF-e pela chave na NFE.io (base do Serpro), com um servidor HTTP de mentira."""
import pytest

import nfeio
from nfce import dv

CNPJ = "11222333000181"


def chave(numero: int = 2809) -> str:
    corpo = f"242610{CNPJ}55001{numero:09d}1{numero:08d}"
    return corpo + dv(corpo)


class Resposta:
    def __init__(self, status, conteudo=b""):
        self.status_code, self.content = status, conteudo
        self.text = conteudo.decode("utf-8", "replace")


class HttpFalso:
    def __init__(self, *respostas):
        self.respostas, self.pedidos = list(respostas), []

    def get(self, url, headers=None, timeout=None):
        self.pedidos.append((url, headers, timeout))
        return self.respostas.pop(0)


XML = (b'<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe"><NFe><infNFe Id="NFe%s"/>'
       b'<Signature xmlns="http://www.w3.org/2000/09/xmldsig#"/></NFe></nfeProc>')


def test_pede_o_xml_v3_com_a_chave_de_dados_sem_bearer():
    http = HttpFalso(Resposta(200, XML % chave().encode()))
    r = nfeio.ClienteNfeio("segredo-de-teste", http=http).xml(chave())
    assert r == XML % chave().encode()
    url, cab, timeout = http.pedidos[0]
    assert url == f"https://nfe.api.nfe.io/v3/productinvoices/serpro/{chave()}.xml"
    assert cab["Authorization"] == "segredo-de-teste"
    assert timeout > 180


def test_nota_nao_localizada_devolve_none():
    assert nfeio.ClienteNfeio("k", http=HttpFalso(Resposta(404))).xml(chave()) is None


@pytest.mark.parametrize("status, trecho", [
    (401, "Chave de Dados"), (403, "permissão"), (504, "Serpro"), (500, "tente de novo"), (400, "chave")])
def test_erros_dizem_o_que_falhou_e_como_corrigir(status, trecho):
    with pytest.raises(nfeio.ErroNfeio) as e:
        nfeio.ClienteNfeio("k", http=HttpFalso(Resposta(status))).xml(chave())
    assert trecho in str(e.value)


def test_erro_temporario_e_marcado_para_tentar_depois():
    with pytest.raises(nfeio.ErroNfeio) as e:
        nfeio.ClienteNfeio("k", http=HttpFalso(Resposta(503))).xml(chave())
    assert e.value.temporario
    with pytest.raises(nfeio.ErroNfeio) as e:
        nfeio.ClienteNfeio("k", http=HttpFalso(Resposta(401))).xml(chave())
    assert not e.value.temporario


def test_chave_invalida_nem_chega_a_ser_enviada():
    http = HttpFalso()
    with pytest.raises(ValueError):
        nfeio.ClienteNfeio("k", http=http).xml("123")
    assert http.pedidos == []


def test_sem_chave_de_dados_recusa_na_hora():
    with pytest.raises(ValueError):
        nfeio.ClienteNfeio("  ")


def test_mostra_se_o_xml_veio_assinado():
    assert nfeio.tem_assinatura(XML % chave().encode())
    assert not nfeio.tem_assinatura(b"<nfeProc><NFe/></nfeProc>")
    assert not nfeio.tem_assinatura(b"<lixo")
