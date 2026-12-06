"""Teste local do XML da NF-e pela chave na API do Meu Danfe, o mesmo caminho que o robô usa nas NF-e emitidas.

Uso no Windows, na pasta do repositório:
    .venv\\Scripts\\python.exe servidor\\testar_meudanfe.py --chave 24261009415886000290550010000028091745756404
    .venv\\Scripts\\python.exe servidor\\testar_meudanfe.py --chave <chave1>,<chave2>

A API Key do Meu Danfe é lida da variável de ambiente MEUDANFE_API_KEY ou pedida na tela (não aparece e não é
gravada). O Meu Danfe cobra R$ 0,03 na primeira busca de cada chave (uma nota que já está em "Minhas NFs" não é
cobrada de novo): o teste busca no máximo 5 chaves por vez.

Grava, FORA do Git (pasta teste_nfe_emitidas\\meudanfe\\ ao lado do repositório), o <chave>.xml e o DANFE
<chave>.pdf gerado pelo robô a partir do XML. Para eu conferir, basta copiar o que aparece na tela.
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent / "robo"))

import meudanfe  # noqa: E402
import nfce  # noqa: E402
import nfse  # noqa: E402

MAXIMO = 5


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chave", required=True, help="chave(s) de NF-e (55), separadas por vírgula")
    a = ap.parse_args()

    chaves = [nfse.so_digitos(c) for c in a.chave.split(",") if nfse.so_digitos(c)]
    invalidas = [c for c in chaves if not nfce.chave_valida(c) or c[20:22] != "55"]
    if invalidas:
        sys.exit(f"Chave(s) inválida(s) ou que não são de NF-e (55): {', '.join(invalidas)}")
    if len(chaves) > MAXIMO:
        sys.exit(f"No teste, no máximo {MAXIMO} chaves por vez (cada chave nova custa R$ 0,03).")
    api_key = os.environ.get("MEUDANFE_API_KEY") or getpass.getpass("API Key do Meu Danfe (não aparece na tela): ")
    cliente = meudanfe.ClienteMeuDanfe(api_key)
    saida = AQUI.parent.parent / "teste_nfe_emitidas" / "meudanfe"
    saida.mkdir(parents=True, exist_ok=True)

    for ch in chaves:
        print(f"\nNF-e nº {int(ch[25:34])} série {ch[22:25]} do CNPJ {ch[6:20]}")
        try:
            r = meudanfe.baixar(cliente, ch)
        except meudanfe.ErroMeuDanfe as e:
            print(f"   -> parou: {e}")
            return 1
        if r.xml is None:
            print(f"   -> sem XML: {r.problema}")
            continue
        (saida / f"{ch}.xml").write_bytes(r.xml)
        print(f"   -> XML autorizado, da própria chave e com a assinatura do emitente ({len(r.xml)} bytes)")
        try:
            import pdf_fiscal
            (saida / f"{ch}.pdf").write_bytes(pdf_fiscal.gerar(r.xml, "55", rodape=pdf_fiscal.RODAPE_MONITOR))
            print("   -> DANFE gerado a partir do XML")
        except Exception as e:  # biblioteca ausente ou XML inesperado: o XML já foi salvo
            print(f"   -> DANFE não gerado: {e}")
    print(f"\nArquivos em {saida} (ficam só no seu computador)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
