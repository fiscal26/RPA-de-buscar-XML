"""Consulta completa da NF-e no Portal Nacional (www.nfe.fazenda.gov.br): o que o teste local lê de cada página,
sem nunca imprimir dados da nota (páginas de mentira, CNPJ fictício)."""
import nfe_an_consulta as an

CONSULTA = """<html><head><title>Portal da Nota Fiscal Eletrônica</title></head><body>
<form method="post" action="./consultaRecaptcha.aspx?tipoConsulta=completa">
<input type="text" name="ctl00$ContentPlaceHolder1$txtChaveAcessoCompleta" id="ctl00_ContentPlaceHolder1_txtChaveAcessoCompleta" maxlength="44"/>
<div class="h-captcha" data-sitekey="abc"></div><iframe src="https://newassets.hcaptcha.com/captcha/v1/x"></iframe>
<input type="submit" name="ctl00$ContentPlaceHolder1$btnConsultar" value="Continuar"/>
<input type="button" value="Limpar"/>
</form></body></html>"""

RESULTADO = """<html><head><title>Consulta Completa</title></head><body>
<ul id="tabs"><li><a href="#aba_nft_0">NFe</a></li><li><a href="#aba_nft_1">Emitente</a></li>
<li><a href="#aba_nft_2">Destinatário</a></li><li><a href="#aba_nft_3">Produtos e Serviços</a></li>
<li><a href="#aba_nft_4">Totais</a></li><li><a href="#aba_nft_5">Transporte</a></li></ul>
<div id="aba_nft_1"><fieldset><legend>Dados do Emitente</legend><label>Nome / Razão Social</label>
<span>EMPRESA EXEMPLO SECRETA LTDA</span><label>CNPJ</label><span>11.222.333/0001-81</span></fieldset></div>
<div id="aba_nft_3"><table class="toggle"><tr><td>1</td><td>PRODUTO SIGILOSO</td><td>3.257,74</td></tr></table>
<table class="toggle"><tr><td>2</td><td>OUTRO PRODUTO</td><td>10,00</td></tr></table></div>
<input type="submit" value="Download do documento"/>
</body></html>"""

ERRO = """<html><body><span id="ctl00_ContentPlaceHolder1_bltMensagensErro" class="indentacaoNormal">
Certificado digital não autorizado a consultar esta NF-e.</span></body></html>"""


def test_reconhece_hcaptcha_e_recaptcha():
    assert an.captcha(CONSULTA) == "hCaptcha"
    assert an.captcha('<div class="g-recaptcha" data-sitekey="x"></div>') == "reCAPTCHA"
    assert an.captcha(RESULTADO) == ""


def test_resumo_da_pagina_de_consulta_mostra_campo_da_chave_captcha_e_botoes():
    r = an.resumir("https://www.nfe.fazenda.gov.br/portal/consultaRecaptcha.aspx?tipoConsulta=completa&x=1", CONSULTA)
    assert r.endereco == "www.nfe.fazenda.gov.br/portal/consultaRecaptcha.aspx"
    assert r.captcha == "hCaptcha"
    assert r.campo_chave == "ctl00_ContentPlaceHolder1_txtChaveAcessoCompleta"
    assert r.botoes == ["Continuar", "Limpar"]
    assert not r.tem_produtos


def test_resumo_do_resultado_lista_abas_e_conta_produtos_sem_dados_da_nota():
    r = an.resumir("https://www.nfe.fazenda.gov.br/portal/consultaCompleta.aspx", RESULTADO)
    assert r.abas == ["NFe", "Emitente", "Destinatário", "Produtos e Serviços", "Totais", "Transporte"]
    assert r.tem_produtos and r.produtos == 2
    assert r.download == "Download do documento"
    texto = r.texto()
    for segredo in ("SECRETA", "SIGILOSO", "11.222.333", "3.257,74"):
        assert segredo not in texto


def test_mensagem_de_erro_do_portal_aparece_no_resumo():
    r = an.resumir("https://www.nfe.fazenda.gov.br/portal/consultaCompleta.aspx", ERRO)
    assert r.erro == "Certificado digital não autorizado a consultar esta NF-e."
    assert "não autorizado" in r.texto()


def test_pagina_vazia_nao_quebra():
    r = an.resumir("https://www.nfe.fazenda.gov.br/", "")
    assert (r.captcha, r.abas, r.botoes, r.campo_chave, r.erro, r.produtos) == ("", [], [], "", "", 0)


def test_versao_do_playwright_precisa_aceitar_certificado():
    assert an.playwright_aceita_certificado("1.46.0")
    assert an.playwright_aceita_certificado("1.52.1")
    assert not an.playwright_aceita_certificado("1.45.3")
    assert not an.playwright_aceita_certificado("")
    assert not an.playwright_aceita_certificado("abc")


def test_origens_do_certificado_cobrem_o_portal_e_o_login_gov_br():
    assert "https://www.nfe.fazenda.gov.br" in an.ORIGENS_CERTIFICADO
    assert all(o.startswith("https://") for o in an.ORIGENS_CERTIFICADO)


def test_cadeia_icp_brasil_vai_para_o_node_do_playwright_sem_apagar_outras(tmp_path):
    pem = tmp_path / "icp-brasil.pem"
    assert an.ambiente_com_cadeia({"PATH": "x"}, pem) == {"PATH": "x", "NODE_EXTRA_CA_CERTS": str(pem)}


def test_sem_cadeia_o_ambiente_fica_como_esta():
    assert an.ambiente_com_cadeia({"PATH": "x"}, None) == {"PATH": "x"}


def test_comeca_pela_consulta_que_funciona_a_mao():
    assert an.CONSULTA_NFE == "https://www.nfe.fazenda.gov.br/portal/consultaRecaptcha.aspx?tipoConsulta=resumo&tipoConteudo=7PhJ+gAVw2g="


# --- cadeia do servidor: o site da Receita não manda a AC intermediária; o navegador comum a busca pelo endereço
# "caIssuers" (AIA) do próprio certificado, o Node do Playwright não. O teste completa a cadeia do mesmo jeito.

def _cert(cn, emissor=None, chave_emissor=None, aia=None, ca=True):
    from datetime import datetime, timedelta, timezone

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import AuthorityInformationAccessOID, NameOID

    chave = ec.generate_private_key(ec.SECP256R1())
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    agora = datetime.now(timezone.utc)
    b = (x509.CertificateBuilder().subject_name(nome).issuer_name(emissor.subject if emissor else nome)
         .public_key(chave.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(agora - timedelta(days=1)).not_valid_after(agora + timedelta(days=30))
         .add_extension(x509.BasicConstraints(ca=ca, path_length=None), critical=True))
    if aia:
        b = b.add_extension(x509.AuthorityInformationAccess(
            [x509.AccessDescription(AuthorityInformationAccessOID.CA_ISSUERS, x509.UniformResourceIdentifier(aia))]),
            critical=False)
    return b.sign(chave_emissor or chave, hashes.SHA256()), chave


def _cadeia():
    raiz, k_raiz = _cert("Raiz Exemplo")
    inter, k_inter = _cert("AC Intermediaria Exemplo", raiz, k_raiz, aia="http://ac.exemplo/raiz.crt")
    folha, _ = _cert("www.exemplo.gov.br", inter, k_inter, aia="http://ac.exemplo/inter.p7c", ca=False)
    return raiz, inter, folha


def _der(c):
    from cryptography.hazmat.primitives.serialization import Encoding
    return c.public_bytes(Encoding.DER)


def _pem(c):
    from cryptography.hazmat.primitives.serialization import Encoding
    return c.public_bytes(Encoding.PEM)


def _p7(*certs):
    from cryptography.hazmat.primitives.serialization import Encoding, pkcs7
    return pkcs7.serialize_certificates(list(certs), Encoding.DER)


def test_le_certificado_em_pem_der_e_pkcs7():
    raiz, inter, _ = _cadeia()
    for dados in (_pem(inter), _der(inter), _p7(inter)):
        assert [c.subject for c in an.ler_certificados(dados)] == [inter.subject]
    assert an.ler_certificados(b"lixo") == []


def test_endereco_do_emissor_vem_do_aia():
    raiz, inter, folha = _cadeia()
    assert an.endereco_do_emissor(folha) == "http://ac.exemplo/inter.p7c"
    assert an.endereco_do_emissor(raiz) == ""


def test_completa_a_cadeia_pelo_aia_sem_confiar_na_raiz_baixada():
    raiz, inter, folha = _cadeia()
    arquivos = {"http://ac.exemplo/inter.p7c": _p7(inter), "http://ac.exemplo/raiz.crt": _der(raiz)}
    pedidos = []

    def baixar(url):
        pedidos.append(url)
        return arquivos[url]

    certs, avisos = an.subir_cadeia(folha, baixar)
    assert [c.subject for c in certs] == [inter.subject]
    assert pedidos == ["http://ac.exemplo/inter.p7c", "http://ac.exemplo/raiz.crt"]
    assert avisos == []


def test_falha_ao_baixar_vira_aviso_e_para():
    _, _, folha = _cadeia()

    def baixar(url):
        raise OSError("sem rede")

    certs, avisos = an.subir_cadeia(folha, baixar)
    assert certs == []
    assert avisos == ["não consegui baixar http://ac.exemplo/inter.p7c: sem rede"]


def test_juntar_pem_mantem_a_icp_e_acrescenta_as_acs_do_site(tmp_path):
    raiz, inter, _ = _cadeia()
    icp = tmp_path / "icp-brasil.pem"
    icp.write_bytes(_pem(raiz))
    destino = an.juntar_pem(tmp_path / "cadeia-navegador.pem", [icp, tmp_path / "nao-existe.pem"], [inter, raiz])
    texto = destino.read_bytes()
    assert texto.count(b"BEGIN CERTIFICATE") == 2  # a raiz repetida entra uma vez só
    assert {c.subject for c in an.ler_certificados(texto)} == {raiz.subject, inter.subject}


def test_campo_da_chave_e_o_da_nfe_e_nao_a_busca_do_site():
    # visto em 06/12/2026: o portal tem a busca do site (txtPalavraChave) antes do campo da chave de acesso
    html = ('<form><input type="text" id="ctl00_txtPalavraChave" name="ctl00$txtPalavraChave"/>'
            '<input type="text" id="ctl00_ContentPlaceHolder1_txtChaveAcessoResumo" maxlength="44"/></form>')
    assert an.resumir("https://www.nfe.fazenda.gov.br/portal/x.aspx", html).campo_chave == \
        "ctl00_ContentPlaceHolder1_txtChaveAcessoResumo"



# --- login gov.br com o certificado do próprio cliente (Portal DF-e da SVRS). O teste só clica no acesso por
# certificado; captcha, senha e autorização de dados ficam com a pessoa, na janela.

def test_no_gov_br_escolhe_o_acesso_por_certificado():
    r = an.ResumoPagina(endereco="sso.acesso.gov.br/login", botoes=["Continuar", "Seu certificado digital"])
    assert an.proximo_clique(r) == "Seu certificado digital"


def test_com_captcha_na_tela_nao_clica_em_nada():
    r = an.ResumoPagina(endereco="sso.acesso.gov.br/login", captcha="hCaptcha", botoes=["Seu certificado digital"])
    assert an.proximo_clique(r) is None


def test_fora_do_gov_br_e_sem_botao_de_certificado_nao_clica():
    assert an.proximo_clique(an.ResumoPagina(endereco="dfe-portal.svrs.rs.gov.br/Nfe/Consulta",
                                             botoes=["Seu certificado digital"])) is None
    assert an.proximo_clique(an.ResumoPagina(endereco="sso.acesso.gov.br/login", botoes=["Entrar"])) is None


def test_reconhece_botao_de_download_do_portal_da_svrs():
    html = '<form><input type="submit" value="Download Arquivo da NF-e"/></form>'
    assert an.resumir("https://dfe-portal.svrs.rs.gov.br/Nfe/ConsultaCompleta", html).download == \
        "Download Arquivo da NF-e"


def test_download_em_link_tambem_e_reconhecido():
    html = '<div><a href="/Nfe/Download?x=1">Download Arquivo da NF-e</a><a href="/ajuda">Ajuda</a></div>'
    assert an.resumir("https://dfe-portal.svrs.rs.gov.br/Nfe/ConsultaCompleta", html).download == \
        "Download Arquivo da NF-e"
