"""NF-e emitidas pelos clientes que chegam ao escritório pelo autXML (Distribuição DF-e com o A1 do escritório),
com um Ambiente Nacional de mentira (CNPJs fictícios)."""
import base64
import gzip

import nfe
import nfe_autxml as ax
from nfce import dv

ESCRITORIO = "44555666000199"
CLIENTE = "11222333000181"
OUTRO = "77888999000155"


def chave(numero: int, cnpj: str = CLIENTE) -> str:
    corpo = f"242611{cnpj}55001{numero:09d}1{numero:08d}"
    return corpo + dv(corpo)


def proc(ch: str, autorizados=(ESCRITORIO,), dest: str = "78592532002015") -> bytes:
    aut = "".join(f"<autXML><CNPJ>{c}</CNPJ></autXML>" if len(c) == 14 else f"<autXML><CPF>{c}</CPF></autXML>"
                  for c in autorizados)
    return (f'<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00"><NFe><infNFe Id="NFe{ch}" versao="4.00">'
            f"<ide><mod>55</mod><serie>1</serie><nNF>{int(ch[25:34])}</nNF><dhEmi>2026-11-30T10:15:00-03:00</dhEmi></ide>"
            f"<emit><CNPJ>{ch[6:20]}</CNPJ><xNome>EMPRESA EXEMPLO</xNome></emit><dest><CNPJ>{dest}</CNPJ></dest>{aut}"
            f"<total><ICMSTot><vNF>10.00</vNF></ICMSTot></total></infNFe></NFe>"
            f"<protNFe><infProt><chNFe>{ch}</chNFe><cStat>100</cStat><nProt>1</nProt></infProt></protNFe></nfeProc>").encode()


def doc(nsu, xml, esquema="procNFe_v4.00.xsd"):
    return nfe.Documento(nsu, esquema, xml)


def test_le_os_autorizados_do_autxml_cnpj_e_cpf():
    assert ax.autorizados(proc(chave(1), autorizados=(ESCRITORIO, "12345678909"))) == {ESCRITORIO, "12345678909"}
    assert ax.autorizados(proc(chave(1), autorizados=())) == set()
    assert ax.autorizados(b"<lixo") == set()


def test_separa_por_cliente_so_as_notas_com_o_escritorio_no_autxml():
    docs = [doc(1, proc(chave(1))),                                   # do cliente, com o escritório: entra
            doc(2, proc(chave(2), autorizados=())),                   # do cliente, sem autXML: não é por aqui
            doc(3, proc(chave(3, OUTRO))),                            # empresa que não é cliente das emitidas
            doc(4, proc(chave(4, ESCRITORIO), autorizados=())),       # nota do próprio escritório
            doc(5, b"<resNFe/>", "resNFe_v1.01.xsd"),                 # resumo: não é autXML
            doc(6, proc(chave(1)))]                                   # repetida: entra uma vez só
    s = ax.separar(docs, ESCRITORIO, {CLIENTE})
    assert list(s.por_cliente) == [CLIENTE]
    assert [n.chave for n in s.por_cliente[CLIENTE]] == [chave(1)]
    assert s.por_cliente[CLIENTE][0].xml == proc(chave(1))
    assert s.de_outras_empresas == {OUTRO: 1}


class AmbienteFalso:
    """Distribuição DF-e de mentira: devolve lotes por NSU e registra os pedidos."""

    def __init__(self, lotes, cstat_fim="137", bloquear_em=None):
        self.lotes, self.cstat_fim, self.bloquear_em, self.pedidos = lotes, cstat_fim, bloquear_em, []

    def distribuicao(self, ult_nsu):
        self.pedidos.append(ult_nsu)
        if self.bloquear_em is not None and ult_nsu == self.bloquear_em:
            return nfe.Retorno(cstat="656", motivo="Consumo Indevido", ult_nsu=ult_nsu)
        if ult_nsu in self.lotes:
            docs, ult, mx = self.lotes[ult_nsu]
            return nfe.Retorno(cstat="138", motivo="Documento localizado", ult_nsu=ult, max_nsu=mx, documentos=docs)
        return nfe.Retorno(cstat=self.cstat_fim, motivo="Nenhum documento localizado", ult_nsu=ult_nsu, max_nsu=ult_nsu)


def test_rodada_segue_o_nsu_ate_o_fim_e_devolve_o_cursor():
    amb = AmbienteFalso({0: ([doc(1, proc(chave(1)))], 1, 2), 1: ([doc(2, proc(chave(2)))], 2, 2)})
    r = ax.rodada(amb, 0)
    assert amb.pedidos == [0, 1]
    assert (r.ult_nsu, r.max_nsu, r.espera_minutos) == (2, 2, 0)
    assert [d.nsu for d in r.documentos] == [1, 2]


def test_rodada_para_no_656_e_pede_uma_hora():
    amb = AmbienteFalso({0: ([doc(1, proc(chave(1)))], 1, 5)}, bloquear_em=1)
    r = ax.rodada(amb, 0)
    assert r.espera_minutos == 61 and r.ult_nsu == 1
    assert "656" in r.aviso


def test_rodada_respeita_o_limite_de_consultas():
    lotes = {i: ([doc(i + 1, proc(chave(i + 1)))], i + 1, 99) for i in range(10)}
    amb = AmbienteFalso(lotes)
    r = ax.rodada(amb, 0, max_consultas=3)
    assert len(amb.pedidos) == 3 and r.ult_nsu == 3


def test_resposta_inesperada_vira_erro_claro():
    amb = AmbienteFalso({}, cstat_fim="589")
    try:
        ax.rodada(amb, 0)
    except nfe.ErroSefaz as e:
        assert "589" in str(e)
    else:
        raise AssertionError("devia recusar")


def test_docs_em_base64_gzip_do_retorno_real_sao_lidos_pelo_mesmo_leitor():
    xml = proc(chave(7))
    zipado = base64.b64encode(gzip.compress(xml)).decode()
    soap = (f'<retDistDFeInt xmlns="http://www.portalfiscal.inf.br/nfe"><cStat>138</cStat><ultNSU>7</ultNSU>'
            f'<maxNSU>7</maxNSU><loteDistDFeInt><docZip NSU="7" schema="procNFe_v4.00.xsd">{zipado}</docZip>'
            f"</loteDistDFeInt></retDistDFeInt>").encode()
    s = ax.separar(nfe.ler_retorno(soap).documentos, ESCRITORIO, {CLIENTE})
    assert [n.chave for n in s.por_cliente[CLIENTE]] == [chave(7)]


def test_137_no_meio_da_fila_continua_ate_o_maior_nsu():
    # visto em 06/12/2026 com o A1 do escritório: do NSU 0 o Ambiente Nacional respondeu 137 com ultNSU 50 e
    # maxNSU 1638 (documentos antigos já expirados); parar ali deixava a fila inteira sem ler
    class Fila:
        pedidos = []

        def distribuicao(self, nsu):
            self.pedidos.append(nsu)
            if nsu < 100:
                return nfe.Retorno(cstat="137", motivo="Nenhum documento localizado", ult_nsu=nsu + 50, max_nsu=150)
            return nfe.Retorno(cstat="138", ult_nsu=150, max_nsu=150, documentos=[doc(150, proc(chave(9)))])

    f = Fila()
    r = ax.rodada(f, 0)
    assert f.pedidos == [0, 50, 100]
    assert r.ult_nsu == 150 and [d.nsu for d in r.documentos] == [150]


def test_cabe_a_fila_de_90_dias_numa_rodada():
    assert ax.MAX_CONSULTAS >= 40


def test_sem_avanco_do_nsu_para_para_nao_repetir_a_mesma_consulta():
    class Parada:
        pedidos = []

        def distribuicao(self, nsu):
            self.pedidos.append(nsu)
            return nfe.Retorno(cstat="137", ult_nsu=nsu, max_nsu=500)

    p = Parada()
    ax.rodada(p, 10)
    assert p.pedidos == [10]


# --- autXML com CPF: há notas reais com <autXML><CPF> em vez de um CNPJ de escritório. A Distribuição DF-e aceita
# o interessado por CPF; o teste local passa a consultar assim também. (CPF fictício.)
CPF = "12345678909"


class SessaoFalsa:
    def __init__(self):
        self.corpos = []

    def post(self, url, data=None, headers=None, timeout=None):
        self.corpos.append(data.decode())

        class R:
            status_code = 200
            content = (b'<retDistDFeInt xmlns="http://www.portalfiscal.inf.br/nfe"><cStat>137</cStat>'
                       b"<ultNSU>0</ultNSU><maxNSU>0</maxNSU></retDistDFeInt>")
        return R()


def test_distribuicao_por_cpf_manda_a_tag_cpf():
    s = SessaoFalsa()
    nfe.ClienteNfe(s, "123.456.789-09", uf="24").distribuicao(0)
    assert f"<CPF>{CPF}</CPF>" in s.corpos[0] and "<CNPJ>" not in s.corpos[0]


def test_distribuicao_por_cnpj_continua_igual():
    s = SessaoFalsa()
    nfe.ClienteNfe(s, ESCRITORIO, uf="24").distribuicao(0)
    assert f"<CNPJ>{ESCRITORIO}</CNPJ>" in s.corpos[0]


def test_separa_notas_com_cpf_no_autxml():
    docs = [doc(1, proc(chave(1), autorizados=(CPF,)))]
    s = ax.separar(docs, CPF, {CLIENTE})
    assert [n.chave for n in s.por_cliente[CLIENTE]] == [chave(1)]


def _cert_icp(cpf_responsavel, san=True):
    from datetime import datetime, timedelta, timezone

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    k = ec.generate_private_key(ec.SECP256R1())
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"EMPRESA EXEMPLO:{CLIENTE}")])
    # ICP-Brasil: OID 2.16.76.1.3.4 = nascimento (8) + CPF do responsável (11) + NIS (11) + RG (15) + órgão (6)
    valor = ("01011980" + cpf_responsavel + "0" * 11 + "0" * 15 + "SSPXX ").encode()
    der = bytes([0x04, len(valor)]) + valor  # OCTET STRING
    agora = datetime.now(timezone.utc)
    b = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(k.public_key())
         .serial_number(1).not_valid_before(agora).not_valid_after(agora + timedelta(days=1)))
    if san:
        b = b.add_extension(x509.SubjectAlternativeName([x509.OtherName(x509.ObjectIdentifier("2.16.76.1.3.4"), der)]),
                            critical=False)
    return b.sign(k, hashes.SHA256())


def test_cpf_do_responsavel_vem_do_certificado_icp():
    assert ax.cpf_do_responsavel(_cert_icp(CPF)) == CPF


def test_certificado_sem_cpf_do_responsavel_devolve_vazio():
    assert ax.cpf_do_responsavel(_cert_icp("00000000000")) == ""
    assert ax.cpf_do_responsavel(_cert_icp(CPF, san=False)) == ""
