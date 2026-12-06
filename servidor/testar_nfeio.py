"""Teste local da consulta de NF-e pela chave na NFE.io (base do Serpro), para as notas antigas sem XML.

Uso no Windows, na pasta do repositório:
    .venv\\Scripts\\python.exe servidor\\testar_nfeio.py --chave 24261009415886000290550010000028091745756404
    .venv\\Scripts\\python.exe servidor\\testar_nfeio.py --chave <chave1>,<chave2>

A Chave de Dados da NFE.io é lida da variável de ambiente NFEIO_CHAVE ou pedida na tela (não aparece e não é
gravada). Cada consulta pode ser cobrada pela NFE.io: o teste consulta no máximo 5 chaves por vez.

Grava, FORA do Git (pasta teste_nfe_emitidas\\nfeio\\ ao lado do repositório), o <chave>.xml de cada nota.
Para eu ajustar o robô, basta copiar o que aparece na tela (só a situação de cada consulta; nada das notas).
"""
from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent / "robo"))

import nfce  # noqa: E402
import nfe_svrs_portal  # noqa: E402
import nfeio  # noqa: E402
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
        sys.exit(f"No teste, no máximo {MAXIMO} chaves por vez (cada consulta pode ser cobrada).")
    segredo = os.environ.get("NFEIO_CHAVE") or getpass.getpass("Chave de Dados da NFE.io (não aparece na tela): ")
    cliente = nfeio.ClienteNfeio(segredo)
    saida = AQUI.parent.parent / "teste_nfe_emitidas" / "nfeio"
    saida.mkdir(parents=True, exist_ok=True)

    for ch in chaves:
        print(f"\nNF-e nº {int(ch[25:34])} série {ch[22:25]} do CNPJ {ch[6:20]}")
        try:
            xml = cliente.xml(ch)
        except nfeio.ErroNfeio as e:
            print(f"   -> não veio: {e}")
            if not e.temporario:
                return 1
            continue
        if xml is None:
            print("   -> a base do Serpro não tem esta nota (404)")
            continue
        (saida / f"{ch}.xml").write_bytes(xml)
        problema = nfe_svrs_portal.xml_valido(xml, ch)
        print(f"   -> XML recebido ({len(xml)} bytes): {'autorizado e da própria chave' if not problema else problema}")
        print(f"   -> assinatura digital do emitente: {'presente' if nfeio.tem_assinatura(xml) else 'AUSENTE'}")
    print(f"\nArquivos em {saida} (ficam só no seu computador)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
