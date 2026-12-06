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
