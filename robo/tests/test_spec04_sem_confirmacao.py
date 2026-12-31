"""Spec 04, item 2 (E2, E2b): na entrega antiga, o serviço que o pedido não confirma diz isso. Dados fictícios."""
from types import SimpleNamespace

import pytest

from robo_xml import SEM_CONFIRMACAO, Resultado
from test_spec04_sem_destino import T, _robo


@pytest.fixture
def robo(tmp_path, monkeypatch):
    monkeypatch.setenv("PASTA_DRIVE", "p")
    r = _robo(tmp_path, monkeypatch)
    r.salvo, r.registrado, r.rota = [], [], ""

    def rota(t):
        if isinstance(r.rota, Exception):
            raise r.rota
        return r.rota
    r.portal = SimpleNamespace(entrega_rota=rota, atualizar_tarefa_reservada=lambda t, campos: r.salvo.append(campos) or True)
    r.entrega_drive = SimpleNamespace(registrar=lambda t, campos, *a: r.registrado.append(campos), levar_ao_banco=lambda *a: None)
    return r


def _terminar(robo, tipos, detalhes, status="concluido", **k):
    robo._finalizar({**T, "tipos": tipos}, Resultado(status, "NFS-e: 3 notas", detalhes=detalhes, **k))
    return {t: d["mensagem"] for t, d in (robo.salvo or robo.registrado)[-1]["detalhes"].items()}


def _nfse(robo):
    return _terminar(robo, ["nfse_emitidas", "nfse_recebidas", "nfse_pdf"], {
        "nfse_emitidas": {"situacao": "concluido", "mensagem": "3 nota(s)."}, "nfse_recebidas": {"situacao": "sem_movimento", "mensagem": ""},
        "nfse_pdf": {"situacao": "erro", "mensagem": "falhou"}})


def test_nfse_na_entrega_antiga_nao_diz_so_concluido(robo):
    assert _nfse(robo) == {"nfse_emitidas": f"3 nota(s). {SEM_CONFIRMACAO}", "nfse_recebidas": "", "nfse_pdf": "falhou"}
    assert robo.salvo[0]["status"] == "concluido"


def test_no_pedido_misto_so_o_documento_diz_e_o_xml_espera_a_confirmacao(robo):
    m = _terminar(robo, ["nfe_saida", "certidao"], {t: {"situacao": "concluido", "mensagem": ""} for t in ("nfe_saida", "certidao")},
                  entrega={"nfe_saida": {"a": "b"}})
    assert robo.registrado and m == {"nfe_saida": "", "certidao": SEM_CONFIRMACAO}


@pytest.mark.parametrize("rota", ["preparando", "nova", "pausada", None, RuntimeError("fora do ar")])
def test_nas_outras_situacoes_nada_muda_e_o_pedido_termina(robo, rota):
    robo.rota = rota
    assert _nfse(robo)["nfse_emitidas"] == "3 nota(s)."


def test_robo_que_so_salva_no_computador_nao_fala_do_drive(robo):
    robo.entrega_drive = None
    assert _nfse(robo)["nfse_emitidas"] == "3 nota(s)."
