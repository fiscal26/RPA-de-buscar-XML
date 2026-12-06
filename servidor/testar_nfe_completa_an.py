"""Teste local da consulta da NF-e (55) no Portal Nacional (www.nfe.fazenda.gov.br), com o A1 do emitente.

Pergunta que ele responde: com o certificado da empresa emitente, o Portal Nacional mostra a nota inteira
(produtos, impostos, transporte) e/ou deixa baixar o XML? Pede captcha ou login gov.br no caminho?

Abre uma janela do navegador (Chrome ou Edge do próprio Windows) já com o certificado, vai à consulta completa e
preenche a chave. Se aparecer captcha ou login gov.br, VOCÊ resolve na janela (é só o teste: o robô não fará
isso sozinho) e o teste anota o que veio depois. Se houver botão de download, ele tenta baixar o XML.

Uso no Windows, na pasta do repositório:
    .venv\\Scripts\\python.exe servidor\\testar_nfe_completa_an.py --pfx "C:\\caminho\\empresa.pfx" --chave <44 dígitos>

A senha do .pfx é pedida na tela (não aparece e não é gravada). Grava, FORA do Git
(pasta teste_nfe_emitidas\\an_completa\\<chave>\\ ao lado do repositório):
  - pagina_N.html e pagina_N.png   cada página do caminho (têm dados da nota: não mande para ninguém);
  - <chave>.xml                    o XML, se o portal deixar baixar.
Para eu ajustar o robô, basta copiar o que aparece na tela: lá só vão endereços, botões, abas e contagens.
"""
from __future__ import annotations

import argparse
import getpass
import importlib.metadata
import os
import re
import sys
import time
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent / "robo"))

import nfce  # noqa: E402
import nfe  # noqa: E402
import nfe_an_consulta as an  # noqa: E402
import nfe_svrs_portal  # noqa: E402
import nfse  # noqa: E402

CANAIS = ("chrome", "msedge", None)


def _versao_playwright() -> str:
    try:
        return importlib.metadata.version("playwright")
    except importlib.metadata.PackageNotFoundError:
        return ""


def _abrir_navegador(p):
    falhas = []
    for canal in CANAIS:
        try:
            return p.chromium.launch(headless=False, channel=canal) if canal else p.chromium.launch(headless=False)
        except Exception as e:  # noqa: BLE001 - tenta o próximo navegador e mostra todos os motivos no fim
            falhas.append(f"{canal or 'chromium do playwright'}: {str(e).splitlines()[0]}")
    sys.exit("Não consegui abrir nenhum navegador.\n  " + "\n  ".join(falhas)
             + "\nInstale o Google Chrome ou rode: .venv\\Scripts\\python.exe -m playwright install chromium")


def _registrar(page, saida: Path, n: int) -> an.ResumoPagina:
    html = page.content()
    (saida / f"pagina_{n}.html").write_text(html, encoding="utf-8")
    page.screenshot(path=str(saida / f"pagina_{n}.png"), full_page=True)
    r = an.resumir(page.url, html)
    print(f"\n   passo {n}: {r.texto()}")
    return r


def _baixar(page, botao: str, chave: str, saida: Path) -> None:
    print(f"\n   tentando o botão '{botao}'...")
    try:
        with page.expect_download(timeout=60_000) as baixa:
            page.get_by_role("button", name=botao).first.click()
        destino = saida / f"{chave}.xml"
        baixa.value.save_as(str(destino))
    except Exception as e:  # noqa: BLE001 - o teste relata o motivo e segue para o fim
        print(f"   -> o download não aconteceu: {str(e).splitlines()[0]}")
        return
    conteudo = destino.read_bytes()
    problema = nfe_svrs_portal.xml_valido(conteudo, chave)
    print(f"   -> arquivo baixado ({len(conteudo)} bytes): {'XML AUTORIZADO OK' if not problema else problema}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pfx", required=True, help="certificado A1 da empresa emitente (.pfx/.p12)")
    ap.add_argument("--chave", required=True, help="chave de uma NF-e (modelo 55) autorizada emitida pela empresa")
    ap.add_argument("--espera", type=int, default=300, metavar="SEG",
                    help="quanto tempo esperar você resolver captcha/login na janela (padrão 300)")
    a = ap.parse_args()

    chave = nfse.so_digitos(a.chave)
    if not nfce.chave_valida(chave):
        sys.exit("A chave precisa de 44 dígitos com o dígito verificador certo.")
    if chave[20:22] != "55":
        sys.exit(f"A chave é do modelo {chave[20:22]}; este teste é para NF-e (55).")
    versao = _versao_playwright()
    if not an.playwright_aceita_certificado(versao):
        sys.exit(f"O Playwright instalado ({versao or 'nenhum'}) não usa certificado no navegador. Atualize com:\n"
                 "  .venv\\Scripts\\python.exe -m pip install \"playwright>=1.46\"")
    pfx = Path(a.pfx)
    senha = getpass.getpass("Senha do certificado (não aparece na tela): ")
    info = nfse.dados_do_certificado(pfx.read_bytes(), senha)
    print(f"Certificado: {info.get('nome', '')} · validade {info.get('validade')} · Playwright {versao}")
    saida = AQUI.parent.parent / "teste_nfe_emitidas" / "an_completa" / chave
    saida.mkdir(parents=True, exist_ok=True)

    cadeia = nfe.cadeia_icp_brasil(saida.parent.parent)
    if cadeia is None:
        print("Aviso: não consegui baixar a cadeia ICP-Brasil do ITI; o navegador pode recusar o site da Receita.")
    os.environ.update(an.ambiente_com_cadeia(dict(os.environ), cadeia))

    from playwright.sync_api import Error as ErroPlaywright
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        navegador = _abrir_navegador(p)
        contexto = navegador.new_context(
            locale="pt-BR", accept_downloads=True,
            client_certificates=[{"origin": o, "pfxPath": str(pfx), "passphrase": senha} for o in an.ORIGENS_CERTIFICADO])
        page = contexto.new_page()
        try:
            print(f"\nConsulta da NF-e no Portal Nacional para a chave {chave}")
            page.goto(an.CONSULTA_NFE, wait_until="domcontentloaded", timeout=60_000)
            n = 1
            r = _registrar(page, saida, n)
            if r.campo_chave:
                page.locator(f'[id="{r.campo_chave}"], [name="{r.campo_chave}"]').first.fill(chave)
                if r.captcha:
                    print(f"\n   >> Apareceu {r.captcha}. Resolva na janela e clique em Continuar (até {a.espera} s).")
                else:
                    page.get_by_role("button", name=re.compile("continuar|consultar", re.I)).first.click()
            else:
                print("\n   >> Não achei o campo da chave. Se puder, preencha e continue na janela.")
            limite = time.monotonic() + a.espera
            visto = (page.url, r.abas, r.erro)
            while time.monotonic() < limite and not (r.abas or r.download):
                time.sleep(1.5)
                try:
                    page.wait_for_load_state("domcontentloaded")
                    atual = an.resumir(page.url, page.content())
                except ErroPlaywright as e:
                    if "navigat" not in str(e):
                        raise
                    continue  # a página ainda está trocando; lê de novo na próxima volta
                if (page.url, atual.abas, atual.erro) == visto:
                    continue
                n += 1
                r = _registrar(page, saida, n)
                visto = (page.url, r.abas, r.erro)
                if "acesso.gov.br" in page.url:
                    print("\n   >> O portal pediu login gov.br. Na janela, escolha 'Seu certificado digital' e siga.")
            if not (r.abas or r.download):
                print(f"\n   -> parou sem mostrar a nota (esperei {a.espera} s).")
            if r.download:
                _baixar(page, r.download, chave, saida)
            input("\nConfira a janela, se quiser. Tecle Enter para fechar.")
        except ErroPlaywright as e:
            print(f"\n   -> o navegador parou: {str(e).splitlines()[0]}")
        finally:
            navegador.close()

    print(f"\nPáginas e arquivos em {saida} (ficam só no seu computador)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
