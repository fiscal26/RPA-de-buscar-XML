"""Spec 01 (V1.0.0) — NF-e recebidas por identidade do escritório (R26) e contrato de tentativa no robô (01-B/01-C).
Testes do autor (papel A) para as condições da segunda refutação do C (desenho §7). Dados e serviços fictícios."""
from __future__ import annotations

import threading
import time

import pytest

import nfe
from armazenamento import ArmazenamentoOcupado, IdentidadeArmazenamentoInvalida, abrir_empresa
from nfe_exemplo import (DEST, ORG_EXEMPLO, chave, contexto_recebidas, doczip, pasta_recebidas, proc_evento, proc_nfe,
                         res_nfe, ret_dist)
from test_nfe import AmbienteFalso, _cliente
from test_nfse import _pfx

ORG_B = "00000000-0000-4000-8000-00000000b0b1"


def _xmls(base):
    return sorted(p.relative_to(base).as_posix() for p in base.rglob("*.xml"))


def _cce(numero: int, seq: int) -> bytes:
    return proc_evento(numero, "110110").replace(b"<nSeqEvento>1</nSeqEvento>", f"<nSeqEvento>{seq}</nSeqEvento>".encode())


# ------------------------------------------------------------------------------------------------ R26-1 caminho
def test_rotulos_longos_ainda_gravam_nota_e_evento(tmp_path):
    """C-01b R26-1: rótulos longos não podem fazer o evento passar de 259 (antes: falha e monitor travado)."""
    ctx = contexto_recebidas(codigo="1234", nome="Comercio de Alimentos e Bebidas Ltda Filial Centro " * 3)
    amb = AmbienteFalso({0: ret_dist("138", 2, 2, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1)),
                                                    doczip(2, "procEventoNFe_v1.00.xsd", proc_evento(1))])})
    r = nfe.monitorar(_cliente(amb), 0, tmp_path, ctx, pdf=False)
    assert r.ult_nsu == 2 and not r.aviso
    pasta = pasta_recebidas(tmp_path, "112026", ctx)
    evento = pasta / "Eventos" / f"{chave(1)}-110111-1.xml"
    assert (pasta / f"{chave(1)}.xml").is_file() and evento.is_file()
    assert len(str(evento)) <= 259


# ------------------------------------------------------------------------- A4: NSU transitório x determinístico
@pytest.mark.parametrize("erro", [ArmazenamentoOcupado("em uso"), OSError("disco cheio")], ids=["ocupado", "disco"])
def test_erro_transitorio_de_gravacao_segura_o_nsu(tmp_path, monkeypatch, erro):
    amb = AmbienteFalso({0: ret_dist("138", 2, 2, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1)),
                                                    doczip(2, "procNFe_v4.00.xsd", proc_nfe(2))])})
    original = nfe.salvar_nota

    def falha(destino, contexto, nota, xml, pdf=True):
        if nota.chave == chave(2):
            raise erro
        return original(destino, contexto, nota, xml, pdf)
    monkeypatch.setattr(nfe, "salvar_nota", falha)
    r = nfe.monitorar(_cliente(amb), 0, tmp_path, contexto_recebidas(), pdf=False)
    assert r.ult_nsu == 1 and "NSU 2 não pôde ser gravado" in r.aviso and r.espera_minutos == 61


def test_erro_deterministico_preserva_o_original_fora_do_drive_e_avanca_o_nsu(tmp_path, monkeypatch):
    """C-01b R26-1: segurar o NSU num erro que sempre se repete travaria o monitor para sempre (e arriscaria o 656)."""
    amb = AmbienteFalso({0: ret_dist("138", 2, 2, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1)),
                                                    doczip(2, "procNFe_v4.00.xsd", proc_nfe(2))])})
    original = nfe.salvar_nota

    def falha(destino, contexto, nota, xml, pdf=True):
        if nota.chave == chave(1):
            raise IdentidadeArmazenamentoInvalida("Caminho do armazenamento v2 longo demais.")
        return original(destino, contexto, nota, xml, pdf)
    monkeypatch.setattr(nfe, "salvar_nota", falha)
    r = nfe.monitorar(_cliente(amb), 0, tmp_path, contexto_recebidas(), pdf=False)
    assert r.ult_nsu == 2 and "NSU 1" in r.aviso and "preservado para conferência" in r.aviso
    preservados = [p for p in tmp_path.rglob("nsu_1.xml")]
    assert len(preservados) == 1 and preservados[0].read_bytes() == proc_nfe(1)
    assert "_diagnostico" in preservados[0].parts, "o original fica fora da cópia para o Drive"
    assert (pasta_recebidas(tmp_path, "112026") / f"{chave(2)}.xml").is_file()


def test_falha_ao_preservar_o_original_segura_o_nsu(tmp_path, monkeypatch):
    amb = AmbienteFalso({0: ret_dist("138", 1, 1, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1))])})

    def identidade(*a, **k):
        raise IdentidadeArmazenamentoInvalida("x")

    def disco(*a, **k):
        raise OSError("disco cheio")
    monkeypatch.setattr(nfe, "salvar_nota", identidade)
    monkeypatch.setattr(nfe, "preservar_para_conferencia", disco)
    r = nfe.monitorar(_cliente(amb), 0, tmp_path, contexto_recebidas(), pdf=False)
    assert r.ult_nsu == 0 and "NSU 1 não pôde ser gravado" in r.aviso


# ------------------------------------------------------------------------------------- R26 identidade e R26-2/3
def test_contexto_de_outro_cnpj_ou_origem_e_recusado(tmp_path):
    amb = AmbienteFalso({})
    with pytest.raises(IdentidadeArmazenamentoInvalida):
        nfe.monitorar(_cliente(amb), 0, tmp_path, contexto_recebidas(cnpj="44555666000181"))
    assert not amb.pedidos, "não consulta a SEFAZ com contexto incompatível"


def test_mesma_chave_em_dois_escritorios_fica_separada_e_cada_um_le_o_seu(tmp_path):
    for org, valor in ((ORG_EXEMPLO, 10.0), (ORG_B, 999.0)):
        amb = AmbienteFalso({0: ret_dist("138", 1, 1, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1, valor=valor))])})
        nfe.monitorar(_cliente(amb), 0, tmp_path, contexto_recebidas(org=org), pdf=False)
    a = (pasta_recebidas(tmp_path, "112026", contexto_recebidas(org=ORG_EXEMPLO)) / f"{chave(1)}.xml").read_bytes()
    b = (pasta_recebidas(tmp_path, "112026", contexto_recebidas(org=ORG_B)) / f"{chave(1)}.xml").read_bytes()
    assert (a, b) == (proc_nfe(1, valor=10.0), proc_nfe(1, valor=999.0))


def test_duas_cce_da_mesma_nota_nao_se_sobrescrevem(tmp_path):
    amb = AmbienteFalso({0: ret_dist("138", 2, 2, [doczip(1, "procEventoNFe_v1.00.xsd", _cce(1, 1)),
                                                    doczip(2, "procEventoNFe_v1.00.xsd", _cce(1, 2))])})
    nfe.monitorar(_cliente(amb), 0, tmp_path, contexto_recebidas(), pdf=False)
    eventos = pasta_recebidas(tmp_path, "112026") / "Eventos"
    assert (eventos / f"{chave(1)}-110110-1.xml").read_bytes() == _cce(1, 1)
    assert (eventos / f"{chave(1)}-110110-2.xml").read_bytes() == _cce(1, 2)


def test_danfe_refeito_quando_o_xml_muda_e_retirado_se_nao_puder_ser_refeito(tmp_path, monkeypatch):
    """C-01b R26-3 / PO-78-22: o DANFE é derivado do XML vigente; o superado não fica na pasta."""
    gerados = []
    monkeypatch.setattr(nfe, "danfe", lambda xml: gerados.append(xml) or b"%PDF-" + xml[-20:])
    ctx = contexto_recebidas()
    nota = nfe.ler_nota(proc_nfe(1))
    arquivo = nfe.salvar_nota(tmp_path, ctx, nota, proc_nfe(1))
    pdf = arquivo.with_suffix(".pdf")
    assert pdf.read_bytes() == b"%PDF-" + proc_nfe(1)[-20:] and nota.pdf
    nfe.salvar_nota(tmp_path, ctx, nfe.ler_nota(proc_nfe(1)), proc_nfe(1))
    assert len(gerados) == 1, "mesmo XML: não refaz"
    novo = proc_nfe(1, valor=999.0)
    nfe.salvar_nota(tmp_path, ctx, nfe.ler_nota(novo), novo)
    assert arquivo.read_bytes() == novo and pdf.read_bytes() == b"%PDF-" + novo[-20:]
    monkeypatch.setattr(nfe, "danfe", lambda xml: (_ for _ in ()).throw(RuntimeError("biblioteca")))
    terceiro = proc_nfe(1, valor=5.0)
    n3 = nfe.ler_nota(terceiro)
    nfe.salvar_nota(tmp_path, ctx, n3, terceiro)
    assert arquivo.read_bytes() == terceiro and not pdf.exists() and not n3.pdf


def test_k04_falha_na_troca_do_danfe_nao_deixa_o_superado_valendo(tmp_path, monkeypatch):
    """Kit da PO (21/12), K-04 / X03 / PO-78-22: a mesma NF-e chega sem protocolo e depois com protocolo (mesma chave,
    corpo e valor). A troca do PDF falha no meio. Na rodada seguinte o XML já é o vigente: o DANFE precisa ser o dele
    (ou não haver DANFE, sem marcar pdf), nunca o superado."""
    import re
    from pathlib import Path
    monkeypatch.setattr(nfe, "danfe", lambda xml: b"%PDF-" + (b"COM PROTOCOLO" if b"<nProt>" in xml else b"SEM VALOR FISCAL"))
    completo = proc_nfe(1, valor=100.0)
    corpo = re.search(rb"<NFe[ >].*?</NFe>", completo, re.S).group(0)
    ctx = contexto_recebidas()
    arquivo = nfe.salvar_nota(tmp_path, ctx, nfe.ler_nota(corpo), corpo)
    pdf = arquivo.with_suffix(".pdf")
    assert pdf.read_bytes() == b"%PDF-SEM VALOR FISCAL"
    substituir = Path.replace

    def interromper(origem, destino):
        if Path(destino) == pdf:
            raise PermissionError("falha injetada ao trocar o PDF")
        return substituir(origem, destino)
    monkeypatch.setattr(Path, "replace", interromper)
    with pytest.raises(OSError):
        nfe.salvar_nota(tmp_path, ctx, nfe.ler_nota(completo), completo)
    assert arquivo.read_bytes() == completo
    assert not pdf.exists() or pdf.read_bytes() != b"%PDF-SEM VALOR FISCAL", "PDF superado ao lado do XML vigente"
    monkeypatch.setattr(Path, "replace", substituir)
    nota = nfe.ler_nota(completo)
    nfe.salvar_nota(tmp_path, ctx, nota, completo)  # rodada seguinte: mesmo XML
    assert pdf.read_bytes() == b"%PDF-COM PROTOCOLO" and nota.pdf


def test_nada_novo_na_arvore_antiga_por_nome(tmp_path):
    amb = AmbienteFalso({0: ret_dist("138", 1, 1, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1))])})
    nfe.monitorar(_cliente(amb), 0, tmp_path, contexto_recebidas(), pdf=False)
    assert all(x.startswith("Arquivos por empresa v2/") for x in _xmls(tmp_path)), _xmls(tmp_path)


# ------------------------------------------------------------------------------ contrato de tentativa (01-B/01-C)
def test_reserva_perdida_antes_da_ciencia_nao_envia_evento_fiscal(tmp_path):
    from cryptography.hazmat.primitives.serialization import pkcs12  # noqa: F401
    pfx = _pfx(f"PADARIA CENTRAL LTDA:{DEST}")
    amb = AmbienteFalso({0: ret_dist("138", 1, 1, [doczip(1, "resNFe_v1.01.xsd", res_nfe(2))])},
                        por_chave={chave(2): proc_nfe(2)})
    confirmacoes = []
    # só resumo na página: nada a gravar; a primeira confirmação é a da ciência, e ela é recusada
    with pytest.raises(nfe.ReservaMonitorPerdida):
        nfe.monitorar(_cliente(amb, pfx), 0, tmp_path, contexto_recebidas(),
                      confirmar_reserva=lambda: confirmacoes.append(1) and False)
    assert confirmacoes == [1] and not amb.eventos, "evento fiscal (ciência) enviado com a reserva perdida"
    # controle: com a reserva válida a ciência é enviada (o teste não passa por ausência de evento)
    amb2 = AmbienteFalso({0: ret_dist("138", 1, 1, [doczip(1, "resNFe_v1.01.xsd", res_nfe(2))])},
                         por_chave={chave(2): proc_nfe(2)})
    nfe.monitorar(_cliente(amb2, pfx), 0, tmp_path, contexto_recebidas(), confirmar_reserva=lambda: True)
    assert len(amb2.eventos) == 1


def test_reserva_perdida_antes_da_gravacao_nao_grava_nada(tmp_path):
    amb = AmbienteFalso({0: ret_dist("138", 1, 1, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1))])})
    with pytest.raises(nfe.ReservaMonitorPerdida):
        nfe.monitorar(_cliente(amb), 0, tmp_path, contexto_recebidas(), pdf=False, confirmar_reserva=lambda: False)
    assert not _xmls(tmp_path)


def test_confirmacao_antes_de_gravar_e_limitada_e_antes_da_ciencia_e_sempre(monkeypatch):
    relogio = iter([0.0, 5.0, 29.9, 30.0, 31.0])
    chamadas = []
    confirmar = nfe._confirmador(lambda: chamadas.append(1) or True, relogio=lambda: next(relogio))
    confirmar()             # t=0: confirma
    confirmar()             # t=5: dentro dos 30 s
    confirmar()             # t=29.9
    confirmar()             # t=30: confirma
    confirmar(forcar=True)  # t=31: evento fiscal, sempre
    assert len(chamadas) == 3
    nfe._confirmador(None)()  # sem função (uso local/testes antigos): nada a confirmar


def test_falha_na_busca_pela_chave_nao_some_em_silencio(tmp_path, monkeypatch):
    """C-01b R26-4: o retorno de _guardar_documento na busca pela chave era ignorado."""
    pfx = _pfx(f"PADARIA CENTRAL LTDA:{DEST}")
    amb = AmbienteFalso({0: ret_dist("138", 1, 1, [doczip(1, "resNFe_v1.01.xsd", res_nfe(2))])},
                        por_chave={chave(2): proc_nfe(2)})

    def disco(*a, **k):
        raise OSError("disco cheio")
    monkeypatch.setattr(nfe, "salvar_nota", disco)
    r = nfe.monitorar(_cliente(amb, pfx), 0, tmp_path, contexto_recebidas(), pdf=False)
    assert not r.notas[chave(2)].completa and r.resumos == 1
    assert "não gravado" in r.aviso and r.espera_minutos == 61


# ------------------------------------------------------------------------------------------- robo_xml (Robo)
class _Portal:
    def __init__(self, confirma=True):
        self.confirma, self.concluidos, self.devolvidos = confirma, [], []

    def confirmar_monitor(self, m):
        return self.confirma

    def concluir_monitor(self, mid, r, tentativa=None):
        self.concluidos.append(mid)
        return 0

    def devolver_monitor(self, m):
        self.devolvidos.append(m["id"])
        return True


def _robo(portal):
    import robo_xml
    robo = robo_xml.Robo.__new__(robo_xml.Robo)
    robo.cfg, robo.privada, robo.parar, robo.portal = {}, None, False, portal
    return robo


def _m(mid, org=ORG_EXEMPLO):
    return {"id": mid, "nome": "Padaria", "org_id": org, "cnpj": DEST, "tentativa_id": f"t-{mid}"}


def test_reserva_recusada_no_inicio_nao_consulta_nem_conclui(monkeypatch):
    import robo_xml
    chamadas = []
    monkeypatch.setattr(robo_xml, "executar_monitor", lambda *a, **k: chamadas.append(1) or {"status": "ok"})
    portal = _Portal(confirma=False)
    _robo(portal)._um_monitor(_m("m1"))
    assert not chamadas and not portal.concluidos


def test_reserva_perdida_no_meio_nao_conclui(monkeypatch):
    import robo_xml

    def perde(cfg, m, privada, *, confirmar_reserva=None):
        raise nfe.ReservaMonitorPerdida
    monkeypatch.setattr(robo_xml, "executar_monitor", perde)
    portal = _Portal()
    _robo(portal)._um_monitor(_m("m1"))
    assert not portal.concluidos


def test_mesmo_cnpj_de_dois_escritorios_nao_consulta_ao_mesmo_tempo(monkeypatch):
    """C-01b R26-4: duas consultas simultâneas do mesmo CNPJ arriscam o 656. Contrato alterado pelo C10-P2-01:
    a segunda espera a vez com a reserva (antes voltava à fila na hora e a fila a reservava de novo, sem parar)."""
    import robo_xml
    dentro, solta = threading.Event(), threading.Event()
    ativas, maximo, ordem = [0], [0], []
    guarda = threading.Lock()

    def demora(cfg, m, privada, *, confirmar_reserva=None):
        with guarda:
            ativas[0] += 1
            maximo[0] = max(maximo[0], ativas[0])
        ordem.append(m["id"])
        if m["id"] == "m1":
            dentro.set()
            solta.wait(5)
        with guarda:
            ativas[0] -= 1
        return {"status": "ok", "notas": []}
    monkeypatch.setattr(robo_xml, "executar_monitor", demora)
    portal = _Portal()
    robo = _robo(portal)
    primeira = threading.Thread(target=robo._um_monitor, args=(_m("m1"),))
    primeira.start()
    assert dentro.wait(5)
    segunda = threading.Thread(target=robo._um_monitor, args=(_m("m2", org=ORG_B),))
    segunda.start()
    time.sleep(1.5)
    assert ordem == ["m1"], "a segunda não consulta enquanto a primeira está no mesmo CNPJ"
    solta.set()
    primeira.join(5)
    segunda.join(5)
    assert maximo[0] == 1 and ordem == ["m1", "m2"]
    assert portal.concluidos == ["m1", "m2"] and portal.devolvidos == []


def _cnpj_ocupado(monkeypatch, portal, *, espera=None, confirmar_a_cada=None):
    import nfe
    import robo_xml
    chamadas = []
    monkeypatch.setattr(robo_xml, "executar_monitor", lambda *a, **k: chamadas.append(1) or {"status": "ok"})
    if espera is not None:
        monkeypatch.setattr(robo_xml, "ESPERA_CNPJ_RECEBIDAS_SEGUNDOS", espera)
    if confirmar_a_cada is not None:
        monkeypatch.setattr(nfe, "CONFIRMAR_A_CADA_SEGUNDOS", confirmar_a_cada)
    trava = robo_xml._trava_cnpj_recebidas(DEST)
    assert trava.acquire(blocking=False)
    return trava, chamadas


def test_cnpj_ocupado_alem_do_limite_volta_a_fila_uma_vez(monkeypatch):
    portal = _Portal()
    trava, chamadas = _cnpj_ocupado(monkeypatch, portal, espera=1.5)
    try:
        _robo(portal)._um_monitor(_m("m2", org=ORG_B))
    finally:
        trava.release()
    assert portal.devolvidos == ["m2"] and not chamadas and not portal.concluidos


def test_cnpj_ocupado_confirma_a_reserva_e_perdida_nao_devolve_nem_consulta(monkeypatch):
    class Portal(_Portal):
        def __init__(self):
            super().__init__()
            self.confirmacoes = 0

        def confirmar_monitor(self, m):
            self.confirmacoes += 1
            return self.confirmacoes < 2  # a 2ª confirmação na espera: escritório suspenso / tentativa trocada
    portal = Portal()
    trava, chamadas = _cnpj_ocupado(monkeypatch, portal, espera=30, confirmar_a_cada=1)
    try:
        _robo(portal)._um_monitor(_m("m2", org=ORG_B))
    finally:
        trava.release()
    assert portal.confirmacoes == 2 and not portal.devolvidos and not chamadas and not portal.concluidos


def test_cnpj_ocupado_com_portal_sem_contrato_para_o_robo(monkeypatch):
    import robo_xml

    class Portal(_Portal):
        def confirmar_monitor(self, m):
            raise robo_xml.ContratoPortalIndisponivel("migração ausente")
    portal = Portal()
    trava, chamadas = _cnpj_ocupado(monkeypatch, portal, espera=30, confirmar_a_cada=1)
    robo = _robo(portal)
    try:
        robo._um_monitor(_m("m2", org=ORG_B))
    finally:
        trava.release()
    assert robo.parar and not portal.devolvidos and not chamadas


def test_cnpj_ocupado_e_robo_parando_devolve_sem_consultar(monkeypatch):
    portal = _Portal()
    trava, chamadas = _cnpj_ocupado(monkeypatch, portal, espera=30)
    robo = _robo(portal)
    threading.Timer(1.2, lambda: setattr(robo, "parar", True)).start()
    try:
        robo._um_monitor(_m("m2", org=ORG_B))
    finally:
        trava.release()
    assert portal.devolvidos == ["m2"] and not chamadas


def test_portal_confirmar_e_devolver_usam_as_rpcs_com_a_tentativa(monkeypatch):
    import robo_xml
    pedidos = []

    class R:
        status_code = 200
        text = ""
        def json(self): return True

    monkeypatch.setattr(robo_xml.requests, "request", lambda metodo, url, **kw: pedidos.append((metodo, url, kw)) or R())
    p = robo_xml.Portal("https://banco.invalid", "chave-ficticia")
    assert p.confirmar_monitor(_m("m1")) is True
    assert pedidos[-1][1].endswith("/rpc/xml_nfe_confirmar") and pedidos[-1][2]["json"] == {"p_id": "m1", "p_tentativa": "t-m1"}
    assert p.devolver_monitor(_m("m1")) is True
    assert pedidos[-1][1].endswith("/rpc/xml_nfe_devolver") and pedidos[-1][2]["json"] == {"p_id": "m1", "p_tentativa": "t-m1"}


@pytest.mark.parametrize("rpc", ["xml_nfe_confirmar", "xml_nfe_devolver"])
def test_rpc_nova_ausente_no_banco_para_o_robo_com_aviso_claro(monkeypatch, rpc):
    """Ordem de implantação: robô novo com banco antigo não trata o 404 como erro genérico."""
    import robo_xml

    class R:
        status_code = 404
        text = "not found"
    monkeypatch.setattr(robo_xml.requests, "request", lambda *a, **k: R())
    p = robo_xml.Portal("https://banco.invalid", "chave-ficticia")
    with pytest.raises(robo_xml.ContratoPortalIndisponivel):
        (p.confirmar_monitor if rpc == "xml_nfe_confirmar" else p.devolver_monitor)(_m("m1"))


class _PortalQueFalha(_Portal):
    def __init__(self, erro):
        super().__init__()
        self.erro, self.chamadas = erro, 0

    def confirmar_monitor(self, m):
        self.chamadas += 1
        if self.chamadas > 1:
            raise self.erro
        return True


@pytest.mark.parametrize("contrato", [False, True])
def test_falha_do_portal_na_confirmacao_do_meio_nao_conclui_e_404_para_o_robo(monkeypatch, contrato):
    """B9-01: falha do portal ao confirmar (5xx, rede) vira ConfirmacaoIndisponivel: nada é concluído (o NSU do banco
    não avança). Se a causa for o contrato ausente (404, ordem de implantação), o robô para, como no início."""
    import robo_xml
    erro = robo_xml.ContratoPortalIndisponivel("xml_nfe_confirmar ausente") if contrato else RuntimeError("503")

    def executar(cfg, m, privada, *, confirmar_reserva=None):
        nfe._confirmador(confirmar_reserva)(forcar=True)  # como antes de uma gravação ou ciência
        raise AssertionError("não poderia seguir sem confirmação")
    monkeypatch.setattr(robo_xml, "executar_monitor", executar)
    portal = _PortalQueFalha(erro)
    robo = _robo(portal)
    robo._um_monitor(_m("m1"))
    assert portal.chamadas == 2 and not portal.concluidos
    assert robo.parar is contrato


def test_confirmador_transforma_excecao_do_portal_e_mantem_a_causa():
    erro = RuntimeError("POST xml_nfe_confirmar -> 503")

    def confirmar():
        raise erro
    with pytest.raises(nfe.ConfirmacaoIndisponivel) as e:
        nfe._confirmador(confirmar)(forcar=True)
    assert e.value.__cause__ is erro and isinstance(e.value, nfe.ReservaMonitorPerdida)


def test_ciencia_confirma_mesmo_logo_depois_de_uma_gravacao_confirmada(tmp_path, monkeypatch):
    """C-5 (B9-05/R2): a confirmação antes da ciência não segue o limite de 30 s das gravações. Relógio parado: a
    gravação da nota 1 confirma; a ciência da nota 2 (só resumo) confirma de novo; a gravação da nota 2 depois, não."""
    from cryptography.hazmat.primitives.serialization import pkcs12  # noqa: F401
    pfx = _pfx(f"PADARIA CENTRAL LTDA:{DEST}")
    amb = AmbienteFalso({0: ret_dist("138", 2, 2, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1)),
                                                    doczip(2, "resNFe_v1.01.xsd", res_nfe(2))])},
                        por_chave={chave(2): proc_nfe(2)})
    original = nfe._confirmador
    monkeypatch.setattr(nfe, "_confirmador", lambda c, relogio=None: original(c, relogio=lambda: 0.0))
    ordem = []
    nfe.monitorar(_cliente(amb, pfx), 0, tmp_path, contexto_recebidas(), pdf=False,
                  confirmar_reserva=lambda: ordem.append(len(amb.eventos)) or True)
    assert len(amb.eventos) == 1 and ordem == [0, 0], "uma antes da gravação e outra imediatamente antes da ciência"


def test_evento_nao_e_gravado_com_a_reserva_perdida(tmp_path):
    """B9-05/R4: a gravação de evento (CC-e, cancelamento) também confirma antes."""
    amb = AmbienteFalso({0: ret_dist("138", 1, 1, [doczip(1, "procEventoNFe_v1.00.xsd", proc_evento(1, "110110"))])})
    with pytest.raises(nfe.ReservaMonitorPerdida):
        nfe.monitorar(_cliente(amb), 0, tmp_path, contexto_recebidas(), pdf=False, confirmar_reserva=lambda: False)
    assert not list(tmp_path.rglob("*.xml"))
    amb2 = AmbienteFalso({0: ret_dist("138", 1, 1, [doczip(1, "procEventoNFe_v1.00.xsd", proc_evento(1, "110110"))])})
    nfe.monitorar(_cliente(amb2), 0, tmp_path, contexto_recebidas(), pdf=False, confirmar_reserva=lambda: True)
    assert list(tmp_path.rglob("*-110110-1.xml")), "controle: com a reserva válida o evento é gravado"


def test_robo_parando_recusa_a_confirmacao_mesmo_com_o_portal_confirmando(monkeypatch):
    """B9-05/R17: ao parar o robô, nenhuma gravação nova (a confirmação passa a ser recusada localmente)."""
    import robo_xml
    portal = _Portal()
    robo = _robo(portal)
    respostas = []

    def executar(cfg, m, privada, *, confirmar_reserva=None):
        respostas.append(confirmar_reserva())
        robo.parar = True
        respostas.append(confirmar_reserva())
        raise nfe.ReservaMonitorPerdida
    monkeypatch.setattr(robo_xml, "executar_monitor", executar)
    robo._um_monitor(_m("m1"))
    assert respostas == [True, False] and not portal.concluidos
