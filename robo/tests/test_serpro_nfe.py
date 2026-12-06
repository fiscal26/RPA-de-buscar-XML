"""API Consulta NF-e do Serpro (direto, sem intermediário), com um gateway de mentira."""
import base64

import pytest

import serpro_nfe as sp
from nfce import dv

CNPJ = "11222333000181"


def chave(numero: int = 2809) -> str:
    corpo = f"242610{CNPJ}55001{numero:09d}1{numero:08d}"
    return corpo + dv(corpo)


class Resposta:
    def __init__(self, status, dados=None, texto=""):
        self.status_code, self._dados, self.text = status, dados, texto

    def json(self):
        if self._dados is None:
            raise ValueError("sem json")
        return self._dados


class GatewayFalso:
    def __init__(self, consultas, tokens=None):
        self.consultas = list(consultas)
        self.tokens = list(tokens or [Resposta(200, {"access_token": "tok1", "expires_in": 3295})])
        self.pedidos = []

    def post(self, url, headers=None, data=None, timeout=None):
        self.pedidos.append(("POST", url, headers, data))
        return self.tokens.pop(0)

    def get(self, url, headers=None, timeout=None):
        self.pedidos.append(("GET", url, headers, None))
        return self.consultas.pop(0)


NOTA = {"nfeProc": {"NFe": {"infNFe": {"Id": "NFe" + chave(), "det": [{"nItem": "1"}, {"nItem": "2"}],
                                       "emit": {"CNPJ": CNPJ, "xNome": "SEGREDO LTDA"}}},
                    "protNFe": {"infProt": {"chNFe": chave(), "cStat": "100", "nProt": "1"}}}}


def test_pede_token_com_basic_e_consulta_com_bearer():
    gw = GatewayFalso([Resposta(200, NOTA)])
    c = sp.ClienteSerpro("chave-c", "segredo-s", http=gw, agora=lambda: 1000.0)
    assert c.nota(chave()) == NOTA
    metodo, url, cab, corpo = gw.pedidos[0]
    assert (metodo, url) == ("POST", "https://gateway.apiserpro.serpro.gov.br/token")
    assert cab["Authorization"] == "Basic " + base64.b64encode(b"chave-c:segredo-s").decode()
    assert corpo == {"grant_type": "client_credentials"}
    metodo, url, cab, _ = gw.pedidos[1]
    assert url == f"https://gateway.apiserpro.serpro.gov.br/consulta-nfe-df/api/v1/nfe/{chave()}"
    assert cab["Authorization"] == "Bearer tok1"


def test_reaproveita_o_token_enquanto_vale_e_renova_quando_vence():
    relogio = [1000.0]
    gw = GatewayFalso([Resposta(200, NOTA)] * 3,
                      tokens=[Resposta(200, {"access_token": "tok1", "expires_in": 3295}),
                              Resposta(200, {"access_token": "tok2", "expires_in": 3295})])
    c = sp.ClienteSerpro("k", "s", http=gw, agora=lambda: relogio[0])
    c.nota(chave())
    c.nota(chave())
    relogio[0] += 3300
    c.nota(chave())
    assert [p[0] for p in gw.pedidos] == ["POST", "GET", "GET", "POST", "GET"]
    assert gw.pedidos[-1][2]["Authorization"] == "Bearer tok2"


def test_401_na_consulta_renova_o_token_uma_vez():
    gw = GatewayFalso([Resposta(401), Resposta(200, NOTA)],
                      tokens=[Resposta(200, {"access_token": "a", "expires_in": 3295}),
                              Resposta(200, {"access_token": "b", "expires_in": 3295})])
    assert sp.ClienteSerpro("k", "s", http=gw, agora=lambda: 0.0).nota(chave()) == NOTA


def test_nota_nao_encontrada_devolve_none():
    assert sp.ClienteSerpro("k", "s", http=GatewayFalso([Resposta(404)]), agora=lambda: 0.0).nota(chave()) is None


def test_token_recusado_diz_para_conferir_as_chaves():
    gw = GatewayFalso([], tokens=[Resposta(401)])
    with pytest.raises(sp.ErroSerpro) as e:
        sp.ClienteSerpro("k", "s", http=gw, agora=lambda: 0.0).nota(chave())
    assert "Consumer Key" in str(e.value) and not e.value.temporario


@pytest.mark.parametrize("status, trecho, temporario", [
    (403, "contrato", False), (400, "chave", False), (429, "limite", True), (503, "fora do ar", True)])
def test_erros_da_consulta(status, trecho, temporario):
    gw = GatewayFalso([Resposta(status)])
    with pytest.raises(sp.ErroSerpro) as e:
        sp.ClienteSerpro("k", "s", http=gw, agora=lambda: 0.0).nota(chave())
    assert trecho in str(e.value) and e.value.temporario is temporario


def test_modo_demonstracao_usa_o_endereco_trial():
    gw = GatewayFalso([Resposta(200, NOTA)])
    sp.ClienteSerpro("k", "s", http=gw, agora=lambda: 0.0, demonstracao=True).nota(chave())
    assert gw.pedidos[1][1].endswith(f"/consulta-nfe-df-trial/api/v1/nfe/{chave()}")


def test_chave_invalida_nao_e_enviada():
    gw = GatewayFalso([])
    with pytest.raises(ValueError):
        sp.ClienteSerpro("k", "s", http=gw, agora=lambda: 0.0).nota("123")
    assert gw.pedidos == []


def test_faltando_credencial_recusa_na_hora():
    with pytest.raises(ValueError):
        sp.ClienteSerpro("", "s")


def test_resumo_conta_itens_e_confere_chave_sem_dados_da_nota():
    r = sp.resumir(NOTA, chave())
    assert r == {"chave_confere": True, "situacao": "100", "itens": 2, "campos": ["nfeProc"]}
    assert "SEGREDO" not in str(r)
    assert sp.resumir({"outra": 1}, chave())["chave_confere"] is False
