"""Testes de regressão vindos da mutação manual (Papel B): Erro 9 (cadeia pelo AIA) e R28 no robô.
Cada teste mata um mutante que sobrevivia aos testes anteriores. Certificados e portal de mentira."""
import datetime as dt
import os
import time

import pytest

import nfe
import robo_xml


def _cert(cn, chave, emissor_nome, chave_emissora, aia=None):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.x509.oid import AuthorityInformationAccessOID, NameOID

    agora = dt.datetime.now(dt.timezone.utc)
    b = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)]))
         .issuer_name(emissor_nome).public_key(chave.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(agora - dt.timedelta(days=1)).not_valid_after(agora + dt.timedelta(days=30)))
    if aia:
        b = b.add_extension(x509.AuthorityInformationAccess([x509.AccessDescription(
            AuthorityInformationAccessOID.CA_ISSUERS, x509.UniformResourceIdentifier(aia))]), critical=False)
    return b.sign(chave_emissora, hashes.SHA256())


def _nome(cn):
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    return x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _cadeia(niveis=1, aia_para_raiz=False):
    """Raiz -> `niveis` intermediárias -> site. Devolve (raiz, [intermediárias da mais próxima do site à mais próxima da raiz], site)."""
    from cryptography.hazmat.primitives.asymmetric import rsa
    k = lambda: rsa.generate_private_key(65537, 2048)  # noqa: E731
    k_raiz = k()
    raiz = _cert("Raiz T", k_raiz, _nome("Raiz T"), k_raiz)
    emissor_nome, emissor_chave, inter = _nome("Raiz T"), k_raiz, []
    for i in range(niveis):
        kc = k()
        nome_ac = f"AC T{i + 1}"
        inter.append(_cert(nome_ac, kc, emissor_nome, emissor_chave, aia=f"http://ac{i}.test/ac.crt" if (i > 0 or aia_para_raiz) else None))
        emissor_nome, emissor_chave = _nome(nome_ac), kc
    # cada intermediária (exceto a de cima) aponta pelo AIA para a anterior; o site aponta para a mais próxima
    ks = k()
    site = _cert("www.exemplo.test", ks, emissor_nome, emissor_chave, aia=f"http://ac{niveis}.test/ac.crt")
    inter.reverse()  # mais próxima do site primeiro
    return raiz, inter, site


def _pem(*certs):
    from cryptography.hazmat.primitives.serialization import Encoding
    return b"".join(c.public_bytes(Encoding.PEM) for c in certs)


def test_nunca_grava_a_raiz_nem_a_base_do_icp_no_arquivo_da_cadeia(tmp_path):
    """Mutante E9-a/E9-c: mesmo com bundle ICP e com o servidor do AIA devolvendo a raiz junto, só a intermediária é guardada."""
    raiz, (ac,), site = _cadeia(1)
    icp = tmp_path / "icp.pem"
    icp.write_bytes(_pem(raiz))  # o arquivo-base de raízes confiáveis
    arq = nfe.cadeia_do_site("www.exemplo.test", tmp_path, icp, baixar=lambda url: _pem(ac, raiz),
                             ler_cert=lambda h: _pem(site), conferir=lambda h, a: True)
    guardado = nfe.ler_certificados(arq.read_bytes())
    assert [c.subject.rfc4514_string() for c in guardado] == ["CN=AC T1"]
    assert b"Raiz T" not in arq.read_bytes() and _pem(raiz) not in arq.read_bytes()


def test_o_arquivo_usado_na_conferencia_leva_o_icp_mas_o_guardado_nao(tmp_path):
    raiz, (ac,), site = _cadeia(1)
    icp = tmp_path / "icp.pem"
    icp.write_bytes(_pem(raiz))
    vistos = []
    arq = nfe.cadeia_do_site("www.exemplo.test", tmp_path, icp, baixar=lambda url: _pem(ac), ler_cert=lambda h: _pem(site),
                             conferir=lambda h, a: vistos.append(a.read_bytes()) or True)
    assert _pem(raiz) in vistos[0] and _pem(ac) in vistos[0], "a conferência usa raiz + intermediária"
    assert _pem(raiz) not in arq.read_bytes()


def test_cache_de_30_dias_vale_dentro_do_prazo_e_expira_depois(tmp_path):
    """Mutantes E9-e/E9-f: antes só se provava o cache com um baixar() que explodia, o que o `except` engolia."""
    _, (ac,), site = _cadeia(1)
    chamadas = []
    args = dict(baixar=lambda url: chamadas.append(url) or _pem(ac), ler_cert=lambda h: _pem(site), conferir=lambda h, a: True)
    arq = nfe.cadeia_do_site("www.exemplo.test", tmp_path, None, **args)
    assert len(chamadas) == 1
    assert nfe.cadeia_do_site("www.exemplo.test", tmp_path, None, **args) == arq and len(chamadas) == 1, "recente: sem novo download"
    velho = time.time() - 31 * 86400
    os.utime(arq, (velho, velho))
    assert nfe.cadeia_do_site("www.exemplo.test", tmp_path, None, **args) == arq
    assert len(chamadas) == 2, "31 dias: baixa de novo"
    assert time.time() - arq.stat().st_mtime < 60, "e o arquivo é renovado"
    recente = time.time() - 29 * 86400
    os.utime(arq, (recente, recente))
    nfe.cadeia_do_site("www.exemplo.test", tmp_path, None, **args)
    assert len(chamadas) == 2, "29 dias: ainda vale"


def test_cadeia_com_duas_intermediarias_e_guardada_inteira_sem_a_raiz(tmp_path):
    """Mutante E9-g (MAX_NIVEIS_AIA): o site manda só a folha; as duas ACs vêm por AIA encadeado."""
    raiz, (ac_baixa, ac_alta), site = _cadeia(2)
    por_url = {"http://ac2.test/ac.crt": _pem(ac_baixa), "http://ac1.test/ac.crt": _pem(ac_alta)}
    arq = nfe.cadeia_do_site("www.exemplo.test", tmp_path, None, baixar=lambda url: por_url[url],
                             ler_cert=lambda h: _pem(site), conferir=lambda h, a: True)
    assert [c.subject.rfc4514_string() for c in nfe.ler_certificados(arq.read_bytes())] == ["CN=AC T2", "CN=AC T1"]


def test_ac_que_nao_emitiu_o_certificado_e_recusada(tmp_path):
    """Mutante E9-h: o servidor do AIA devolve outro certificado qualquer (não o emissor): nada é guardado."""
    _, _, site = _cadeia(1)
    from cryptography.hazmat.primitives.asymmetric import rsa
    k = rsa.generate_private_key(65537, 2048)
    outra = _cert("AC Outra", k, _nome("Raiz T"), k)  # nome diferente do emissor do site
    arq = nfe.cadeia_do_site("www.exemplo.test", tmp_path, None, baixar=lambda url: _pem(outra),
                             ler_cert=lambda h: _pem(site), conferir=lambda h, a: True)
    assert arq is None and not list(tmp_path.glob("aia-*"))


def test_conferencia_real_nao_aceita_intermediaria_como_ancora(monkeypatch, tmp_path):
    """Mutante E9-j/E9-k: `_conferir_no_servidor` desliga PARTIAL_CHAIN e devolve False em falha de TLS."""
    import ssl
    visto = {}

    class Ctx:
        verify_flags = getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0x80000)

        def load_verify_locations(self, cafile=None):
            visto["cafile"] = cafile

        def wrap_socket(self, s, server_hostname=None):
            visto["flags"] = self.verify_flags
            raise ssl.SSLCertVerificationError("unable to get local issuer certificate")

    class Sock:
        def __enter__(self): return self
        def __exit__(self, *a): return False

    ctx = Ctx()
    monkeypatch.setattr(ssl, "create_default_context", lambda: ctx)
    monkeypatch.setattr("socket.create_connection", lambda *a, **k: Sock())
    arq = tmp_path / "c.pem"
    arq.write_text("x")
    assert nfe._conferir_no_servidor("www.exemplo.test", arq) is False
    assert visto["cafile"] == str(arq)
    assert not (visto["flags"] & getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0x80000)), "intermediária não pode valer como âncora"


# ---------------------------------------------------------------- R28 no robô (Portal)
def test_portal_devolver_monitor_zera_a_tentativa_e_concluir_envia_a_tentativa(monkeypatch):
    """Mutantes R28-py-b/c: o que o robô manda ao banco."""
    pedidos = []

    class R:
        status_code = 200
        text = ""
        def json(self): return 3

    monkeypatch.setattr(robo_xml.requests, "request", lambda metodo, url, **kw: pedidos.append((metodo, url, kw)) or R())
    p = robo_xml.Portal("https://banco.invalid", "chave-ficticia")
    # Spec 01 (desenho §2, C-01): devolver só a reserva desta tentativa, pela RPC; o PATCH antigo sem tentativa
    # devolvia a reserva de outra execução. Contrato substituído na frente 01 (revisão pelo B na rodada 4).
    p.devolver_monitor({"id": "m1", "tentativa_id": "tent-1"})
    metodo, url, kw = pedidos[-1]
    assert metodo == "POST" and url.endswith("/rest/v1/rpc/xml_nfe_devolver")
    assert kw["json"] == {"p_id": "m1", "p_tentativa": "tent-1"}
    assert p.concluir_monitor("m1", {"status": "ok"}, "tent-1") == 3
    assert pedidos[-1][2]["json"]["p_tentativa"] == "tent-1"
    p.concluir_monitor("m1", {"status": "ok"})
    assert pedidos[-1][2]["json"]["p_tentativa"] is None, "sem tentativa, vai nulo (o banco recusa)"


def test_raiz_oferecida_pelo_aia_nunca_e_guardada(tmp_path):
    """Mutante E9-c: a intermediária de cima aponta (AIA) para a raiz e o servidor a entrega; a raiz baixada não vale nem é gravada."""
    raiz, (ac,), site = _cadeia(1, aia_para_raiz=True)
    por_url = {"http://ac1.test/ac.crt": _pem(ac), "http://ac0.test/ac.crt": _pem(raiz)}
    arq = nfe.cadeia_do_site("www.exemplo.test", tmp_path, None, baixar=lambda url: por_url[url],
                             ler_cert=lambda h: _pem(site), conferir=lambda h, a: True)
    assert [c.subject.rfc4514_string() for c in nfe.ler_certificados(arq.read_bytes())] == ["CN=AC T1"]
    assert b"Raiz T" not in arq.read_bytes()
