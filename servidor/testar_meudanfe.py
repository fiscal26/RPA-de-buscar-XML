"""Teste local do XML da NF-e pela chave na API do Meu Danfe, o mesmo caminho que o robô usa nas NF-e emitidas.

Uso no Windows, na pasta do repositório:
    .venv\\Scripts\\python.exe servidor\\testar_meudanfe.py --chave 24261009415886000290550010000028091745756404
    .venv\\Scripts\\python.exe servidor\\testar_meudanfe.py --chave "<chave1>,<chave2>"
    (no PowerShell, várias chaves vão entre aspas; sem aspas ele transforma a chave em número)

A API Key do Meu Danfe é lida da variável de ambiente MEUDANFE_API_KEY ou pedida na tela (não aparece e não é
gravada). O Meu Danfe cobra R$ 0,03 na primeira busca de cada chave (uma nota que já está em "Minhas NFs" não é
cobrada de novo): o teste busca no máximo 5 chaves por vez.

Grava, FORA do Git (pasta teste_nfe_emitidas\\meudanfe\\ ao lado do repositório), o <chave>.xml como veio da API
(mesmo quando o robô o recusaria) e o DANFE <chave>.pdf gerado a partir dele. A tela mostra o que veio (formato,
nfeProc, protocolo, assinatura), sem os dados da nota, para eu conferir.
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
import nfe_svrs_portal  # noqa: E402

MAXIMO = 5


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chave", required=True, nargs="+", help='chave(s) de NF-e (55); no PowerShell, entre aspas')
    a = ap.parse_args()

    chaves, problemas = meudanfe.chaves_digitadas(a.chave)
    if problemas:
        sys.exit("\n".join(problemas))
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
            xml = cliente.xml(ch)
        except meudanfe.ErroMeuDanfe as e:
            print(f"   -> não veio: {e}")
            if e.interromper:
                return 1
            continue
        if xml is None:
            print("   -> o Meu Danfe não encontrou a nota na Receita")
            continue
        (saida / f"{ch}.xml").write_bytes(xml)
        d, r = cliente.ultimo_download, meudanfe.resumo_do_xml(xml)
        print(f"   -> download: tipo {d.get('type') or '?'}, formato {d.get('format') or '?'}, {r['bytes']} bytes")
        print(f"   -> raiz {r['raiz']}, protocolo de autorização {'presente' if r['protocolo'] else 'AUSENTE'}, "
              f"assinatura do emitente {'presente' if r['assinatura'] else 'AUSENTE'}")
        problema = nfe_svrs_portal.xml_valido(xml, ch)
        print(f"   -> conferência: {problema or 'nota autorizada, da própria chave e do mesmo emitente'}")
        try:
            import pdf_fiscal
            (saida / f"{ch}.pdf").write_bytes(pdf_fiscal.gerar(xml, "55", rodape=pdf_fiscal.RODAPE_MONITOR))
            print("   -> DANFE gerado a partir do XML")
        except Exception as e:  # biblioteca ausente ou XML inesperado: o XML já foi salvo
            print(f"   -> DANFE não gerado: {e}")
    print(f"\nArquivos em {saida} (ficam só no seu computador)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
