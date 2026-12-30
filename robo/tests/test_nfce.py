"""Monitor NFC-e: descoberta pela numeração na SVRS, situação, documentos e o que vai para o portal, com uma SVRS
de mentira (os números, as chaves e as datas imitam o caso real do RN de novembro de 2026, com CNPJ fictício)."""
import re

import pytest

import nfce
from armazenamento import ContextoArmazenamento, abrir_empresa
from test_nfse import _pfx, chaves  # noqa: F401 (fixture)

CNPJ = "11222333000181"
ORG = "00000000-0000-4000-8000-000000000001"
OUTRA_ORG = "00000000-0000-4000-8000-000000000002"


def chave(numero: int, aamm: str = "2611", serie: str = "001", tp: str = "1", cnpj: str = CNPJ) -> str:
    corpo = f"24{aamm}{cnpj}65{serie}{numero:09d}{tp}{(numero * 7919) % 99_999_999:08d}"
    return corpo + nfce.dv(corpo)


class Resposta:
    def __init__(self, conteudo: bytes, status: int = 200):
        self.content = conteudo
        self.status_code = status


def _ret(cstat: str, motivo: str, enviada: str, prot: str = "", receb: str = "") -> bytes:
    p = (f"<protNFe><infProt><chNFe>{enviada}</chNFe><dhRecbto>{receb}</dhRecbto><nProt>{prot}</nProt>"
         f"<cStat>{cstat}</cStat></infProt></protNFe>") if prot else ""
    return (f'<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope"><soap:Body><retConsSitNFe versao="4.00">'
            f"<tpAmb>1</tpAmb><cStat>{cstat}</cStat><xMotivo>{motivo}</xMotivo><dhRecbto>2026-12-01T10:00:00-03:00</dhRecbto>"
            f"<chNFe>{enviada}</chNFe>{p}</retConsSitNFe></soap:Body></soap:Envelope>").encode()


class SvrsFalsa:
    """Notas por número; a chave errada no cNF volta 613 com a verdadeira, número sem nota volta 217."""

    def __init__(self, notas: dict[int, dict], parar_em: int | None = None):
        self.notas = notas              # número -> {"chave", "situacao", "receb"}
        self.parar_em = parar_em        # 656 a partir desta consulta
        self.pedidos: list[str] = []

    def post(self, url, data, headers, timeout):
        enviada = re.search(r"<chNFe>(\d{44})</chNFe>", data.decode()).group(1)
        self.pedidos.append(enviada)
        if self.parar_em and len(self.pedidos) >= self.parar_em:
            return Resposta(_ret("656", "Rejeicao: Consumo Indevido", enviada))
        n = self.notas.get(int(enviada[25:34]))
        if not n:
            return Resposta(_ret("217", "Rejeicao: NF-e nao consta na base de dados da SEFAZ", enviada))
        if n["chave"] == enviada:
            cstat = "101" if n.get("situacao") == "cancelada" else "100"
            return Resposta(_ret(cstat, "Autorizado o uso da NF-e", enviada, prot=f"2242604{int(enviada[25:34]):08d}",
                                 receb=n.get("receb", "2026-11-18T15:55:12-03:00")))
        return Resposta(_ret("613", "Rejeicao: Chave de Acesso difere da existente em BD Rejeicao: Codigo Numerico informado "
                                    f"na Chave de Acesso difere do Codigo Numerico da NF-e [{n['chave']}]", enviada))


def _cliente(svrs, limite=500):
    return nfce.ClienteSvrs(svrs, intervalo=0, limite=limite, dormir=lambda s: None)


def _novembro():
    """2560 a 2571 de outubro, 2572 a 2583 de novembro, 2579 vago e 2566 emitida em 12/11 entre a 2577 e a 2578."""
    notas = {}
    for n in range(2560, 2584):
        if n == 2579:
            continue
        nov = n >= 2572 or n == 2566
        dia = {2566: "12T13:46:09"}.get(n, f"{(n % 27) + 1:02d}T10:00:00")
        notas[n] = {"chave": chave(n, "2611" if nov else "2610"), "receb": f"2026-{'11' if nov else '10'}-{dia}-03:00"}
    notas[2577]["receb"] = "2026-11-12T07:16:49-03:00"
    notas[2578]["receb"] = "2026-11-12T14:02:40-03:00"
    return notas


def test_chave_dv_confere_com_o_manual_e_cnf_inventado_mantem_o_resto():
    k = "52060433009911002506550120000007800267301615"
    assert nfce.dv(k[:43]) == k[43] and nfce.chave_valida(k)
    nova = nfce.montar(chave(2581), "001", 2582, cnf=123)
    assert nova[:25] == chave(2581)[:25] and nova[25:34] == "000002582" and nova[35:43] == "00000123" and nfce.chave_valida(nova)


def test_respostas_da_svrs():
    real = chave(2581)
    r = nfce.ler_resposta(_ret("613", f"Rejeicao ... [{real}]", nfce.montar(real, "001", 2581, cnf=1)), nfce.montar(real, "001", 2581, cnf=1))
    assert r.cstat == "613" and r.chave == real
    r = nfce.ler_resposta(_ret("100", "Autorizado", real, prot="224260424785506", receb="2026-11-18T15:55:12-03:00"), real)
    assert (r.chave, r.protocolo, r.recebimento) == (real, "224260424785506", "2026-11-18T15:55:12-03:00")
    assert nfce.ler_resposta(_ret("217", "nao consta", real), real).chave == ""
    # chave de outra nota no texto (número diferente) não vale como resposta
    assert nfce.ler_resposta(_ret("613", f"[{chave(9)}]", real), real).chave == ""
    with pytest.raises(nfce.Pausa):
        nfce.ler_resposta(_ret("656", "Consumo indevido", real), real)


def test_primeira_rodada_acha_a_competencia_inteira_com_o_numero_fora_da_sequencia():
    svrs = SvrsFalsa(_novembro())
    s = nfce.EstadoSerie("001", chave(2581))
    nfce.descobrir(_cliente(svrs), s, historico=30, tolerancia=5)
    assert set(range(2560, 2584)) - {2579} <= set(s.achadas)
    assert s.vagos == [2579] and s.maior_numero == 2583 and s.menor_consultado == 2551
    assert s.achadas[2566][2:6] == "2611"  # o mês verdadeiro vem dentro da chave devolvida


def test_segunda_rodada_nao_repete_o_que_ja_conhece_e_acha_o_vago_reaproveitado():
    notas = _novembro()
    svrs = SvrsFalsa(notas)
    conhecidos = set(range(2551, 2584)) & set(notas)
    s = nfce.EstadoSerie("001", chave(2581), maior_numero=2583, menor_consultado=2551, vagos=[2579], conhecidos=conhecidos)
    notas[2579] = {"chave": chave(2579), "receb": "2026-11-29T09:00:00-03:00"}
    notas[2584] = {"chave": chave(2584), "receb": "2026-11-30T09:00:00-03:00"}
    nfce.descobrir(_cliente(svrs), s, historico=30, tolerancia=5)
    assert set(s.achadas) == {2579, 2584} and s.reaproveitadas == {2579} and s.vagos == []
    assert len(svrs.pedidos) == 7  # o vago e da 2584 até cinco números seguidos sem nota


def test_656_para_a_rodada_e_guarda_o_progresso():
    svrs = SvrsFalsa(_novembro(), parar_em=8)
    s = nfce.EstadoSerie("001", chave(2581))
    with pytest.raises(nfce.Pausa):
        nfce.descobrir(_cliente(svrs), s, historico=30)
    # sete consultas respondidas (2580 a 2574); a oitava, 656, não conta como consultada
    assert s.menor_consultado == 2574 and {2580, 2578, 2577, 2576, 2575, 2574} <= set(s.achadas) and s.maior_numero == 2581


def _modelo_xml() -> bytes:
    return (f'<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00"><NFe><infNFe Id="NFe{chave(1)}" versao="4.00">'
            '<ide><cUF>24</cUF><natOp>VENDA CONSUMIDOR FINAL</natOp><mod>65</mod><idDest>1</idDest><cMunFG>2408102</cMunFG><tpImp>4</tpImp>'
            '<indFinal>1</indFinal><indPres>1</indPres><indIntermed>0</indIntermed><procEmi>0</procEmi><verProc>1.0</verProc></ide>'
            f'<emit><CNPJ>{CNPJ}</CNPJ><xNome>LOJA EXEMPLO</xNome><CRT>1</CRT></emit>'
            '<det nItem="1"><imposto><ICMS><ICMSSN102><orig>0</orig><CSOSN>102</CSOSN></ICMSSN102></ICMS></imposto></det>'
            '<pag><detPag><tPag>18</tPag><vPag>1</vPag></detPag></pag></infNFe></NFe><protNFe/></nfeProc>').encode()


def _dados_pdf(ch: str, total: float = 320.0) -> dict:
    return {"chave": ch, "numero": str(int(ch[25:34])), "serie": "001",
            "emitente": {"razao_social": "LOJA EXEMPLO", "cnpj": CNPJ, "ie": "", "endereco": ""},
            "destinatario": {"nome": "", "cpf_cnpj": "", "endereco": ""},
            "itens": [{"item": 1, "codigo": "1995", "descricao": "JUNTA CAB", "cfop": "5102", "ncm": "84842000", "cst_csosn": "102",
                       "quantidade": 1.0, "unidade": "UND", "valor_unitario": total, "bc_icms": 0, "aliquota_icms": 0,
                       "valor_icms": 0, "valor_total": total}],
            "bc_icms": 0, "icms": 0, "bc_st": 0, "icms_st": 0, "descontos": 0.0, "valor_nota": total, "valor_pago": total,
            "pagamentos": [{"forma": "Dinheiro", "valor": total}], "emissao": "18/11/2026 15:55:12",
            "autorizacao": "18/11/2026 15:55:12", "protocolo": f"2242604{int(ch[25:34]):08d}", "situacao": "Autorizada", "nao_lidas": [],
            "conferencia": []}


def test_rodada_completa_com_documentos(tmp_path, monkeypatch):
    import nfce_rn_consulta as rn
    notas = {2581: {"chave": chave(2581)}, 2582: {"chave": chave(2582), "receb": "2026-11-25T07:22:42-03:00"},
             2583: {"chave": chave(2583), "situacao": "cancelada", "receb": "2026-11-27T08:53:48-03:00"}}
    svrs = SvrsFalsa(notas)
    pedidos_web = []
    monkeypatch.setattr(rn, "abrir_por_chave", lambda ch, captcha, **kw: (pedidos_web.append(ch) or "", b"%PDF-1.4 falso", "ok"))
    monkeypatch.setattr(rn, "ler_pdf", lambda pdf: _dados_pdf(pedidos_web[-1]))
    monkeypatch.setattr(rn, "danfce_bobina", lambda d: b"%PDF-1.4 bobina")
    empresa = {"id": "x", "org_id": ORG, "nome": "Loja Exemplo", "cnpj": CNPJ, "codigo": "7", "danfe": True, "reconsultar": True,
               "xml_referencia": _modelo_xml().decode(), "series": [{"serie": "001", "chave_referencia": chave(2581)}],
               "conhecidos": {}, "documentos": [], "situacao": []}
    r = nfce.monitorar(_cliente(svrs), empresa, tmp_path, {"historico": 3, "tolerancia": 2}, captcha=object())
    p = r.para_portal()
    assert p["status"] == "ok" and p["reconsultado"] is True
    por_numero = {n["numero"]: n for n in p["notas"]}
    assert set(por_numero) == {2581, 2582, 2583}
    assert por_numero[2583]["situacao"] == "cancelada" and 2583 not in [int(c[25:34]) for c in pedidos_web]
    assert por_numero[2581]["protocolo"] == "224260400002581" and por_numero[2581]["pdf_sefaz"] and por_numero[2581]["danfce"]
    assert "<nProt>224260400002581</nProt>" in por_numero[2581]["xml_importacao"] and por_numero[2581]["conferencia"] == ""
    identidade = ContextoArmazenamento("portal", ORG, "nfce_monitor", "cnpj", CNPJ, "Loja Exemplo", "7")
    with abrir_empresa(tmp_path, identidade, somente_leitura=True) as raiz:
        pasta = raiz / "112026" / nfce.PASTA_EMITIDAS
    assert (pasta / f"{chave(2581)}_sefaz.pdf").exists() and (pasta / f"{chave(2581)}_bobina.pdf").exists()
    assert (pasta / f"{chave(2581)}-nfce.xml").exists()
    assert p["series"] == [{"serie": "001", "maior_numero": 2583, "menor_consultado": 2578, "vagos": [], "vagos_estado": {}}]
    assert "3 NFC-e nova(s)" in p["mensagem"] and "2 DANFE(s) baixado(s)" in p["mensagem"]


def _reconsulta(notas, documentos=()):
    return {"id": "x", "org_id": ORG, "nome": "Loja Exemplo", "cnpj": CNPJ, "codigo": "7", "danfe": True, "xml_referencia": _modelo_xml().decode(),
            "series": [{"serie": "001", "chave_referencia": chave(2581)}], "conhecidos": {"001": [int(c[25:34]) for c in notas]},
            "documentos": [{"chave": c} for c in documentos], "situacao": [{"chave": c, "pendente": p} for c, p in notas.items()]}


def test_conferir_a_situacao_nao_baixa_de_novo_o_documento_que_ja_existe(tmp_path, monkeypatch):
    """Cada PDF custa um captcha. A nota sem documento vem na lista de documentos do banco; a que estava pendente, não."""
    lidas = []
    monkeypatch.setattr(nfce, "baixar_documentos", lambda nota, *a, **k: lidas.append(nota.chave) or "")
    svrs = SvrsFalsa({n: {"chave": chave(n)} for n in (2579, 2580, 2581)})
    empresa = _reconsulta({chave(2579): True, chave(2580): False, chave(2581): False}, [chave(2581)])
    r = nfce.monitorar(_cliente(svrs), empresa, tmp_path, {"historico": 0, "tolerancia": 1}, captcha=object())
    assert set(r.notas) == {chave(n) for n in (2579, 2580, 2581)} and sorted(lidas) == [chave(2579), chave(2581)]


@pytest.mark.parametrize("referencia", ["<nfeProc><quebrado", "<nfeProc/>", _modelo_xml().decode().replace(CNPJ, "99999999000191"),
                                        _modelo_xml().decode().replace(CNPJ, CNPJ[:8] + "000299")])
def test_xml_de_referencia_invalido_nao_gasta_captcha_ate_ser_trocado(tmp_path, monkeypatch, referencia):
    """Sem modelo não há XML a montar: o banco ofereceria as mesmas notas de novo, e cada leitura é paga."""
    lidas = []
    monkeypatch.setattr(nfce, "baixar_documentos", lambda nota, *a, **k: lidas.append(nota.chave) or "")
    empresa = _reconsulta({}, [chave(n) for n in range(2000, 2030)]) | {"xml_referencia": referencia}
    r = nfce.monitorar(_cliente(SvrsFalsa({})), empresa, tmp_path, {"historico": 0, "tolerancia": 1}, captcha=object())
    assert (lidas, r.status, r.espera_minutos) == ([], "ok", 0)
    assert "XML de referência inválido" in r.mensagem and "Envie outro" in r.mensagem


def test_autorizada_que_a_sefaz_recusa_conta_como_conferida_e_a_sem_resposta_nao(tmp_path, monkeypatch):
    """Sem isto ela volta sempre na frente da fila e prende a conferência das outras. O banco não rebaixa a situação."""
    lidas = []
    monkeypatch.setattr(nfce, "baixar_documentos", lambda nota, *a, **k: lidas.append(nota.chave) or "")
    respostas = {chave(2578): "236", chave(2579): "236", chave(2580): "108", chave(2581): "100"}
    cliente = _cliente(SvrsFalsa({}))
    monkeypatch.setattr(cliente, "situacao", lambda c: nfce.Resposta(respostas[c], "x"))
    pedidas = {c: c == chave(2578) for c in respostas}  # a 2578 estava pendente e assim continua
    r = nfce.monitorar(cliente, _reconsulta(pedidas, [chave(2579)]), tmp_path, {"historico": 0, "tolerancia": 0}, captcha=object())
    assert {c: (n.situacao, n.situacao_consultada) for c, n in r.notas.items()} == {
        chave(2578): ("pendente", True), chave(2579): ("autorizada", True), chave(2581): ("autorizada", True)}
    assert lidas == [chave(2579)]


class SvrsRecusa(SvrsFalsa):
    """Responde `cstat` às chaves de `quais`, a partir da consulta `desde`. Sem `quais`, a todas."""

    def __init__(self, notas, cstat, quais=(), desde=1):
        super().__init__(notas)
        self.cstat, self.quais, self.desde = cstat, quais, desde

    def post(self, url, data, headers, timeout):
        r, enviada = super().post(url, data, headers, timeout), self.pedidos[-1]
        return Resposta(_ret(self.cstat, "Rejeicao: motivo da recusa.", enviada)) if len(self.pedidos) >= self.desde and (not self.quais or enviada in self.quais) else r


@pytest.mark.parametrize(("desde", "conferidas", "provas"), [(1, 0, 3), (4, 3, 1)])  # sem nenhuma resposta na rodada, a prova usa até três notas
def test_recusa_que_vem_em_todas_e_do_servico_e_nao_da_nota_por_conferida(tmp_path, desde, conferidas, provas):
    """286: o certificado não pôde ser verificado. Sem isto o pedido fechava, e um cancelamento deixava de ser visto em silêncio."""
    notas = {n: {"chave": chave(n)} for n in range(2572, 2582)}
    svrs = SvrsRecusa(notas, "286", desde=desde)
    empresa = _reconsulta({n["chave"]: False for n in notas.values()}) | {"reconsultar": True, "danfe": False}
    r = nfce.monitorar(_cliente(svrs), empresa, tmp_path, {"historico": 0, "tolerancia": 0})
    assert (r.status, r.espera_minutos, r.reconsultado, sum(n.situacao_consultada for n in r.notas.values())) == ("erro", 61, False, conferidas)
    assert "recusou as consultas (Rejeicao: motivo da recusa)" in r.mensagem and "286" not in r.mensagem and len(svrs.pedidos) == conferidas + 1 + provas


def test_recusa_geral_na_busca_nao_da_numero_por_vago(tmp_path):
    svrs = SvrsRecusa({}, "286")
    r = nfce.monitorar(_cliente(svrs), _reconsulta({}) | {"danfe": False}, tmp_path, {"historico": 20, "tolerancia": 5})
    assert r.status == "erro" and not r.series[0].vagos and not any(n.situacao_consultada for n in r.notas.values()) and len(svrs.pedidos) == 2


@pytest.mark.parametrize("recusadas", [(2579, 2580), (2581,)])  # a 2581 é a referência da série
def test_recusa_de_algumas_chaves_nao_para_as_outras(tmp_path, recusadas):
    notas = {n: {"chave": chave(n)} for n in (2578, 2579, 2580, 2581)}
    svrs = SvrsRecusa(notas, "619", {chave(n) for n in recusadas})
    empresa = _reconsulta({n["chave"]: False for n in notas.values()}) | {"reconsultar": True, "danfe": False}
    r = nfce.monitorar(_cliente(svrs), empresa, tmp_path, {"historico": 0, "tolerancia": 0})
    assert (r.status, r.reconsultado) == ("ok", True) and all(n.situacao_consultada and n.situacao == "autorizada" for n in r.notas.values())
    assert len(svrs.pedidos) == 5, "uma prova para as duas recusas seguidas"


class SvrsPorChave(SvrsFalsa):
    """`codigos`: recusa por chave. `geral`: a partir de tal consulta, a mesma recusa para todas."""

    def __init__(self, notas, codigos, geral=(10**6, "")):
        super().__init__(notas)
        self.codigos, self.geral = codigos, geral

    def post(self, url, data, headers, timeout):
        r, enviada = super().post(url, data, headers, timeout), self.pedidos[-1]
        cstat = self.geral[1] if len(self.pedidos) >= self.geral[0] else self.codigos.get(enviada)
        return Resposta(_ret(cstat, "Rejeicao: motivo da recusa.", enviada)) if cstat else r


@pytest.mark.parametrize("da_referencia", ["526", "236", "619", "598"])
def test_referencia_recusada_nao_prende_a_empresa(tmp_path, da_referencia):
    """A chave de referência envelhece e só muda quando alguém envia outro XML: ela sozinha não pode dizer que o serviço recusa tudo."""
    notas = {n: {"chave": chave(n)} for n in range(2570, 2582)}
    svrs = SvrsPorChave(notas, {chave(2570): "619", chave(2581): da_referencia})
    empresa = _reconsulta({chave(n): n == 2570 for n in range(2570, 2581)}) | {"reconsultar": True, "danfe": False}
    r = nfce.monitorar(_cliente(svrs), empresa, tmp_path, {"historico": 0, "tolerancia": 0})
    assert (r.status, r.reconsultado, sum(n.situacao_consultada for n in r.notas.values())) == ("ok", True, 12)


@pytest.mark.parametrize(("da_referencia", "status"), [("526", "ok"), ("280", "erro")])
def test_sem_outra_nota_conhecida_so_a_recusa_da_propria_chave_mostra_que_o_servico_responde(tmp_path, da_referencia, status):
    """526 é daquela chave, com certeza. Dois códigos desconhecidos diferentes não provam nada: 280 e 286 são os dois do certificado."""
    svrs = SvrsPorChave({2581: {"chave": chave(2581)}}, {chave(2570): "286", chave(2581): da_referencia})
    empresa = _reconsulta({chave(2570): True}) | {"danfe": False}
    r = nfce.monitorar(_cliente(svrs), empresa, tmp_path, {"historico": 0, "tolerancia": 0})
    assert (r.status, chave(2570) in {c for c, n in r.notas.items() if n.situacao_consultada}) == (status, status == "ok")


def test_a_prova_usa_as_outras_notas_e_nao_as_que_acabam_de_ser_recusadas(tmp_path):
    notas = {n: {"chave": chave(n)} for n in range(2570, 2582)}
    svrs = SvrsPorChave(notas, {chave(n): "619" for n in (2570, 2571, 2581)})
    empresa = _reconsulta({chave(n): n < 2572 for n in range(2570, 2581)}) | {"danfe": False}
    r = nfce.monitorar(_cliente(svrs), empresa, tmp_path, {"historico": 0, "tolerancia": 0})
    assert r.status == "ok" and all(n.situacao_consultada for n in r.notas.values())


@pytest.mark.parametrize(("isolada", "geral"), [("286", 6), ("619", 4)])  # outro código é outra sequência, mesmo logo em seguida
def test_recusa_isolada_que_vira_geral_no_meio_para_a_rodada(tmp_path, isolada, geral):
    notas = {n: {"chave": chave(n)} for n in range(2560, 2582)}
    svrs = SvrsPorChave(notas, {chave(2561): isolada}, (geral, "286"))
    empresa = _reconsulta({n["chave"]: False for n in notas.values()}) | {"reconsultar": True, "danfe": False}
    r = nfce.monitorar(_cliente(svrs), empresa, tmp_path, {"historico": 0, "tolerancia": 0})
    assert (r.status, r.espera_minutos, r.reconsultado) == ("erro", 61, False)
    assert sorted(c for c, n in r.notas.items() if n.situacao_consultada) == [chave(n) for n in range(2560, 2558 + geral)], "só as respondidas antes"


def test_recusa_que_vira_geral_na_busca_nao_da_numero_por_vago(tmp_path):
    notas = {n: {"chave": chave(n)} for n in range(2560, 2582)}
    svrs = SvrsPorChave(notas, {chave(2561): "286"}, (4, "286"))
    r = nfce.monitorar(_cliente(svrs), _reconsulta({chave(2561): True}) | {"danfe": False}, tmp_path, {"historico": 10, "tolerancia": 0})
    respondidos = [n for n, e in r.series[0].vagos_estado.items() if not e.get("novo")]
    assert r.status == "erro" and r.series[0].vagos and not respondidos, "ficam como nunca consultados"


@pytest.mark.parametrize("codigos", [("619",), ("619", "598")])
def test_recusa_seguida_de_muitas_chaves_consulta_pouco_a_mesma(tmp_path, codigos):
    """A SVRS bloqueia por uma hora quem repete a mesma chave muitas vezes."""
    notas = {n: {"chave": chave(n)} for n in range(2480, 2582)}
    svrs = SvrsPorChave(notas, {chave(n): codigos[n % len(codigos)] for n in range(2481, 2581)})
    empresa = _reconsulta({n["chave"]: False for n in notas.values()}) | {"reconsultar": True, "danfe": False}
    r = nfce.monitorar(_cliente(svrs, limite=1000), empresa, tmp_path, {"historico": 0, "tolerancia": 0})
    assert r.reconsultado and max(svrs.pedidos.count(c) for c in set(svrs.pedidos)) <= 1 + 6 * len(codigos)


@pytest.mark.parametrize(("quantas", "fecha", "espera"), [(499, True, 0), (500, False, 15)])
def test_reconsulta_com_a_lista_cheia_do_banco_continua(tmp_path, quantas, fecha, espera):
    notas = {n: {"chave": chave(n)} for n in range(2000, 2000 + quantas)}
    empresa = _reconsulta({n["chave"]: False for n in notas.values()}) | {"reconsultar": True, "danfe": False}
    r = nfce.monitorar(_cliente(SvrsFalsa(notas), limite=1000), empresa, tmp_path, {"historico": 0, "tolerancia": 0})
    assert (r.reconsultado, r.espera_minutos) == (fecha, espera)


def test_nota_a_espera_do_documento_e_cancelada_nesta_rodada_nao_e_baixada(tmp_path, monkeypatch):
    lidas = []
    monkeypatch.setattr(nfce, "baixar_documentos", lambda nota, *a, **k: lidas.append(nota.chave) or "")
    svrs = SvrsFalsa({2580: {"chave": chave(2580), "situacao": "cancelada"}, 2581: {"chave": chave(2581)}})
    empresa = _reconsulta({chave(2580): False, chave(2581): False}, [chave(2580), chave(2581)])
    nfce.monitorar(_cliente(svrs), empresa, tmp_path, {"historico": 0, "tolerancia": 1}, captcha=object())
    assert lidas == [chave(2581)]


@pytest.mark.parametrize(("quantas", "problema", "espera"), [(30, "", 15), (29, "", 0), (30, "não abriu", 0)])
def test_fila_de_documentos_cheia_continua_logo_enquanto_houver_progresso(tmp_path, monkeypatch, quantas, problema, espera):
    monkeypatch.setattr(nfce, "baixar_documentos", lambda nota, *a, **k: problema)
    empresa = _reconsulta({}, [chave(n) for n in range(2000, 2000 + quantas)])
    r = nfce.monitorar(_cliente(SvrsFalsa({})), empresa, tmp_path, {"historico": 0, "tolerancia": 1}, captcha=object())
    assert (r.status, r.espera_minutos) == ("ok", espera)


def test_sem_chave_do_2captcha_entrega_chaves_e_avisa(tmp_path):
    svrs = SvrsFalsa({2581: {"chave": chave(2581)}})
    empresa = {"nome": "Loja", "cnpj": CNPJ, "danfe": True, "series": [{"serie": "001", "chave_referencia": chave(2581)}]}
    p = nfce.monitorar(_cliente(svrs), empresa, tmp_path, {"historico": 0, "tolerancia": 1}).para_portal()
    assert [n["numero"] for n in p["notas"]] == [2581] and "falta a chave do 2Captcha" in p["mensagem"]
    assert "xml_importacao" not in p["notas"][0]  # sem documentos nesta rodada: o banco mantém o que tinha


@pytest.mark.parametrize(("limite", "parar_em", "espera", "status"), [
    (6, None, 15, "ok"),
    (500, 7, 61, "erro"),
])
def test_pausa_persiste_as_descobertas_e_a_retomada_consulta_as_mesmas_chaves(tmp_path, limite, parar_em, espera, status):
    notas = _novembro()
    notas[2579] = {"chave": chave(2579)}
    svrs = SvrsFalsa(notas, parar_em=parar_em)
    empresa = {"nome": "Loja", "cnpj": CNPJ, "danfe": False, "conhecidos": {"001": [2581]},
               "series": [{"serie": "001", "chave_referencia": chave(2581)}]}
    p = nfce.monitorar(_cliente(svrs, limite=limite), empresa, tmp_path, {"historico": 30}).para_portal()
    assert p["status"] == status and p["espera_minutos"] == espera
    assert p["series"][0]["menor_consultado"] == 2575
    assert {n["numero"] for n in p["notas"]} == set(range(2575, 2581))
    assert all(n["situacao"] == "pendente" and not n["situacao_consultada"] for n in p["notas"])

    empresa["series"][0].update(p["series"][0])
    empresa["conhecidos"]["001"] += [n["numero"] for n in p["notas"]]
    empresa["situacao"] = [{**n, "pendente": True} for n in p["notas"]]
    svrs = SvrsFalsa(notas)
    retomada = nfce.monitorar(_cliente(svrs), empresa, tmp_path, {"historico": 30}).para_portal()
    confirmadas = [n for n in retomada["notas"] if n["numero"] in range(2575, 2581)]
    assert len(confirmadas) == 6
    assert all(n["protocolo"] and n["situacao"] == "autorizada" for n in confirmadas)
    assert svrs.pedidos[:6] == [n["chave"] for n in p["notas"]]
    assert not set(svrs.pedidos[:6]).intersection(svrs.pedidos[6:])


def test_documentos_isolam_identidades_e_rejeitam_publicacao_de_reserva_vencida(tmp_path, monkeypatch):
    import nfce_rn_consulta as rn
    pedidos = []
    monkeypatch.setattr(rn, "abrir_por_chave", lambda ch, *a, **k: (pedidos.append(ch), b"PDF", "ok"))
    monkeypatch.setattr(rn, "ler_pdf", lambda pdf: _dados_pdf(pedidos[-1]))
    monkeypatch.setattr(rn, "danfce_bobina", lambda dados: b"bobina")
    outro_cnpj = "19131243000197"
    destinos = [
        ContextoArmazenamento("portal", ORG, "nfce_monitor", "cnpj", CNPJ, "Loja", "7", "Conta / Azul"),
        ContextoArmazenamento("portal", OUTRA_ORG, "nfce_monitor", "cnpj", CNPJ, "Loja", "7", "Conta : Azul"),
        ContextoArmazenamento("portal", ORG, "nfce_monitor", "cnpj", outro_cnpj, "Loja", "7", "Conta / Azul"),
    ]
    legado = tmp_path / "Conta Azul" / "Arquivos baixados" / "7-Loja" / "112026" / nfce.PASTA_EMITIDAS
    legado.mkdir(parents=True)
    legado = legado / f"{chave(2581)}_sefaz.pdf"
    legado.write_bytes(b"original")
    pastas = set()
    for contexto in destinos:
        nota = nfce.NotaNfce(chave(2581, cnpj=contexto.documento), situacao="autorizada")
        assert nfce.baixar_documentos(nota, object(), tmp_path, contexto, None) == ""
        with abrir_empresa(tmp_path, contexto, somente_leitura=True) as raiz:
            pastas.add(raiz)
            assert (raiz / "112026" / nfce.PASTA_EMITIDAS / f"{nota.chave}_sefaz.pdf").read_bytes() == b"PDF"
    assert len(pastas) == 3
    assert legado.read_bytes() == b"original"

    def vencida():
        raise nfce.ReservaNfcePerdida

    nota = nfce.NotaNfce(chave(2582), situacao="autorizada")
    raiz_vencida = tmp_path / "tentativa-vencida"
    with pytest.raises(nfce.ReservaNfcePerdida):
        nfce.baixar_documentos(nota, object(), raiz_vencida, destinos[0], None, confirmar_reserva=vencida)
    assert not raiz_vencida.exists()
    assert not nota.pdf_sefaz


def test_tarefa_do_portal_abre_o_certificado(tmp_path, chaves):  # noqa: F811
    import cripto
    import robo_xml
    privada, publica = chaves
    m = {"id": "n1", "cnpj": CNPJ, "nome": "Loja", "codigo": "", "cuf": "24", "danfe": False, "org_nome": "Contábil",
         "series": [{"serie": "001", "chave_referencia": chave(2581)}], "conhecidos": {},
         "pfx_cifrado": cripto.cifrar_arquivo(_pfx(f"LOJA:{CNPJ}"), publica), "senha_cifrada": cripto.cifrar("1234", publica)}
    cfg = {"pastas": {"destino": str(tmp_path), "por_escritorio": True}, "chaves": {"privada": str(tmp_path / "k.pem")},
           "monitor_nfce": {"intervalo": 0, "historico": 0, "tolerancia": 1}}
    r = robo_xml.executar_nfce(cfg, m, privada, sessao_falsa=SvrsFalsa({2581: {"chave": chave(2581)}}))
    assert r["status"] == "ok" and [n["numero"] for n in r["notas"]] == [2581]
    r = robo_xml.executar_nfce(cfg, {**m, "cuf": "35"}, privada, sessao_falsa=SvrsFalsa({}))
    assert r["status"] == "erro" and "UF de código 35" in r["mensagem"]
