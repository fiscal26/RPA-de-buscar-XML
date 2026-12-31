"""Monitor NF-e (55) emitidas: descoberta pela numeração na SVRS NF-e, situação, XML pelo Portal DF-e da SVRS e o
que vai para o portal, com uma SVRS e um portal de mentira (CNPJ fictício)."""
import re

import pytest

import nfce
import nfe_emitidas as ne
import nfe_svrs_portal as ps
from armazenamento import ContextoArmazenamento, abrir_empresa
from nfce import dv
from test_nfce import SvrsFalsa, SvrsPorChave
from test_nfse import _pfx, chaves  # noqa: F401 (fixture)

CNPJ = "11222333000181"
ORG = "00000000-0000-4000-8000-000000000001"


def chave(numero: int, aamm: str = "2611", serie: str = "001", cnpj: str = CNPJ) -> str:
    corpo = f"24{aamm}{cnpj}55{serie}{numero:09d}1{(numero * 7919) % 99_999_999:08d}"
    return corpo + dv(corpo)


def proc(ch: str, valor: str = "3257.74", cstat: str = "100", emit: str | None = None) -> bytes:
    return (f'<?xml version="1.0" encoding="UTF-8"?><nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00">'
            f'<NFe><infNFe Id="NFe{ch}" versao="4.00"><ide><cUF>24</cUF><natOp>VENDA DE MERCADORIA</natOp><mod>55</mod>'
            f"<serie>{int(ch[22:25])}</serie><nNF>{int(ch[25:34])}</nNF><dhEmi>2026-11-30T10:15:00-03:00</dhEmi></ide>"
            f"<emit><CNPJ>{emit or ch[6:20]}</CNPJ><xNome>EMPRESA EXEMPLO</xNome></emit>"
            f"<dest><CNPJ>78592532002015</CNPJ><xNome>CLIENTE EXEMPLO LTDA</xNome></dest>"
            f"<total><ICMSTot><vNF>{valor}</vNF></ICMSTot></total></infNFe></NFe>"
            f'<protNFe versao="4.00"><infProt><chNFe>{ch}</chNFe><dhRecbto>2026-11-30T10:16:00-03:00</dhRecbto>'
            f"<nProt>224260000006998</nProt><cStat>{cstat}</cStat></infProt></protNFe></nfeProc>").encode()


def _cliente(svrs, limite=500):
    return ne.ClienteSvrsNfe(svrs, intervalo=0, limite=limite, dormir=lambda s: None)


class PortalFalso:
    def __init__(self, falhar: set[str] = frozenset()):
        self.pedidos, self.falhar = [], falhar

    def __call__(self, ch):
        self.pedidos.append(ch)
        if ch in self.falhar:
            return ps.Resultado(problema="o portal da SVRS não mostrou o download do XML")
        return ps.Resultado(xml=proc(ch))


def _empresa(**extra):
    e = {"id": "x", "org_id": ORG, "nome": "Empresa Exemplo", "cnpj": CNPJ, "codigo": "7", "baixar_xml": True,
         "series": [{"serie": "001", "chave_referencia": chave(6998)}], "conhecidos": {}, "documentos": [], "situacao": []}
    e.update(extra)
    return e


def test_consulta_usa_o_endereco_da_nfe_na_svrs():
    svrs = SvrsFalsa({6998: {"chave": chave(6998)}})
    r = _cliente(svrs).achar(chave(6998), "001", 6998)
    assert r.chave == chave(6998)
    assert ne.SVRS_NFE["1"] == "https://nfe.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx"
    assert _cliente(svrs).ENDERECOS is ne.SVRS_NFE


def test_rodada_completa_descobre_consulta_e_salva_xml_e_danfe(tmp_path):
    notas = {6996: {"chave": chave(6996)}, 6998: {"chave": chave(6998)},
             6999: {"chave": chave(6999), "situacao": "cancelada", "receb": "2026-11-30T11:00:00-03:00"}}
    portal = PortalFalso()
    r = ne.monitorar(_cliente(SvrsFalsa(notas)), _empresa(reconsultar=True), tmp_path,
                     {"historico": 3, "tolerancia": 2, "pdf": False}, portal=portal)
    p = r.para_portal()
    assert p["status"] == "ok" and p["reconsultado"] is True
    por = {n["numero"]: n for n in p["notas"]}
    assert set(por) == {6996, 6998, 6999}
    assert por[6999]["situacao"] == "cancelada" and chave(6999) not in portal.pedidos
    assert por[6998]["valor"] == 3257.74 and por[6998]["destinatario_doc"] == "78592532002015"
    assert por[6998]["natureza"] == "VENDA DE MERCADORIA" and por[6998]["arquivos"] and "<nfeProc" in por[6998]["xml"]
    estado = p["series"][0].pop("vagos_estado")
    assert p["series"] == [{"serie": "001", "maior_numero": 6999, "menor_consultado": 6995, "vagos": [6997]}]
    assert list(estado) == ["6997"] and estado["6997"]["visto"] == estado["6997"]["ultima"]
    contexto = ContextoArmazenamento("portal", ORG, "nfe_emitidas", "cnpj", CNPJ, "Empresa Exemplo", "7")
    with abrir_empresa(tmp_path, contexto, somente_leitura=True) as raiz:
        pasta = raiz / "112026" / ne.PASTA_EMITIDAS
        assert (pasta / f"{chave(6998)}.xml").read_bytes() == proc(chave(6998))
    assert "3 NF-e nova(s)" in p["mensagem"] and "2 XML salvo(s)" in p["mensagem"] and "1 número(s) vago(s)" in p["mensagem"]


def test_xml_que_o_portal_nao_entregou_fica_com_o_motivo_e_sem_documentos(tmp_path):
    portal = PortalFalso(falhar={chave(6998)})
    p = ne.monitorar(_cliente(SvrsFalsa({6998: {"chave": chave(6998)}})), _empresa(), tmp_path,
                     {"historico": 0, "tolerancia": 1, "pdf": False}, portal=portal).para_portal()
    n = p["notas"][0]
    assert n["situacao"] == "autorizada" and n["protocolo"] and not n["arquivos"]
    assert "download do XML" in n["problema_xml"] and "xml" not in n  # o banco mantém o que tinha
    assert "1 sem XML" in p["mensagem"]


def test_xml_enviado_pelo_escritorio_e_salvo_sem_ir_ao_portal(tmp_path):
    portal = PortalFalso()
    empresa = _empresa(conhecidos={"001": [6998]}, documentos=[{"chave": chave(6998), "xml": proc(chave(6998)).decode()}])
    p = ne.monitorar(_cliente(SvrsFalsa({6998: {"chave": chave(6998)}})), empresa, tmp_path,
                     {"historico": 0, "tolerancia": 1, "pdf": False}, portal=portal).para_portal()
    assert portal.pedidos == [] and [n["arquivos"] for n in p["notas"] if n["chave"] == chave(6998)] == [True]


def test_conferir_a_situacao_nao_baixa_de_novo_o_xml_que_ja_existe(tmp_path):
    """Cada XML é pago. A nota sem arquivo vem na lista de documentos do banco; a que estava pendente, não."""
    portal, notas = PortalFalso(), {n: {"chave": chave(n)} for n in (6996, 6997, 6998)}
    empresa = _empresa(conhecidos={"001": [*notas]}, documentos=[{"chave": chave(6998)}],
                       situacao=[{"chave": chave(n), "pendente": n == 6996} for n in notas])
    r = ne.monitorar(_cliente(SvrsFalsa(notas)), empresa, tmp_path, {"historico": 0, "tolerancia": 1, "pdf": False}, portal=portal)
    assert set(r.notas) == {chave(n) for n in notas} and sorted(portal.pedidos) == [chave(6996), chave(6998)]


def test_cancelada_nesta_rodada_nao_e_baixada_e_o_xml_do_escritorio_e_guardado(tmp_path):
    notas, portal = {n: {"chave": chave(n), "situacao": "cancelada"} for n in (6997, 6998)}, PortalFalso()
    empresa = _empresa(conhecidos={"001": [*notas]}, situacao=[{"chave": chave(n), "pendente": False} for n in notas],
                       documentos=[{"chave": chave(6997)}, {"chave": chave(6998), "xml": proc(chave(6998)).decode()}])
    r = ne.monitorar(_cliente(SvrsFalsa(notas)), empresa, tmp_path, {"historico": 0, "tolerancia": 0, "pdf": False}, portal=portal)
    assert portal.pedidos == [] and {c: (n.situacao, n.arquivos) for c, n in r.notas.items()} == {
        chave(6997): ("cancelada", False), chave(6998): ("cancelada", True)}


def test_autorizada_que_a_sefaz_recusa_conta_como_conferida_e_a_sem_resposta_nao(tmp_path, monkeypatch):
    respostas = {chave(6995): "236", chave(6996): "236", chave(6997): "108", chave(6998): "100"}
    cliente, portal = _cliente(SvrsFalsa({})), PortalFalso()
    monkeypatch.setattr(cliente, "situacao", lambda c: nfce.Resposta(respostas[c], "x"))
    r = ne.monitorar(cliente, _empresa(conhecidos={"001": [6995, 6996, 6997, 6998]}, documentos=[{"chave": chave(6996)}],
                                       situacao=[{"chave": c, "pendente": c == chave(6995)} for c in respostas]), tmp_path,
                     {"historico": 0, "tolerancia": 0, "pdf": False}, portal=portal)
    assert {c: (n.situacao, n.situacao_consultada) for c, n in r.notas.items()} == {
        chave(6995): ("pendente", True), chave(6996): ("autorizada", True), chave(6998): ("autorizada", True)}
    assert portal.pedidos == [chave(6996)]


def test_referencia_recusada_nao_prende_a_empresa(tmp_path):
    notas = {n: {"chave": chave(n)} for n in (6996, 6997, 6998)}
    svrs = SvrsPorChave(notas, {chave(6996): "619", chave(6998): "619"})
    empresa = _empresa(conhecidos={"001": [*notas]}, situacao=[{"chave": chave(n), "pendente": n == 6996} for n in notas])
    r = ne.monitorar(_cliente(svrs), empresa, tmp_path, {"historico": 0, "tolerancia": 0, "pdf": False}, portal=PortalFalso())
    assert r.status == "ok" and {c for c, n in r.notas.items() if n.situacao_consultada} == {chave(n) for n in notas}


def test_recusa_que_vem_em_todas_e_do_servico_e_nao_da_nota_por_conferida(tmp_path, monkeypatch):
    cliente, portal = _cliente(SvrsFalsa({})), PortalFalso()
    monkeypatch.setattr(cliente, "situacao", lambda c: nfce.Resposta("286", "LCR indisponivel"))
    cs = [chave(n) for n in range(6989, 6999)]
    r = ne.monitorar(cliente, _empresa(reconsultar=True, conhecidos={"001": [*range(6989, 6999)]}, situacao=[{"chave": c, "pendente": False} for c in cs]),
                     tmp_path, {"historico": 0, "tolerancia": 0, "pdf": False}, portal=portal)
    assert (r.status, r.reconsultado, r.notas) == ("erro", False, {}) and "recusou as consultas (LCR indisponivel)" in r.mensagem


@pytest.mark.parametrize(("quantas", "fecha", "espera"), [(499, True, 0), (500, False, 15)])
def test_reconsulta_com_a_lista_cheia_do_banco_continua(tmp_path, quantas, fecha, espera):
    notas = {n: {"chave": chave(n)} for n in range(6000, 6000 + quantas)}
    r = ne.monitorar(_cliente(SvrsFalsa(notas), limite=1000), _empresa(reconsultar=True, conhecidos={"001": [*notas]},
                     situacao=[{"chave": n["chave"], "pendente": False} for n in notas.values()]), tmp_path, {"historico": 0, "tolerancia": 0})
    assert (r.reconsultado, r.espera_minutos) == (fecha, espera)


@pytest.mark.parametrize(("quantas", "falham", "espera"), [(30, False, 15), (29, False, 0), (30, True, 0)])
def test_fila_de_xml_cheia_continua_logo_enquanto_houver_progresso(tmp_path, quantas, falham, espera):
    fila = [chave(n) for n in range(6000, 6000 + quantas)]
    r = ne.monitorar(_cliente(SvrsFalsa({})), _empresa(documentos=[{"chave": c} for c in fila]), tmp_path,
                     {"historico": 0, "tolerancia": 1, "pdf": False}, portal=PortalFalso(falhar=set(fila if falham else ())))
    assert (r.status, r.espera_minutos) == ("ok", espera)


def test_sem_download_a_fila_grande_nao_faz_o_monitor_voltar_logo(tmp_path):
    r = ne.monitorar(_cliente(SvrsFalsa({})), _empresa(baixar_xml=False, documentos=[{"chave": chave(n)} for n in range(6000, 6030)]), tmp_path,
                     {"historico": 0, "tolerancia": 1, "xml_por_rodada": 5}, portal=PortalFalso())
    assert (r.status, r.espera_minutos) == ("ok", 0)


def test_sem_download_entrega_so_chave_situacao_e_protocolo(tmp_path):
    p = ne.monitorar(_cliente(SvrsFalsa({6998: {"chave": chave(6998)}})), _empresa(baixar_xml=False), tmp_path,
                     {"historico": 0, "tolerancia": 1}, portal=PortalFalso()).para_portal()
    assert p["notas"][0]["protocolo"] and "download do XML desligado" in p["mensagem"]


def test_656_para_com_progresso_e_espera_uma_hora(tmp_path):
    notas = {n: {"chave": chave(n)} for n in range(6990, 7000)}
    p = ne.monitorar(_cliente(SvrsFalsa(notas, parar_em=4)), _empresa(), tmp_path, {"historico": 10},
                     portal=PortalFalso()).para_portal()
    assert p["status"] == "erro" and p["espera_minutos"] == 61 and "656" in p["mensagem"]
    assert len(p["notas"]) >= 3 and all(n["situacao"] == "pendente" for n in p["notas"])


def test_xml_valido_confere_chave_protocolo_e_emitente():
    ch = chave(6998)
    assert ps.xml_valido(proc(ch), ch) == ""
    assert "outra chave" in ps.xml_valido(proc(chave(6997)), ch)
    assert "protocolo" in ps.xml_valido(proc(ch, cstat="204"), ch)
    assert "outro emitente" in ps.xml_valido(proc(ch, emit="99999999000191"), ch)
    assert "não é um XML" in ps.xml_valido(b"<html><body>erro", ch)


class _R:
    def __init__(self, url, conteudo, tipo="text/html; charset=utf-8", status=200):
        self.url, self.content, self.status_code, self.headers = url, conteudo, status, {"Content-Type": tipo}


class SessaoPortal:
    """Consulta -> resultado com "Consulta Completa" -> página completa com o botão de download (POST) -> XML."""
    BASE = "https://dfe-portal.svrs.rs.gov.br"

    def __init__(self, ch, fim=None):
        self.ch, self.fim, self.pedidos = ch, fim, []

    def get(self, url, params=None, timeout=None):
        self.pedidos.append(("GET", url, params))
        if url.endswith("/Nfe/Consulta"):
            return _R(url, b'<form method="post" action="/Nfe/ConsultaResumida"><input name="__RequestVerificationToken" '
                           b'type="hidden" value="t"><input id="ChaveAcessoDfe" name="ChaveAcessoDfe" type="text">'
                           b'<button type="submit">Consultar</button></form>')
        if url.endswith("/Nfe/ConsultaCompleta"):
            return _R(url, b'<h1>NF-e</h1><form method="post" action="/Nfe/DownloadXml"><input type="hidden" name="chave" '
                           + self.ch.encode() + b'"><button type="submit" name="acao" value="xml">Download Arquivo da NF-e'
                           b'</button></form>')
        return _R(url, b"nada", status=404)

    def post(self, url, data=None, timeout=None):
        self.pedidos.append(("POST", url, data))
        if url.endswith("/Nfe/ConsultaResumida"):
            assert data["ChaveAcessoDfe"] == self.ch and data["__RequestVerificationToken"] == "t"
            return _R(url, b'<p>Autorizada</p><a href="/Nfe/ConsultaCompleta">Consulta Completa</a>')
        if url.endswith("/Nfe/DownloadXml"):
            if self.fim:
                return self.fim(url)
            return _R(url, proc(self.ch), tipo="application/xml")
        return _R(url, b"nada", status=404)


def test_portal_svrs_percorre_consulta_completa_e_download(tmp_path):
    ch = chave(6998)
    s = SessaoPortal(ch)
    r = ps.baixar_xml(s, ch, diagnostico=tmp_path / "diag")
    assert r.xml == proc(ch) and r.problema == ""
    assert [p[0] for p in s.pedidos] == ["GET", "POST", "GET", "POST"]
    assert s.pedidos[-1][2]["acao"] == "xml"
    assert (tmp_path / "diag" / "passo4.xml").exists()
    assert "ChaveAcessoDfe" in r.passos[0].resumo() and "Download Arquivo" in r.passos[2].resumo()


def test_portal_svrs_recusa_xml_errado_e_saida_para_gov_br():
    ch = chave(6998)
    r = ps.baixar_xml(SessaoPortal(ch, fim=lambda u: _R(u, proc(chave(6997)), tipo="application/xml")), ch)
    assert r.xml is None and "outra chave" in r.problema
    r = ps.baixar_xml(SessaoPortal(ch, fim=lambda u: _R("https://sso.acesso.gov.br/login", b"<html>login</html>")), ch)
    assert r.xml is None and "acesso.gov.br" in r.problema
    r = ps.baixar_xml(SessaoPortal(ch, fim=lambda u: _R(u, "<p>Rejeição: certificado não relacionado com a NF-e.</p>".encode())), ch)
    assert r.xml is None and "certificado não relacionado" in r.problema


def test_tarefa_do_portal_abre_o_certificado(tmp_path, chaves):  # noqa: F811
    import cripto
    import robo_xml
    privada, publica = chaves
    m = {"id": "e1", "org_id": ORG, "cnpj": CNPJ, "nome": "Empresa", "codigo": "", "cuf": "24", "baixar_xml": True,
         "org_nome": "Contábil", "series": [{"serie": "001", "chave_referencia": chave(6998)}], "conhecidos": {},
         "pfx_cifrado": cripto.cifrar_arquivo(_pfx(f"EMPRESA:{CNPJ}"), publica), "senha_cifrada": cripto.cifrar("1234", publica)}
    cfg = {"pastas": {"destino": str(tmp_path), "por_escritorio": True}, "chaves": {"privada": str(tmp_path / "k.pem")},
           "monitor_nfe_emitidas": {"intervalo": 0, "historico": 0, "tolerancia": 1, "pdf": False}}
    r = robo_xml.executar_nfe_emitidas(cfg, m, privada, sessao_falsa=SvrsFalsa({6998: {"chave": chave(6998)}}),
                                       portal_falso=PortalFalso())
    assert r["status"] == "ok" and [n["numero"] for n in r["notas"]] == [6998] and r["notas"][0]["arquivos"]
    r = robo_xml.executar_nfe_emitidas(cfg, {**m, "cuf": "35"}, privada, sessao_falsa=SvrsFalsa({}))
    assert r["status"] == "erro" and "UF de código 35" in r["mensagem"]


def test_robo_grava_e_devolve_a_reserva_das_emitidas(monkeypatch):
    import robo_xml
    chamadas = []

    class Portal:
        def confirmar_nfe_emitidas(self, m):
            chamadas.append("confirmar")
            return True

        def concluir_nfe_emitidas(self, m, r):
            chamadas.append(("concluir", r["status"]))
            return 1

    robo = robo_xml.Robo.__new__(robo_xml.Robo)
    robo.portal, robo.parar, robo.cfg, robo.privada = Portal(), False, {}, None
    monkeypatch.setattr(robo_xml, "executar_nfe_emitidas", lambda cfg, m, privada, **kw: {"status": "ok", "notas": [], "series": []})
    robo._um_emitidas({"id": "e1", "tentativa_id": "t1", "org_id": ORG, "nome": "Empresa"})
    assert chamadas == ["confirmar", ("concluir", "ok")]


def test_pdf_do_danfe_sai_do_xml_quando_a_biblioteca_existe(tmp_path):
    pytest.importorskip("brazilfiscalreport")
    nota = ne.NotaEmitida(chave(6998), situacao="autorizada")
    contexto = ContextoArmazenamento("portal", ORG, "nfe_emitidas", "cnpj", CNPJ, "Empresa", "7")
    ne.guardar_documentos(nota, proc(chave(6998)), tmp_path, contexto, pdf=True)
    assert nota.arquivos and nota.emissao.startswith("2026-11-30") and re.match(r"\d+", nota.protocolo)


class _ErroGeral(Exception):
    interromper = True


def test_erro_que_vale_para_todas_as_notas_para_os_downloads_da_rodada(tmp_path):
    pedidos = []

    def portal(ch):
        pedidos.append(ch)
        raise _ErroGeral("acabaram os créditos do Meu Danfe")

    empresa = _empresa(conhecidos={"001": [6996, 6998]},
                       documentos=[{"chave": chave(6998), "xml": None}, {"chave": chave(6996), "xml": None}])
    p = ne.monitorar(_cliente(SvrsFalsa({})), empresa, tmp_path, {"historico": 0, "tolerancia": 1, "pdf": False},
                     portal=portal).para_portal()
    assert pedidos == [chave(6998)]
    assert "créditos" in p["mensagem"]


def test_com_a_api_key_do_meu_danfe_o_xml_vem_de_la():
    import robo_xml
    from test_meudanfe import HttpFalso, Resposta, _xml, assinado
    ch = chave(6998)
    http = HttpFalso(Resposta(200, {"status": "OK"}), _xml(ch))
    portal = robo_xml.portal_das_emitidas({"meudanfe_chave": "chave-de-teste", "intervalo_meudanfe": 1}, sessao=None,
                                          ambiente={}, http=http, dormir=lambda s: None)
    assert portal(ch).xml == assinado(ch) and http.pedidos[0][2]["Api-Key"] == "chave-de-teste"


def test_api_key_da_variavel_de_ambiente_vale_mais_que_a_configuracao():
    import robo_xml
    from test_meudanfe import HttpFalso, Resposta
    http = HttpFalso(Resposta(200, {"status": "NOT_FOUND"}))
    portal = robo_xml.portal_das_emitidas({"meudanfe_chave": "da-config"}, sessao=None,
                                          ambiente={"MEUDANFE_API_KEY": "do-ambiente"}, http=http, dormir=lambda s: None)
    assert "não encontrou" in portal(chave(6998)).problema and http.pedidos[0][2]["Api-Key"] == "do-ambiente"


def test_sem_api_key_usa_o_portal_da_svrs_e_sem_download_nao_busca():
    import robo_xml
    s = SessaoPortal(chave(6998))
    portal = robo_xml.portal_das_emitidas({}, sessao=s, ambiente={})
    assert portal(chave(6998)).xml == proc(chave(6998))
    assert robo_xml.portal_das_emitidas({"baixar_xml": False, "meudanfe_chave": "k"}, sessao=s, ambiente={}) is None
