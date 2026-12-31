"""Monitor Fiscal: NF-e destinadas pelo Ambiente Nacional (DistDFe), com um Ambiente Nacional de mentira."""
import base64
import hashlib
import re

import pytest

import nfe
from nfe_exemplo import (DEST, ORG_EXEMPLO, chave, contexto_recebidas, doczip, pasta_recebidas, proc_evento, proc_nfe,
                         res_nfe, ret_dist)
from test_nfse import _pfx, chaves  # noqa: F401 (fixture)


class Resposta:
    def __init__(self, conteudo: bytes, status: int = 200):
        self.content = conteudo
        self.status_code = status


class AmbienteFalso:
    """Responde à distribuição por NSU, à consulta por chave e à manifestação, e guarda o que foi pedido."""

    def __init__(self, lotes: dict[int, bytes], por_chave: dict[str, bytes] | None = None, ciencia_cstat: str = "135"):
        self.lotes = lotes                  # ultNSU pedido -> resposta
        self.chaves = por_chave or {}       # chave -> XML completo
        self.ciencia_cstat = ciencia_cstat
        self.pedidos: list[tuple[str, str]] = []
        self.eventos: list[bytes] = []

    def post(self, url, data, headers, timeout):
        corpo = data.decode()
        self.pedidos.append((url, corpo))
        if "RecepcaoEvento" in url:
            self.eventos.append(data)
            rets = "".join(f"<retEvento versao=\"1.00\"><infEvento><cStat>{self.ciencia_cstat}</cStat>"
                           f"<xMotivo>Motivo {self.ciencia_cstat}</xMotivo><chNFe>{c}</chNFe>"
                           "</infEvento></retEvento>" for c in re.findall(r"<chNFe>(\d{44})</chNFe>", corpo))
            return Resposta(f'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><retEnvEvento '
                            f'xmlns="{nfe.NS}"><cStat>128</cStat>{rets}</retEnvEvento></s:Body></s:Envelope>'.encode())
        m = re.search(r"<chNFe>(\d{44})</chNFe>", corpo)
        if m:
            xml = self.chaves.get(m.group(1))
            return Resposta(ret_dist("138", 0, 0, [doczip(0, "procNFe_v4.00.xsd", xml)]) if xml else ret_dist("137", 0, 0))
        ult = int(re.search(r"<ultNSU>(\d+)</ultNSU>", corpo).group(1))
        return Resposta(self.lotes.get(ult, ret_dist("137", ult, ult)))


@pytest.fixture
def certificado():
    from cryptography.hazmat.primitives.serialization import pkcs12
    pfx = _pfx(f"PADARIA CENTRAL LTDA:{DEST}")
    chave_priv, cert, _ = pkcs12.load_key_and_certificates(pfx, b"1234")
    return pfx, chave_priv, cert


def _cliente(ambiente, pfx=None):
    assinador = nfe.assinador_do_pfx(pfx, "1234") if pfx else None
    return nfe.ClienteNfe(ambiente, DEST, dormir=lambda s: None, assinador=assinador)


def test_baixa_completas_resumos_e_cancelamento(tmp_path, certificado):
    pfx, _, _ = certificado
    c_resumo = chave(2)
    lotes = {
        0: ret_dist("138", 3, 5, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1)), doczip(2, "resNFe_v1.01.xsd", res_nfe(2)),
                                  doczip(3, "resNFe_v1.01.xsd", res_nfe(3, sit="3"))]),
        3: ret_dist("138", 5, 5, [doczip(4, "procEventoNFe_v1.00.xsd", proc_evento(1)),
                                  doczip(5, "resNFe_v1.01.xsd", res_nfe(9))]),
    }
    amb = AmbienteFalso(lotes, por_chave={c_resumo: proc_nfe(2, valor=90.0), chave(9): proc_nfe(9, valor=10.0)})
    r = nfe.monitorar(_cliente(amb, pfx), 0, tmp_path, contexto_recebidas())

    assert (r.ult_nsu, r.max_nsu) == (5, 5)
    pedidos_nsu = [int(m) for _, c in amb.pedidos for m in re.findall(r"<ultNSU>(\d+)</ultNSU>", c)]
    assert pedidos_nsu == [0, 3]  # parou quando ultNSU = maxNSU (regra do Ambiente Nacional)
    # nota 1: completa e depois cancelada; nota 2 e 9: resumo -> ciência -> XML completo pela chave; 3: cancelada (resumo)
    assert r.notas[chave(1)].situacao == "cancelada" and r.notas[chave(1)].completa
    assert r.notas[c_resumo].completa and r.notas[c_resumo].manifestada and r.notas[c_resumo].valor == 90.0
    assert r.notas[chave(3)].situacao == "cancelada" and not r.notas[chave(3)].manifestada
    assert r.manifestadas == 2 and len(amb.eventos) == 1  # um lote de ciência, só das autorizadas
    pasta = pasta_recebidas(tmp_path, "112026")  # R26: pasta do escritório (org_id + CNPJ), não pelo nome
    assert {p.name for p in pasta.glob("*.xml")} == {f"{chave(1)}.xml", f"{c_resumo}.xml", f"{chave(9)}.xml"}
    assert (pasta / f"{chave(1)}.pdf").read_bytes().startswith(b"%PDF")
    assert (pasta / "Eventos" / f"{chave(1)}-110111-1.xml").exists()  # R26-2: nSeqEvento no nome
    portal = {n["chave"]: n for n in (x.para_portal() for x in r.notas.values())}
    assert portal[c_resumo]["pdf"] and portal[c_resumo]["emitente_uf"] == "PE"


def test_sem_ciencia_fica_so_o_resumo(tmp_path):
    amb = AmbienteFalso({0: ret_dist("138", 1, 1, [doczip(1, "resNFe_v1.01.xsd", res_nfe(2))])})
    r = nfe.monitorar(_cliente(amb), 0, tmp_path, contexto_recebidas(), ciencia=False)
    assert not amb.eventos and r.resumos == 1 and not r.notas[chave(2)].completa
    assert not list(tmp_path.rglob("*.xml"))


def test_consumo_indevido_espera_uma_hora(tmp_path):
    amb = AmbienteFalso({7: ret_dist("656", 7, 7, motivo="Rejeicao: Consumo Indevido")})
    r = nfe.monitorar(_cliente(amb), 7, tmp_path, contexto_recebidas())
    assert r.espera_minutos == 61 and "1 hora" in r.aviso and r.ult_nsu == 7


def test_consulta_inicial_vazia_explica_o_inicio_da_distribuicao(tmp_path):
    amb = AmbienteFalso({0: ret_dist("137", 0, 0)})
    r = nfe.monitorar(_cliente(amb), 0, tmp_path, contexto_recebidas())
    assert not r.notas and len(amb.pedidos) == 1
    assert "137" in r.aviso and "primeiro acesso" in r.aviso


def test_retorno_656_recupera_nsu_inicial_e_interrompe_a_rodada(tmp_path, certificado):
    pfx, _, _ = certificado
    antiga = chave(6, aamm="2610")
    xml = proc_nfe(6, emissao="2026-10-15T10:00:00-03:00")
    amb = AmbienteFalso({0: ret_dist("656", 32, 33, motivo="Use o ultNSU nas solicitacoes subsequentes"),
                         32: ret_dist("138", 33, 33, [doczip(33, "procNFe_v4.00.xsd", xml)])})
    pendentes = [{"chave": chave(5), "manifestada": True}, {"chave": antiga, "manifestada": False}]
    r = nfe.monitorar(_cliente(amb, pfx), 0, tmp_path, contexto_recebidas(), pendentes=pendentes)
    assert (r.ult_nsu, r.max_nsu, r.espera_minutos, r.resumos) == (32, 33, 61, 2)
    assert "NSU 32 informado pela SEFAZ" in r.aviso and len(amb.pedidos) == 1

    r = nfe.monitorar(_cliente(amb, pfx), r.ult_nsu, tmp_path, contexto_recebidas(), pendentes=pendentes, pdf=False)
    assert r.ult_nsu == 33 and r.notas[antiga].completa and not amb.eventos
    assert (pasta_recebidas(tmp_path, "102026") / f"{antiga}.xml").read_bytes() == xml


def test_retorno_656_nao_pula_nsu_local_conhecido(tmp_path):
    amb = AmbienteFalso({7: ret_dist("656", 32, 33)})
    r = nfe.monitorar(_cliente(amb), 7, tmp_path, contexto_recebidas())
    assert r.ult_nsu == 7 and r.espera_minutos == 61
    assert "NSU local 7, NSU da SEFAZ 32" in r.aviso


def test_erro_do_ambiente_nacional_para_a_rodada(tmp_path):
    amb = AmbienteFalso({0: ret_dist("589", 0, 0, motivo="Rejeicao: NSU informado superior ao maior NSU")})
    with pytest.raises(nfe.ErroSefaz, match="589"):
        nfe.monitorar(_cliente(amb), 0, tmp_path, contexto_recebidas())


def test_pendentes_de_rodadas_anteriores(tmp_path, certificado):
    """Resumo de ontem (ciência ainda não feita) e nota já manifestada: o robô termina as duas hoje."""
    pfx, _, _ = certificado
    amb = AmbienteFalso({}, por_chave={chave(5): proc_nfe(5), chave(6): proc_nfe(6)})
    r = nfe.monitorar(_cliente(amb, pfx), 40, tmp_path, contexto_recebidas(), pendentes=[
        {"chave": chave(5), "manifestada": False}, {"chave": chave(6), "manifestada": True}])
    assert len(amb.eventos) == 1 and chave(5) in amb.eventos[0].decode() and chave(6) not in amb.eventos[0].decode()
    assert r.notas[chave(5)].completa and r.notas[chave(6)].completa


def test_assinatura_do_evento_confere(certificado):
    """A assinatura XMLDSig do evento de ciência confere com a chave pública do certificado."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from lxml import etree
    _, chave_priv, cert = certificado
    xml = nfe.assinar(nfe.evento_ciencia(DEST, chave(2)), chave_priv, cert)
    raiz = etree.fromstring(xml)
    d = {"n": nfe.NS, "ds": "http://www.w3.org/2000/09/xmldsig#"}
    inf = raiz.find("n:infEvento", d)
    assert inf.get("Id") == f"ID210210{chave(2)}01" and inf.findtext("n:cOrgao", namespaces=d) == "91"
    assina = raiz.find("ds:Signature", d)
    digest = base64.b64encode(hashlib.sha1(nfe._c14n(inf)).digest()).decode()
    assert b'xmlns=""' not in nfe._c14n(inf)
    assert assina.findtext(".//ds:DigestValue", namespaces=d) == digest
    assert assina.find(".//ds:Reference", d).get("URI") == "#" + inf.get("Id")
    cert.public_key().verify(base64.b64decode(assina.findtext("ds:SignatureValue", namespaces=d)),
                             nfe._c14n(assina.find("ds:SignedInfo", d)), padding.PKCS1v15(), hashes.SHA1())


def test_pedido_de_distribuicao_no_formato_do_manual():
    amb = AmbienteFalso({})
    nfe.ClienteNfe(amb, "11.222.333/0001-81").distribuicao(12)
    url, corpo = amb.pedidos[0]
    assert url == nfe.DISTRIBUICAO["1"]
    assert '<distDFeInt xmlns="http://www.portalfiscal.inf.br/nfe" versao="1.01">' in corpo
    assert "<tpAmb>1</tpAmb><cUFAutor>25</cUFAutor><CNPJ>11222333000181</CNPJ>" in corpo
    assert "<distNSU><ultNSU>000000000000012</ultNSU></distNSU>" in corpo


def test_tarefa_do_monitor_abre_o_certificado_e_devolve_para_o_portal(tmp_path, chaves):
    import cripto
    import robo_xml
    privada, publica = chaves
    pfx = _pfx(f"PADARIA CENTRAL LTDA:{DEST}")
    m = {"id": "m1", "cnpj": DEST, "nome": "Padaria", "codigo": "15", "ciencia": True, "ultimo_nsu": 0,
         "org_nome": "Contábil Sousa", "pendentes": [], "org_id": ORG_EXEMPLO,
         "pfx_cifrado": cripto.cifrar_arquivo(pfx, publica), "senha_cifrada": cripto.cifrar("1234", publica)}
    amb = AmbienteFalso({0: ret_dist("138", 2, 2, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1)),
                                                   doczip(2, "resNFe_v1.01.xsd", res_nfe(2))])},
                        por_chave={chave(2): proc_nfe(2)})
    cfg = {"pastas": {"destino": str(tmp_path), "por_escritorio": True}, "monitor_nfe": {"uf_autor": "25"}}
    r = robo_xml.executar_monitor(cfg, m, privada, sessao_falsa=amb)
    assert r["status"] == "ok" and r["ultimo_nsu"] == 2 and "2 nota(s) com XML" in r["mensagem"], r
    assert {n["chave"] for n in r["notas"]} == {chave(1), chave(2)} and all(n["completa"] for n in r["notas"])
    assert pasta_recebidas(tmp_path, "112026").is_dir()
    assert not (tmp_path / "Contábil Sousa").exists()  # R26: nada novo na árvore antiga por nome


def test_monitor_com_certificado_vencido_nao_consulta(tmp_path, chaves, monkeypatch):
    import datetime as dt

    import cripto
    import nfse
    import robo_xml
    privada, publica = chaves
    monkeypatch.setattr(nfse, "dados_do_certificado", lambda pfx, senha: {
        "nome": "X", "cnpj": DEST, "cpf": "", "validade": dt.datetime(2025, 1, 1, tzinfo=dt.timezone.utc)})
    m = {"id": "m1", "cnpj": DEST, "nome": "Padaria", "ultimo_nsu": 5,
         "pfx_cifrado": cripto.cifrar_arquivo(_pfx("X"), publica), "senha_cifrada": cripto.cifrar("1234", publica)}
    amb = AmbienteFalso({})
    r = robo_xml.executar_monitor({"pastas": {"destino": str(tmp_path)}}, m, privada, sessao_falsa=amb)
    assert r["status"] == "certificado" and "venceu" in r["mensagem"] and not amb.pedidos


def test_cadeia_icp_brasil_do_pacote_oficial(tmp_path):
    import io
    import zipfile

    from cryptography.hazmat.primitives.serialization import Encoding, pkcs12
    _, cert, _ = pkcs12.load_key_and_certificates(_pfx("AC RAIZ"), b"1234")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("raiz.crt", cert.public_bytes(Encoding.DER))
        z.writestr("leiame.txt", b"texto")
    arq = nfe.cadeia_icp_brasil(tmp_path, baixar=lambda url: buf.getvalue())
    assert arq.read_bytes().startswith(b"-----BEGIN CERTIFICATE-----")
    assert nfe.cadeia_icp_brasil(tmp_path, baixar=lambda url: 1 / 0) == arq  # já baixada: não baixa de novo


def test_robo_grava_o_resultado_do_monitor_no_portal(monkeypatch):
    import robo_xml

    class PortalFalso:
        def __init__(self):
            self.concluidos = []
            self.tentativas = []
            self.confirmados = []

        def confirmar_monitor(self, m):
            self.confirmados.append(m["id"])
            return True

        def concluir_monitor(self, mid, r, tentativa=None):
            self.concluidos.append((mid, r))
            self.tentativas.append(tentativa)
            return 2

    robo = robo_xml.Robo.__new__(robo_xml.Robo)
    robo.cfg, robo.privada, robo.parar, robo.portal = {}, None, False, PortalFalso()
    robo._sinal = lambda: None
    monkeypatch.setattr(robo_xml, "executar_monitor",
                        lambda cfg, m, privada, **kw: {"status": "ok", "mensagem": "1 nota", "notas": [{"chave": "1"}]})
    robo._um_monitor({"id": "m1", "nome": "Padaria", "tentativa_id": "t-1", "org_id": ORG_EXEMPLO, "cnpj": DEST})
    assert robo.portal.concluidos == [("m1", {"status": "ok", "mensagem": "1 nota", "notas": [{"chave": "1"}]})]
    assert robo.portal.tentativas == ["t-1"], "o robô devolve a tentativa que recebeu (R28)"
    assert robo.portal.confirmados == ["m1"], "confirma a reserva antes de consultar (Spec 01)"

    def quebra(cfg, m, privada, **kw):
        raise RuntimeError("x")
    monkeypatch.setattr(robo_xml, "executar_monitor", quebra)
    robo._um_monitor({"id": "m2", "nome": "Mercado", "ultimo_nsu": 9, "tentativa_id": "t-2", "org_id": ORG_EXEMPLO,
                      "cnpj": DEST})
    mid, r = robo.portal.concluidos[-1]
    assert mid == "m2" and r["status"] == "erro" and r["ultimo_nsu"] == 9 and r["espera_minutos"] == 61

    # sem identidade de escritório ou de tentativa: não consulta, não grava e não conclui (R26: nada de árvore por nome)
    quantos = len(robo.portal.concluidos)
    for m in ({"id": "m3", "nome": "X", "tentativa_id": "t-3", "cnpj": DEST},
              {"id": "m4", "nome": "Y", "org_id": ORG_EXEMPLO, "cnpj": DEST}):
        robo._um_monitor(m)
    assert len(robo.portal.concluidos) == quantos and robo.portal.confirmados == ["m1", "m2"]


def test_filas_de_api_rodam_varias_empresas_ao_mesmo_tempo():
    """NFS-e e Monitor Fiscal: até N empresas em paralelo, pegando mais assim que uma termina; o mesmo CNPJ
    (duas competências) nunca roda junto, porque divide o cache e as pastas."""
    import threading
    import time

    import robo_xml

    fila = [{"id": f"t{i}", "nome": f"E{i}", "cnpj": f"{i:014d}"} for i in range(8)] + \
           [{"id": "t8", "nome": "E0 de novo", "cnpj": f"{0:014d}"}]
    robo = robo_xml.Robo.__new__(robo_xml.Robo)
    robo.cfg, robo.nome, robo.parar = {"portal": {"intervalo_segundos": 0.05}}, "teste", False
    robo._trava, robo._travas_empresa = threading.Lock(), {}
    em_curso, feitos, juntos, pico = {}, [], set(), [0]
    trava = threading.Lock()

    def pegar(nome, maximo):
        with trava:
            lote = fila[:maximo]
            del fila[:maximo]
        return lote

    def processar(t):
        with trava:
            juntos.add(t["cnpj"])
            pico[0] = max(pico[0], len(juntos))
        time.sleep(0.2)
        with trava:
            juntos.discard(t["cnpj"])
            feitos.append(t["id"])
        if len(feitos) == 9:
            robo.parar = True

    linha = threading.Thread(target=robo._fila_paralela, args=("teste", pegar, processar, em_curso, 4))
    inicio = time.time()
    linha.start()
    linha.join(10)
    assert sorted(feitos) == sorted(f"t{i}" for i in range(9)) and not em_curso
    assert pico[0] == 4                      # 4 ao mesmo tempo
    assert time.time() - inicio < 1.5        # 9 tarefas de 0,2 s: em série levariam 1,8 s


def test_xml_que_nao_saiu_logo_depois_da_ciencia_volta_em_uma_hora(tmp_path, certificado):
    """A SEFAZ registrou a ciência, mas ainda não liberou o XML: a próxima consulta sai em 1 hora, não no dia seguinte."""
    pfx, _, _ = certificado
    amb = AmbienteFalso({0: ret_dist("138", 1, 1, [doczip(1, "resNFe_v1.01.xsd", res_nfe(2))])})  # por chave: nada ainda
    r = nfe.monitorar(_cliente(amb, pfx), 0, tmp_path, contexto_recebidas())
    assert r.manifestadas == 1 and not r.notas[chave(2)].completa and r.espera_minutos == 61
    # na volta, sem ciência nova (já registrada), a nota que ainda não saiu não prende o robô de hora em hora
    amb2 = AmbienteFalso({})
    r2 = nfe.monitorar(_cliente(amb2, pfx), 1, tmp_path, contexto_recebidas(), pendentes=[{"chave": chave(2), "manifestada": True}])
    assert r2.espera_minutos == 0 and not amb2.eventos


def test_ciencia_recusada_aparece_na_mensagem(tmp_path, certificado):
    """Resumos antigos com a ciência recusada pela SEFAZ: o motivo aparece, e as notas contam como sem XML."""
    pfx, _, _ = certificado
    amb = AmbienteFalso({}, ciencia_cstat="999")
    r = nfe.monitorar(_cliente(amb, pfx), 40, tmp_path, contexto_recebidas(), pendentes=[
        {"chave": chave(5), "manifestada": False}, {"chave": chave(6), "manifestada": False}])
    assert len(amb.eventos) == 1 and r.manifestadas == 0
    assert "recusada" in r.aviso and "2 nota(s)" in r.aviso and "999 Motivo 999" in r.aviso
    assert r.resumos == 2


def test_resposta_ilegivel_da_ciencia_preserva_resumo_e_nsu(tmp_path, certificado, monkeypatch):
    pfx, _, _ = certificado
    amb = AmbienteFalso({0: ret_dist("138", 1, 1, [doczip(1, "resNFe_v1.01.xsd", res_nfe(2))])})
    post = amb.post
    monkeypatch.setattr(amb, "post", lambda url, **kw: Resposta(b"Servico indisponivel")
                        if "RecepcaoEvento" in url else post(url, **kw))
    r = nfe.monitorar(_cliente(amb, pfx), 0, tmp_path, contexto_recebidas())
    assert r.ult_nsu == 1 and r.resumos == 1 and not r.notas[chave(2)].completa
    assert "resposta ilegível" in r.aviso


def test_consulta_por_chave_respeita_cota_e_pula_notas_ja_baixadas(tmp_path):
    amb = AmbienteFalso({0: ret_dist("138", 1, 1, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1))])})
    pendentes = [{"chave": chave(i), "manifestada": True} for i in range(1, 23)]
    nfe.monitorar(_cliente(amb), 0, tmp_path, contexto_recebidas(), pendentes=pendentes, pdf=False, max_por_chave=50)
    consultadas = [c for _, corpo in amb.pedidos for c in re.findall(r"<chNFe>(\d{44})</chNFe>", corpo)]
    assert consultadas == [chave(i) for i in range(2, 22)]


def test_consulta_por_chave_mostra_fim_do_prazo_e_continua(tmp_path, monkeypatch):
    amb = AmbienteFalso({}, por_chave={chave(6): proc_nfe(6)})
    cliente = _cliente(amb)
    por_chave = cliente.por_chave
    monkeypatch.setattr(cliente, "por_chave", lambda c: nfe.Retorno(cstat="632", motivo="Solicitação fora de prazo")
                        if c == chave(5) else por_chave(c))
    r = nfe.monitorar(cliente, 40, tmp_path, contexto_recebidas(), pendentes=[
        {"chave": chave(5), "manifestada": True}, {"chave": chave(6), "manifestada": True}], pdf=False)
    assert "632 Solicitação fora de prazo" in r.aviso and r.resumos == 0
    assert r.notas[chave(5)].para_portal()["xml_fora_prazo"]
    assert r.notas[chave(6)].completa


@pytest.mark.parametrize("retorno", ["632", "137", "timeout"])
def test_fila_por_chave_avanca_entre_rodadas_sem_ultrapassar_cota(tmp_path, monkeypatch, retorno):
    amb = AmbienteFalso({}, por_chave={chave(21): proc_nfe(21)})
    post = amb.post
    chamadas = []

    def responder(url, data, headers, timeout):
        pedido = re.search(rb"<chNFe>(\d{44})</chNFe>", data)
        if pedido:
            c = pedido[1].decode()
            chamadas.append(c)
            if c != chave(21) and retorno == "632":
                return Resposta(ret_dist("632", 0, 0, motivo="Solicitação fora de prazo"))
            if retorno == "timeout" and c == chave(1):
                raise TimeoutError("Resposta interrompida")
        return post(url, data, headers, timeout)

    monkeypatch.setattr(amb, "post", responder)
    fila = {chave(i): {"chave": chave(i), "manifestada": True} for i in range(1, 22)}
    nunca_consultada = -1
    tentadas = {}
    ordem = list(fila)
    rodadas = []
    for rodada in range(3):
        pendentes = [fila[c] for c in ordem if c in fila]
        chamadas.clear()
        r = nfe.monitorar(_cliente(amb), 40, tmp_path, contexto_recebidas(), pendentes=pendentes, pdf=False, max_por_chave=50)
        rodadas.append(chamadas.copy())
        for nota in r.notas.values():
            dados = nota.para_portal()
            if dados.get("xml_consultado"):
                tentadas[nota.chave] = rodada
            if nota.completa or dados.get("xml_fora_prazo"):
                fila.pop(nota.chave)
        ordem.sort(key=lambda c: tentadas.get(c, nunca_consultada))
        assert len(chamadas) <= nfe.LIMITE_CONSULTAS_PONTUAIS

    assert chave(21) not in rodadas[0] and chave(21) in rodadas[1]
    assert chave(21) not in fila
    if retorno == "632":
        assert rodadas == [[chave(i) for i in range(1, 21)], [chave(21)], []]
    if retorno == "timeout":
        assert rodadas[0] == [chave(1)]  # uma única chamada HTTP mesmo se a resposta se perder


def test_manifestacao_final_anterior_libera_o_xml(tmp_path, certificado):
    """655: a empresa já confirmou a operação por outro sistema; o robô busca o XML pela chave mesmo assim."""
    pfx, _, _ = certificado
    amb = AmbienteFalso({}, por_chave={chave(5): proc_nfe(5)}, ciencia_cstat="655")
    r = nfe.monitorar(_cliente(amb, pfx), 40, tmp_path, contexto_recebidas(), pendentes=[{"chave": chave(5), "manifestada": False}])
    assert r.notas[chave(5)].completa and not r.aviso and r.resumos == 0


def test_ciencia_desligada_avisa_os_resumos_antigos(tmp_path):
    amb = AmbienteFalso({})
    r = nfe.monitorar(_cliente(amb), 40, tmp_path, contexto_recebidas(), ciencia=False,
                      pendentes=[{"chave": chave(5), "manifestada": False}])
    assert not amb.eventos and "desligada" in r.aviso and r.resumos == 1


def test_assinatura_confere_num_verificador_xmldsig_independente(certificado):
    """O XMLDSig do evento é aceito por um verificador que canonicaliza o documento inteiro (como a SEFAZ).
    Antes, o C14N do SignedInfo saía com xmlns="" em <Transforms> e a SEFAZ recusava com 297."""
    from lxml import etree
    _, chave_priv, cert = certificado
    xml = nfe.assinar(nfe.evento_ciencia(DEST, chave(2)), chave_priv, cert)
    assert b'xmlns=""' not in xml
    raiz = etree.fromstring(xml)
    d = {"ds": "http://www.w3.org/2000/09/xmldsig#"}
    si = raiz.find(".//ds:SignedInfo", d)
    esperado = (b'<SignedInfo xmlns="http://www.w3.org/2000/09/xmldsig#"><CanonicalizationMethod Algorithm='
                b'"http://www.w3.org/TR/2001/REC-xml-c14n-20010315"></CanonicalizationMethod>')
    assert nfe._c14n(si).startswith(esperado) and b'<Transforms><Transform Algorithm' in nfe._c14n(si)
    signxml = pytest.importorskip("signxml")
    from cryptography.hazmat.primitives.serialization import Encoding
    cfg = signxml.SignatureConfiguration(signature_methods=frozenset({signxml.SignatureMethod.RSA_SHA1}),
                                         digest_algorithms=frozenset({signxml.DigestAlgorithm.SHA1}))
    signxml.XMLVerifier().verify(xml, x509_cert=cert.public_bytes(Encoding.PEM).decode(), expect_config=cfg)


def test_erro_numa_pagina_seguinte_preserva_o_avanco_das_anteriores(tmp_path):
    """Página 1 gravada (NSU 0->2) e a 2 falha: o cursor devolvido é 2, não o original (evita 656 por repetição)."""
    amb = AmbienteFalso({0: ret_dist("138", 2, 9, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1)),
                                                    doczip(2, "procNFe_v4.00.xsd", proc_nfe(2))]),
                         2: ret_dist("589", 2, 9, motivo="falha passageira")})
    r = nfe.monitorar(_cliente(amb), 0, tmp_path, contexto_recebidas())
    assert r.ult_nsu == 2 and r.novas_completas == 2
    assert "leitura parou no NSU 2" in r.aviso and r.espera_minutos == 61


def test_nota_que_nao_grava_nao_avanca_o_nsu(tmp_path, monkeypatch):
    """Falha de gravação da nota do NSU 2: o cursor fica em 1 e a nota volta na rodada seguinte (antes sumia)."""
    amb = AmbienteFalso({0: ret_dist("138", 3, 3, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1)),
                                                    doczip(2, "procNFe_v4.00.xsd", proc_nfe(2)),
                                                    doczip(3, "procNFe_v4.00.xsd", proc_nfe(3))])})
    original = nfe.salvar_nota

    def falha_na_segunda(destino, contexto, nota, xml, pdf=True):
        if nota.chave == chave(2):
            raise OSError("disco cheio")
        return original(destino, contexto, nota, xml, pdf)

    monkeypatch.setattr(nfe, "salvar_nota", falha_na_segunda)
    r = nfe.monitorar(_cliente(amb), 0, tmp_path, contexto_recebidas())
    assert r.ult_nsu == 1 and r.novas_completas == 1
    assert "NSU 2 não pôde ser gravado" in r.aviso
    monkeypatch.setattr(nfe, "salvar_nota", original)  # disco liberado: a rodada seguinte recomeça no NSU 2
    amb.lotes[1] = ret_dist("138", 3, 3, [doczip(2, "procNFe_v4.00.xsd", proc_nfe(2)),
                                           doczip(3, "procNFe_v4.00.xsd", proc_nfe(3))])
    r2 = nfe.monitorar(_cliente(amb), r.ult_nsu, tmp_path, contexto_recebidas())
    assert r2.ult_nsu == 3 and r2.novas_completas == 2


def test_documento_ilegivel_do_ambiente_nacional_aparece_no_aviso(tmp_path):
    ruim = ret_dist("138", 2, 2, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1))]).replace(
        b"</retDistDFeInt>", b'<loteDistDFeInt><docZip NSU="2" schema="procNFe_v4.00.xsd">@@@</docZip></loteDistDFeInt></retDistDFeInt>')
    r = nfe.monitorar(_cliente(AmbienteFalso({0: ruim})), 0, tmp_path, contexto_recebidas())
    assert r.novas_completas == 1 and "1 documento(s) ilegível(is)" in r.aviso


def test_docZip_com_espacos_e_quebras_de_linha_e_lido(tmp_path):
    base = ret_dist("138", 1, 1, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(1))])
    espacado = re.sub(rb"(<docZip[^>]*>)([^<]+)", lambda m: m.group(1) + b"\n  " + m.group(2)[:20] + b"\n " + m.group(2)[20:] + b"\n", base)
    r = nfe.monitorar(_cliente(AmbienteFalso({0: espacado})), 0, tmp_path, contexto_recebidas())
    assert r.novas_completas == 1 and "ilegível" not in r.aviso


# ---------------------------------------------------------------- Erro 9: AC intermediária pelo AIA
def _cadeia_de_teste(com_aia=True):
    """Raiz -> intermediária -> site, tudo de mentira. A intermediária fica num 'servidor' que só o AIA conhece."""
    import datetime as dt

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import AuthorityInformationAccessOID, NameOID

    def nome(cn):
        return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])

    def emitir(cn, chave, emissor_nome, chave_emissora, aia=None):
        agora = dt.datetime.now(dt.timezone.utc)
        b = (x509.CertificateBuilder().subject_name(nome(cn)).issuer_name(emissor_nome).public_key(chave.public_key())
             .serial_number(x509.random_serial_number()).not_valid_before(agora - dt.timedelta(days=1))
             .not_valid_after(agora + dt.timedelta(days=30)))
        if aia:
            b = b.add_extension(x509.AuthorityInformationAccess([x509.AccessDescription(
                AuthorityInformationAccessOID.CA_ISSUERS, x509.UniformResourceIdentifier(aia))]), critical=False)
        return b.sign(chave_emissora, hashes.SHA256())

    k_raiz, k_ac, k_site = (rsa.generate_private_key(65537, 2048) for _ in range(3))
    raiz = emitir("Raiz de Teste", k_raiz, nome("Raiz de Teste"), k_raiz)
    ac = emitir("AC de Teste", k_ac, nome("Raiz de Teste"), k_raiz)
    site = emitir("www.exemplo.test", k_site, nome("AC de Teste"), k_ac, aia="http://ac.exemplo.test/ac.crt" if com_aia else None)
    return raiz, ac, site


def test_erro_9_completa_a_cadeia_pelo_aia_e_guarda_so_a_intermediaria(tmp_path):
    from cryptography.hazmat.primitives.serialization import Encoding
    raiz, ac, site = _cadeia_de_teste()
    baixados = []
    arq = nfe.cadeia_do_site("www.exemplo.test", tmp_path, None,
                             baixar=lambda url: baixados.append(url) or ac.public_bytes(Encoding.DER),
                             ler_cert=lambda h: site.public_bytes(Encoding.PEM), conferir=lambda h, a: True)
    assert baixados == ["http://ac.exemplo.test/ac.crt"]
    guardado = nfe.ler_certificados(arq.read_bytes())
    assert [c.subject.rfc4514_string() for c in guardado] == ["CN=AC de Teste"], "só a intermediária; nunca a raiz"
    assert raiz.public_bytes(Encoding.PEM) not in arq.read_bytes()
    assert nfe.cadeia_do_site("www.exemplo.test", tmp_path, None, baixar=lambda u: 1 / 0, ler_cert=lambda h: 1 / 0) == arq  # cache de 30 dias


def test_erro_9_nao_usa_a_cadeia_que_nao_fecha_numa_raiz_confiavel(tmp_path):
    from cryptography.hazmat.primitives.serialization import Encoding
    _, ac, site = _cadeia_de_teste()
    arq = nfe.cadeia_do_site("www.exemplo.test", tmp_path, None, baixar=lambda url: ac.public_bytes(Encoding.DER),
                             ler_cert=lambda h: site.public_bytes(Encoding.PEM), conferir=lambda h, a: False)
    assert arq is None and not list(tmp_path.glob("aia-*"))


def test_erro_9_sem_aia_ou_com_download_que_falha_nao_quebra_a_rodada(tmp_path):
    from cryptography.hazmat.primitives.serialization import Encoding
    _, ac, site = _cadeia_de_teste()
    _, _, sem_aia = _cadeia_de_teste(com_aia=False)
    assert nfe.cadeia_do_site("a.test", tmp_path, None, baixar=lambda u: b"", ler_cert=lambda h: sem_aia.public_bytes(Encoding.PEM),
                              conferir=lambda h, a: True) is None
    def cai(url):
        raise OSError("sem rede")
    assert nfe.cadeia_do_site("b.test", tmp_path, None, baixar=cai, ler_cert=lambda h: site.public_bytes(Encoding.PEM),
                              conferir=lambda h, a: True) is None
    assert nfe.cadeia_do_site("c.test", tmp_path, None, baixar=lambda u: ac.public_bytes(Encoding.DER),
                              ler_cert=lambda h: (_ for _ in ()).throw(OSError("sem rede")), conferir=lambda h, a: True) is None


def test_erro_9_aia_em_pkcs7_tambem_funciona(tmp_path):
    from cryptography.hazmat.primitives.serialization import Encoding, pkcs7
    _, ac, site = _cadeia_de_teste()
    p7c = pkcs7.serialize_certificates([ac], Encoding.DER)
    arq = nfe.cadeia_do_site("www.exemplo.test", tmp_path, None, baixar=lambda url: p7c,
                             ler_cert=lambda h: site.public_bytes(Encoding.PEM), conferir=lambda h, a: True)
    assert arq is not None and len(nfe.ler_certificados(arq.read_bytes())) == 1


def test_erro_9_nao_baixa_ac_de_destino_interno():
    import pytest
    for url in ("http://127.0.0.1/ac.crt", "http://169.254.169.254/latest/meta-data/", "http://10.0.0.5/ac.crt"):
        with pytest.raises(ValueError):
            nfe._baixar_ac(url)


def test_erro_9_aia_que_nao_e_endereco_nao_derruba_a_busca():
    import datetime as dt

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import AuthorityInformationAccessOID, NameOID
    chave = rsa.generate_private_key(65537, 2048)
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "x")])
    agora = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(chave.public_key())
            .serial_number(1).not_valid_before(agora).not_valid_after(agora + dt.timedelta(days=1))
            .add_extension(x509.AuthorityInformationAccess([
                x509.AccessDescription(AuthorityInformationAccessOID.CA_ISSUERS, x509.DirectoryName(nome)),
                x509.AccessDescription(AuthorityInformationAccessOID.CA_ISSUERS, x509.UniformResourceIdentifier("http://ac.exemplo.test/ac.crt"))]), critical=False)
            .sign(chave, hashes.SHA256()))
    assert nfe._endereco_do_emissor(cert) == "http://ac.exemplo.test/ac.crt"
