"""Teste local: XML da NF-e emitida pelo Portal DF-e da SVRS, entrando pelo gov.br com o A1 do próprio cliente.

Desde 10/10/2025 a SVRS troca o reCAPTCHA das consultas pelo login gov.br; para empresa, o acesso é pelo certificado
digital (aviso da SVRS). O teste abre o navegador com o A1, vai ao portal, clica em "Seu certificado digital" no
gov.br e, já dentro, preenche a chave e procura o botão de download do XML.

O teste NÃO resolve captcha nem digita senha: se o gov.br pedir algo assim, ou a autorização de uso de dados,
faça você mesma na janela e o teste continua de onde estiver (espera até --espera segundos).

Uso no Windows, na pasta do repositório:
    .venv\\Scripts\\python.exe servidor\\testar_svrs_govbr.py --pfx "C:\\caminho\\empresa.pfx" --chave <44 dígitos>

A senha do .pfx é pedida na tela (não aparece e não é gravada). Grava, FORA do Git
(teste_nfe_emitidas\\svrs_govbr\\<chave>\\): pagina_N.html/png de cada passo e <chave>.xml, se baixar.
Para eu ajustar, copie o que aparece na tela: só endereços, botões, abas e contagens.
"""
from __future__ import annotations

import argparse
import getpass
import os
import re
import sys
import time
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent / "robo"))

import nfce  # noqa: E402
import nfe_an_consulta as an  # noqa: E402
import nfse  # noqa: E402
from testar_nfe_completa_an import _abrir_navegador, _baixar, _registrar, _versao_playwright, cadeia_do_site  # noqa: E402

INICIO = "https://dfe-portal.svrs.rs.gov.br/Nfe/Consulta"
HOSTS = ("https://dfe-portal.svrs.rs.gov.br/", "https://sso.acesso.gov.br/", "https://certificado.sso.acesso.gov.br/")
_CERT = re.compile(r"certificado\s+digital", re.I)


def _cadeias(pasta: Path) -> Path | None:
    achadas = [c for c in (cadeia_do_site(pasta, h) for h in HOSTS) if c]
    if not achadas:
        return None
    return an.juntar_pem(pasta / "cadeia-svrs-govbr.pem", achadas, [])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pfx", required=True, help="certificado A1 da empresa emitente (.pfx/.p12)")
    ap.add_argument("--chave", required=True, help="chave de uma NF-e (55) emitida pela empresa")
    ap.add_argument("--inicio", default=INICIO, help="página do portal onde começar")
    ap.add_argument("--espera", type=int, default=300, metavar="SEG")
    a = ap.parse_args()

    chave = nfse.so_digitos(a.chave)
    if not nfce.chave_valida(chave) or chave[20:22] != "55":
        sys.exit("A chave precisa ser de uma NF-e (55), com 44 dígitos e dígito verificador certo.")
    versao = _versao_playwright()
    if not an.playwright_aceita_certificado(versao):
        sys.exit(f"O Playwright instalado ({versao or 'nenhum'}) não usa certificado. Atualize com:\n"
                 "  .venv\\Scripts\\python.exe -m pip install \"playwright>=1.46\"")
    pfx = Path(a.pfx)
    senha = getpass.getpass("Senha do certificado (não aparece na tela): ")
    info = nfse.dados_do_certificado(pfx.read_bytes(), senha)
    print(f"Certificado: {info.get('nome', '')} · validade {info.get('validade')}")
    saida = AQUI.parent.parent / "teste_nfe_emitidas" / "svrs_govbr" / chave
    saida.mkdir(parents=True, exist_ok=True)
    os.environ.update(an.ambiente_com_cadeia(dict(os.environ), _cadeias(saida.parent.parent)))

    from playwright.sync_api import Error as ErroPlaywright
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        navegador = _abrir_navegador(p)
        contexto = navegador.new_context(
            locale="pt-BR", accept_downloads=True,
            client_certificates=[{"origin": o, "pfxPath": str(pfx), "passphrase": senha} for o in an.ORIGENS_CERTIFICADO])
        page = contexto.new_page()
        try:
            page.goto(a.inicio, wait_until="domcontentloaded", timeout=60_000)
            n, preenchida = 1, False
            r = _registrar(page, saida, n)
            limite = time.monotonic() + a.espera
            visto = (page.url, tuple(r.botoes))
            while time.monotonic() < limite and not r.download:
                if "acesso.gov.br" in page.url and not r.captcha:
                    alvo = page.get_by_text(_CERT).first
                    if alvo.count():
                        print("\n   >> clicando em 'Seu certificado digital' no gov.br")
                        alvo.click()
                elif r.captcha:
                    print(f"\n   >> apareceu {r.captcha}: resolva na janela (o teste não resolve captcha)")
                elif r.campo_chave and not preenchida and "svrs" in page.url:
                    page.locator(f'[id="{r.campo_chave}"], [name="{r.campo_chave}"]').first.fill(chave)
                    preenchida = True
                    print("\n   >> chave preenchida; clicando em consultar")
                    botao = page.get_by_role("button", name=re.compile("consultar|pesquisar|continuar", re.I)).first
                    if botao.count():
                        botao.click()
                time.sleep(2)
                try:
                    page.wait_for_load_state("domcontentloaded")
                    atual = an.resumir(page.url, page.content())
                except ErroPlaywright as e:
                    if "navigat" not in str(e):
                        raise
                    continue  # a página ainda está trocando
                if (page.url, tuple(atual.botoes)) == visto:
                    continue
                n += 1
                r = _registrar(page, saida, n)
                visto = (page.url, tuple(r.botoes))
            if r.download:
                _baixar(page, r.download, chave, saida)
            else:
                print(f"\n   -> parou sem botão de download (esperei {a.espera} s)")
            input("\nConfira a janela, se quiser. Tecle Enter para fechar.")
        except ErroPlaywright as e:
            print(f"\n   -> o navegador parou: {str(e).splitlines()[0]}")
        finally:
            navegador.close()
    print(f"\nPáginas e arquivos em {saida} (ficam só no seu computador)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
