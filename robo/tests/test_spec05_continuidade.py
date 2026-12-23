"""SPEC 05: o monitor não para em um documento que não abre, e a busca para trás tem fim. Dados fictícios, sem rede."""
from datetime import date, timedelta

import pytest

import nfce
import nfe
import robo_xml
from nfe_exemplo import chave as chave_recebida, contexto_recebidas, proc_nfe
from test_nfce import ORG, chave
from test_spec05_repro import AmbienteNsu, SvrsSeries, _cliente, _cliente_nfe, _xmls, pfx_dest  # noqa: F401

ESQUEMA = "procNFe_v4.00.xsd"
DIA = date(2026, 11, 20)


def _docs(total, ruins=()):
    return {n: (ESQUEMA, None if n in ruins else proc_nfe(n)) for n in range(1, total + 1)}


def _rodada(amb, pfx, pasta, cursor, lacunas, hoje=DIA):
    return nfe.monitorar(_cliente_nfe(amb, pfx), cursor, pasta, contexto_recebidas(org=ORG), lacunas=lacunas, hoje=hoje)


def test_documento_que_nunca_abre_nao_prende_os_seguintes(tmp_path, pfx_dest):  # noqa: F811
    """O NSU 2 nunca abre e há 119 documentos depois dele, em mais de uma página."""
    amb = AmbienteNsu(_docs(121, ruins=[2]), max_nsu=121)
    cursor, lacunas = 0, {}
    for rodada in range(1, nfe.TENTATIVAS_ILEGIVEL + 1):
        r = _rodada(amb, pfx_dest, tmp_path, cursor, lacunas)
        assert "ilegível" in r.aviso and r.parcial
        if rodada < nfe.TENTATIVAS_ILEGIVEL:
            assert r.ult_nsu == 1, "o cursor passou do documento antes de esgotar as tentativas"
        cursor, lacunas = r.ult_nsu, r.lacunas
    assert cursor == 121
    assert list(lacunas) == ["2"] and lacunas["2"]["tentativas"] == nfe.TENTATIVAS_ILEGIVEL
    assert "NSU 2" in r.aviso
    assert len(list(tmp_path.rglob("*.xml"))) == 120
    # no mesmo dia não consulta de novo; no seguinte, uma vez, pelo NSU
    amb.pedidos.clear()
    r = _rodada(amb, pfx_dest, tmp_path, cursor, lacunas)
    assert "nsu:2" not in amb.pedidos and "NSU 2" in r.aviso and r.parcial
    amb.docs[2] = (ESQUEMA, proc_nfe(2))
    r = _rodada(amb, pfx_dest, tmp_path, cursor, r.lacunas, DIA + timedelta(days=1))
    assert amb.pedidos.count("nsu:2") == 1
    assert r.lacunas == {} and not r.parcial and "ilegível" not in r.aviso
    assert len(_xmls(tmp_path, chave_recebida(2))) == 1 and chave_recebida(2) in r.notas


def test_documento_que_abre_na_segunda_tentativa_limpa_o_registro(tmp_path, pfx_dest):  # noqa: F811
    amb = AmbienteNsu(_docs(3, ruins=[2]), max_nsu=3)
    r = _rodada(amb, pfx_dest, tmp_path, 0, {})
    amb.docs[2] = (ESQUEMA, proc_nfe(2))
    r = _rodada(amb, pfx_dest, tmp_path, r.ult_nsu, r.lacunas)
    assert r.ult_nsu == 3 and r.lacunas == {} and not r.parcial


def test_portal_sem_o_registro_mantem_o_cursor_como_antes(tmp_path, pfx_dest):  # noqa: F811
    amb = AmbienteNsu(_docs(3, ruins=[2]), max_nsu=3)
    for _ in range(nfe.TENTATIVAS_ILEGIVEL + 2):
        r = _rodada(amb, pfx_dest, tmp_path, 0, None)
        assert r.ult_nsu == 0 and r.lacunas is None and r.parcial


def test_depois_do_prazo_da_sefaz_nao_consulta_mais_e_continua_avisando(tmp_path, pfx_dest):  # noqa: F811
    amb = AmbienteNsu(_docs(3), max_nsu=3)
    antiga = {"1": {"desde": (DIA - timedelta(days=nfe.DIAS_ILEGIVEL + 1)).isoformat(), "ultima": "2026-08-01", "tentativas": 9}}
    r = _rodada(amb, pfx_dest, tmp_path, 3, antiga)
    assert not [p for p in amb.pedidos if p.startswith("nsu:")]
    assert "prazo da SEFAZ" in r.aviso and not r.parcial and r.lacunas == antiga


class _Portal:
    def __init__(self, falha_ao_gravar):
        self.falha, self.concluido, self.gravadas = falha_ao_gravar, None, None

    def confirmar_monitor(self, m):
        return True

    def lacunas_monitor(self, m, lacunas=None):
        if lacunas is None:
            return {}
        if self.falha:
            raise OSError("portal fora")
        self.gravadas = lacunas

    def concluir_monitor(self, mid, r, tentativa=None):
        self.concluido = r
        return 0


@pytest.mark.parametrize("falha,cursor", [(False, 9), (True, 4)])
def test_cursor_so_passa_da_lacuna_depois_de_registrada(monkeypatch, falha, cursor):
    lacunas = {"5": {"desde": "2026-11-20", "ultima": "2026-11-20", "tentativas": 3}}
    vistas = []
    monkeypatch.setattr(robo_xml, "executar_monitor", lambda cfg, m, privada, **k: vistas.append(m["lacunas"]) or {
        "status": "erro", "mensagem": "x", "ultimo_nsu": 9, "max_nsu": 9, "notas": [], "lacunas": lacunas})
    robo = object.__new__(robo_xml.Robo)
    robo.portal, robo.cfg, robo.privada, robo.parar = _Portal(falha), {}, None, False
    robo._um_monitor({"id": "m", "tentativa_id": "t", "org_id": ORG, "cnpj": "11222333000181", "nome": "Padaria", "ultimo_nsu": 4})
    assert vistas == [{}]
    assert robo.portal.concluido["ultimo_nsu"] == cursor
    assert robo.portal.gravadas == (None if falha else lacunas)


# ---------------------------------------------------------------- busca para trás (NFC-e e NF-e emitidas)
def _serie(numero, **k):
    return nfce.EstadoSerie("001", chave(numero, "2611"), mes_anterior=False, **k)


def test_numeracao_que_comeca_alta_nao_e_procurada_ate_o_numero_um():
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in range(500_000, 500_011)})
    s = _serie(500_010)
    for _ in range(10):
        nfce.descobrir(_cliente(svrs, 5000), s, historico=50, tolerancia=3, hoje=DIA)
    assert s.conhecidos == set(range(500_000, 500_011))
    assert len(svrs.numeros("001")) < 150
    assert nfce.historico_terminou(s, 50) and s.vagos == []


def test_serie_grande_nao_impede_as_notas_novas_nem_o_avanco_das_outras():
    svrs = SvrsSeries({(s, n): chave(n, "2611", s) for s, t in (("001", 3000), ("002", 400)) for n in range(1, t + 1)})
    grande = _serie(2990, menor_consultado=2690, conhecidos=set(range(2690, 2991)))
    outra = nfce.EstadoSerie("002", chave(395, "2611", "002"), menor_consultado=95, conhecidos=set(range(95, 396)), mes_anterior=False)
    with pytest.raises(nfce.Pausa):
        nfce.descobrir_series(_cliente(svrs, 60), [grande, outra], 300, 5)
    assert {3000} <= grande.conhecidos and {400} <= outra.conhecidos
    assert outra.menor_consultado < 95 or grande.menor_consultado < 2690


@pytest.mark.parametrize("hoje,consulta", [(date(2026, 12, 2), True), (date(2026, 12, 3), False)])
def test_numero_sem_resposta_e_consultado_ate_o_dia_2_e_nunca_e_encerrado(hoje, consulta):
    """PO-78-17: a última consulta é no dia 2. Sem resposta da SEFAZ, o número não é dado como inutilizado."""
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in range(1, 31)})
    svrs.forcado[("001", 10)] = "999"
    s = _serie(30)
    nfce.descobrir(_cliente(svrs, 500), s, historico=300, tolerancia=3, hoje=date(2026, 11, 12))
    antes = len(svrs.pedidos)
    nfce.descobrir(_cliente(svrs, 500), s, historico=300, tolerancia=3, hoje=hoje)
    assert (10 in svrs.numeros("001", antes)) is consulta
    assert 10 in s.vagos and s.vagos_estado["10"]["inconclusiva"] and not s.vagos_estado["10"].get("encerrado")
