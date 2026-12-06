"""Saldo das APIs pagas lido pelo robô: 2Captcha (getbalance) e o uso do Meu Danfe, com serviços de mentira."""
import pytest

import nfce_rn_consulta as rn
import robo_xml


class Resp:
    def __init__(self, dados, status=200):
        self.dados, self.status_code = dados, status

    def json(self):
        return self.dados


class Http:
    def __init__(self, *respostas):
        self.respostas, self.pedidos = list(respostas), []

    def get(self, url, params=None, timeout=None):
        self.pedidos.append((url, params))
        return self.respostas.pop(0)


def test_saldo_do_2captcha_pela_rota_getbalance():
    http = Http(Resp({"status": 1, "request": "3.71625"}))
    assert rn.DoisCaptcha("chave-teste", http=http).saldo() == pytest.approx(3.71625)
    url, params = http.pedidos[0]
    assert url == "https://2captcha.com/res.php" and params["action"] == "getbalance" and params["key"] == "chave-teste"


def test_saldo_do_2captcha_com_chave_errada_explica():
    with pytest.raises(RuntimeError) as e:
        rn.DoisCaptcha("x", http=Http(Resp({"status": 0, "request": "ERROR_KEY_DOES_NOT_EXIST"}))).saldo()
    assert "chave" in str(e.value)


class PortalFalso:
    def __init__(self):
        self.registros = []

    def registrar_saldo(self, servico, saldo, unidade, usos, aviso):
        self.registros.append((servico, saldo, unidade, usos, aviso))


def test_leitura_periodica_registra_o_saldo_do_2captcha():
    portal = PortalFalso()
    robo_xml.registrar_saldos(portal, {"monitor_nfce": {"doiscaptcha_chave": "k"}},
                              doiscaptcha=lambda chave: rn.DoisCaptcha(chave, http=Http(Resp({"status": 1, "request": "0.5"}))))
    assert portal.registros == [("2captcha", 0.5, "USD", 0, "")]


def test_sem_chave_do_2captcha_nao_registra_e_erro_vira_aviso():
    portal = PortalFalso()
    robo_xml.registrar_saldos(portal, {"monitor_nfce": {}})
    assert portal.registros == []
    robo_xml.registrar_saldos(portal, {"monitor_nfce": {"doiscaptcha_chave": "k"}},
                              doiscaptcha=lambda chave: rn.DoisCaptcha(chave, http=Http(Resp({"status": 0, "request": "ERROR_WRONG_USER_KEY"}))))
    servico, saldo, _, _, aviso = portal.registros[0]
    assert servico == "2captcha" and saldo is None and "chave" in aviso


def test_uso_do_meu_danfe_vai_ao_portal_e_limpa_o_aviso_quando_volta_a_baixar():
    import meudanfe
    portal = PortalFalso()
    robo_xml.registrar_uso_meudanfe(portal, meudanfe.Uso(baixados=3))
    robo_xml.registrar_uso_meudanfe(portal, meudanfe.Uso(aviso="acabaram os créditos do Meu Danfe"))
    robo_xml.registrar_uso_meudanfe(portal, meudanfe.Uso())
    assert portal.registros == [("meudanfe", None, "BRL", 3, ""), ("meudanfe", None, "BRL", 0, "acabaram os créditos do Meu Danfe")]
