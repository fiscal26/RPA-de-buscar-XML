"""Spec 06, R66 (o que cabe em laboratório): segredo não vai para o registro nem para a mensagem do portal. Chaves fictícias."""
import logging
import traceback

import pytest
import requests

import config
import meudanfe
import nfce_rn_consulta
import robo_xml

CHAVE = "CHAVE-FICTICIA-DO-2CAPTCHA"


class SemRede:
    """A biblioteca real, contra uma porta fechada: o erro dela traz o endereço inteiro, com a chave."""
    def __init__(self, cai_em):
        self.cai_em = cai_em

    def post(self, url, **k):
        if self.cai_em == "in.php":
            return requests.post(url.replace("https://2captcha.com", "http://127.0.0.1:9"), **k)
        return self

    def get(self, url, **k):
        return requests.get(url.replace("https://2captcha.com", "http://127.0.0.1:9"), **k)

    def json(self):
        return {"status": 1, "request": "77"}


def _captcha(cai_em="res.php"):
    return nfce_rn_consulta.DoisCaptcha(CHAVE, dormir=lambda s: None, http=SemRede(cai_em))


def test_o_erro_da_biblioteca_traz_mesmo_a_chave():
    with pytest.raises(requests.RequestException) as e:
        SemRede("res.php").get("https://2captcha.com/res.php", params={"key": CHAVE})
    assert CHAVE in str(e.value)


@pytest.mark.parametrize("cai_em", ["in.php", "res.php"])
def test_queda_do_2captcha_nao_mostra_a_chave_no_monitor_nem_no_registro(caplog, cai_em):
    caplog.set_level(logging.DEBUG, logger="robo")
    with pytest.raises(RuntimeError, match="sem contato com o 2Captcha") as e:
        _captcha(cai_em).resolver(b"imagem")
    assert CHAVE not in "".join(traceback.format_exception(e.value)) + caplog.text
    captcha = _captcha("res.php")
    captcha.ultimo_id = "77"
    assert captcha.errou() is None, "avisar o erro do captcha é um favor: sem rede, segue"


def test_queda_ao_ver_o_saldo_nao_mostra_a_chave_no_painel():
    avisos = []

    class Portal:
        def registrar_saldo(self, *a):
            avisos.append(a)
    robo_xml.registrar_saldos(Portal(), {"monitor_nfce": {"doiscaptcha_chave": CHAVE}}, doiscaptcha=lambda chave: _captcha())
    assert avisos and CHAVE not in repr(avisos) and "sem contato com o 2Captcha" in repr(avisos)


def test_chave_quebrada_no_meio_e_recusada_sem_aparecer(tmp_path, monkeypatch):
    with pytest.raises(meudanfe.ErroMeuDanfe, match="quebra de linha") as e:
        meudanfe.ClienteMeuDanfe("CHAVE\nFICTICIA")._pedir("get", "x")
    assert "FICTICIA" not in str(e.value) and e.value.interromper
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "CHAVE\nFICTICIA")
    monkeypatch.setattr(config, "ARQUIVO_CONFIG", tmp_path / "config.json")
    with pytest.raises(config.ConfigInvalida, match="quebra de linha") as e:
        config.carregar(preparar_pastas=False)
    assert "FICTICIA" not in str(e.value)
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", " CHAVE-FICTICIA\n")
    assert config.carregar(preparar_pastas=False)["portal"]["chave_service_role"] == "CHAVE-FICTICIA"
