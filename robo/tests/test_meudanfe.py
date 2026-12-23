"""XML da NF-e pela chave na API do Meu Danfe, com um servidor HTTP de mentira (CNPJ fictício)."""
import base64
import json

import pytest

import meudanfe
from test_nfe_emitidas import chave, proc

ASSINATURA = b'<Signature xmlns="http://www.w3.org/2000/09/xmldsig#"><SignatureValue>x</SignatureValue></Signature>'


def assinado(ch: str) -> bytes:
    return proc(ch).replace(b"</infNFe></NFe>", b"</infNFe>" + ASSINATURA + b"</NFe>")


class Resposta:
    def __init__(self, status, corpo=None):
        self.status_code = status
        self.content = json.dumps(corpo).encode() if corpo is not None else b""
        self.text = self.content.decode()

    def json(self):
        return json.loads(self.content)


class HttpFalso:
    def __init__(self, *respostas):
        self.respostas, self.pedidos = list(respostas), []

    def _responder(self, metodo, url, headers, timeout):
        self.pedidos.append((metodo, url, headers, timeout))
        return self.respostas.pop(0)

    def put(self, url, headers=None, timeout=None):
        return self._responder("PUT", url, headers, timeout)

    def get(self, url, headers=None, timeout=None):
        return self._responder("GET", url, headers, timeout)


def _cliente(http, **extra):
    esperas = []
    c = meudanfe.ClienteMeuDanfe("chave-de-teste", http=http, dormir=esperas.append, **extra)
    return c, esperas


def _xml(ch, conteudo=None, formato="xml"):
    return Resposta(200, {"name": f"{ch}.xml", "type": "NFE", "format": formato,
                          "data": (conteudo or assinado(ch)).decode()})


def test_adiciona_espera_a_busca_e_baixa_o_xml_com_a_api_key():
    ch = chave(2822)
    http = HttpFalso(Resposta(200, {"status": "WAITING"}), Resposta(200, {"status": "SEARCHING"}),
                     Resposta(200, {"status": "OK"}), _xml(ch))
    c, esperas = _cliente(http)
    assert c.xml(ch) == assinado(ch)
    assert [(p[0], p[1]) for p in http.pedidos] == [
        ("PUT", f"https://api.meudanfe.com.br/v2/fd/add/{ch}"), ("PUT", f"https://api.meudanfe.com.br/v2/fd/add/{ch}"),
        ("PUT", f"https://api.meudanfe.com.br/v2/fd/add/{ch}"), ("GET", f"https://api.meudanfe.com.br/v2/fd/get/xml/{ch}")]
    assert all(p[2]["Api-Key"] == "chave-de-teste" for p in http.pedidos)
    assert len(esperas) == 3 and min(esperas) >= 1  # a regra do Meu Danfe: a mesma chave no máximo 1 vez por segundo


def test_nota_ja_guardada_na_conta_vai_direto_ao_download():
    ch = chave(2822)
    http = HttpFalso(Resposta(200, {"status": "OK"}), _xml(ch))
    assert _cliente(http)[0].xml(ch) == assinado(ch) and len(http.pedidos) == 2


def test_xml_em_base64_tambem_e_aceito():
    ch = chave(2822)
    http = HttpFalso(Resposta(200, {"status": "OK"}), _xml(ch, base64.b64encode(assinado(ch)), formato="base64"))
    assert _cliente(http)[0].xml(ch) == assinado(ch)


def test_nota_que_a_receita_nao_tem_devolve_none():
    http = HttpFalso(Resposta(200, {"status": "NOT_FOUND"}))
    assert _cliente(http)[0].xml(chave(2822)) is None and len(http.pedidos) == 1


def test_busca_que_falhou_fica_para_a_proxima_rodada():
    with pytest.raises(meudanfe.ErroMeuDanfe) as e:
        _cliente(HttpFalso(Resposta(200, {"status": "ERROR"})))[0].xml(chave(2822))
    assert e.value.temporario and not e.value.interromper


def test_busca_que_nao_termina_para_no_limite_de_consultas():
    http = HttpFalso(*[Resposta(200, {"status": "SEARCHING"}) for _ in range(3)])
    with pytest.raises(meudanfe.ErroMeuDanfe) as e:
        _cliente(http, max_consultas=3)[0].xml(chave(2822))
    assert e.value.temporario and "3" in str(e.value) and len(http.pedidos) == 3


@pytest.mark.parametrize("status, trecho, interromper", [
    (400, "chave de acesso", False), (401, "API Key", True), (402, "créditos", True), (403, "substituída", True),
    (500, "tente de novo", False)])
def test_erros_dizem_o_que_falhou_e_como_corrigir(status, trecho, interromper):
    with pytest.raises(meudanfe.ErroMeuDanfe) as e:
        _cliente(HttpFalso(Resposta(status)))[0].xml(chave(2822))
    assert trecho in str(e.value) and e.value.interromper is interromper


def test_resposta_sem_status_conhecido_e_erro_claro():
    with pytest.raises(meudanfe.ErroMeuDanfe) as e:
        _cliente(HttpFalso(Resposta(200, {"outra": "coisa"})))[0].xml(chave(2822))
    assert "resposta inesperada" in str(e.value)


def test_chave_invalida_nao_chega_a_api():
    http = HttpFalso()
    with pytest.raises(ValueError):
        _cliente(http)[0].xml("123")
    assert http.pedidos == []


def test_sem_api_key_nao_cria_o_cliente():
    with pytest.raises(ValueError):
        meudanfe.ClienteMeuDanfe("  ", http=HttpFalso())


def test_baixar_confere_chave_e_protocolo_e_aceita_xml_sem_assinatura():
    ch = chave(2822)
    c = _cliente(HttpFalso(Resposta(200, {"status": "OK"}), _xml(ch)))[0]
    r = meudanfe.baixar(c, ch)
    assert r.xml == assinado(ch) and r.problema == ""

    # o Meu Danfe remonta o XML a partir da base do Serpro, sem a assinatura: aceito (decisão de 06/12/2026)
    c = _cliente(HttpFalso(Resposta(200, {"status": "OK"}), _xml(ch, proc(ch))))[0]
    r = meudanfe.baixar(c, ch)
    assert r.xml == proc(ch) and r.problema == ""

    c = _cliente(HttpFalso(Resposta(200, {"status": "OK"}), _xml(ch, assinado(chave(2821)))))[0]
    r = meudanfe.baixar(c, ch)
    assert r.xml is None and "outra chave" in r.problema


def test_baixar_explica_nota_nao_encontrada_e_erro_temporario():
    r = meudanfe.baixar(_cliente(HttpFalso(Resposta(200, {"status": "NOT_FOUND"})))[0], chave(2822))
    assert r.xml is None and "não encontrou" in r.problema
    r = meudanfe.baixar(_cliente(HttpFalso(Resposta(503)))[0], chave(2822))
    assert r.xml is None and "tente de novo" in r.problema


def test_baixar_repassa_o_erro_que_vale_para_todas_as_notas():
    with pytest.raises(meudanfe.ErroMeuDanfe) as e:
        meudanfe.baixar(_cliente(HttpFalso(Resposta(402)))[0], chave(2822))
    assert e.value.interromper


def test_chaves_digitadas_aceita_virgula_espaco_e_varios_argumentos():
    a, b = chave(2819), chave(2820)
    assert meudanfe.chaves_digitadas([f"{a},{b}"]) == ([a, b], [])
    assert meudanfe.chaves_digitadas([f"{a},", b, a]) == ([a, b], [])


def test_chave_que_o_powershell_virou_numero_explica_as_aspas():
    chaves, problemas = meudanfe.chaves_digitadas(["2.4261109415886E+43"])
    assert chaves == [] and "aspas" in problemas[0]
    chaves, problemas = meudanfe.chaves_digitadas(["2426110941588643"])
    assert chaves == [] and "44 dígitos" in problemas[0]


def test_resumo_do_xml_mostra_o_que_veio_sem_os_dados_da_nota():
    ch = chave(2819)
    r = meudanfe.resumo_do_xml(proc(ch))
    assert r["raiz"] == "nfeProc" and r["protocolo"] and not r["assinatura"] and r["bytes"] == len(proc(ch))
    assert meudanfe.resumo_do_xml(assinado(ch))["assinatura"]
    nfe_solta = b'<NFe xmlns="http://www.portalfiscal.inf.br/nfe"><infNFe Id="NFe1"/></NFe>'
    assert meudanfe.resumo_do_xml(nfe_solta)["raiz"] == "NFe" and not meudanfe.resumo_do_xml(nfe_solta)["protocolo"]
    assert meudanfe.resumo_do_xml(b"nao e xml")["raiz"] == "(não é XML)"


def test_cliente_guarda_os_dados_do_download_sem_o_conteudo():
    ch = chave(2822)
    c = _cliente(HttpFalso(Resposta(200, {"status": "OK"}), _xml(ch)))[0]
    c.xml(ch)
    assert c.ultimo_download == {"name": f"{ch}.xml", "type": "NFE", "format": "xml"}


def test_uso_conta_os_downloads_e_guarda_o_aviso_de_creditos():
    ch = chave(2822)
    uso = meudanfe.Uso()
    meudanfe.baixar(_cliente(HttpFalso(Resposta(200, {"status": "OK"}), _xml(ch)))[0], ch, uso=uso)
    meudanfe.baixar(_cliente(HttpFalso(Resposta(200, {"status": "NOT_FOUND"})))[0], ch, uso=uso)
    assert uso.baixados == 1 and uso.aviso is None
    with pytest.raises(meudanfe.ErroMeuDanfe):
        meudanfe.baixar(_cliente(HttpFalso(Resposta(402)))[0], ch, uso=uso)
    assert "créditos" in uso.aviso
