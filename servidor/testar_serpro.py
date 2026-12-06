"""Teste local da API Consulta NF-e do Serpro (direto no Serpro), para as notas antigas sem XML.

Uso no Windows, na pasta do repositório:
    .venv\\Scripts\\python.exe servidor\\testar_serpro.py --chave 24261009415886000290550010000028091745756404
    .venv\\Scripts\\python.exe servidor\\testar_serpro.py --chave <chave1>,<chave2>
    .venv\\Scripts\\python.exe servidor\\testar_serpro.py --demonstracao --chave <chave>   (ambiente de teste do Serpro)

O Consumer Key e o Consumer Secret (Área do Cliente Serpro, "Gerir Chaves de Acesso") são lidos das variáveis de
ambiente SERPRO_CONSUMER_KEY e SERPRO_CONSUMER_SECRET ou pedidos na tela (não aparecem e não são gravados).
Cada consulta é cobrada pelo Serpro: o teste consulta no máximo 5 chaves por vez.

Grava, FORA do Git (pasta teste_nfe_emitidas\\serpro\\ ao lado do repositório), o <chave>.json de cada nota.
Para eu ajustar o robô, basta copiar o que aparece na tela (situação, itens e nomes de campos; nada das notas).
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent / "robo"))

import nfce  # noqa: E402
import nfse  # noqa: E402
import serpro_nfe  # noqa: E402
from testar_nfe_completa_an import cadeia_do_site  # noqa: E402

MAXIMO = 5


def _sessao(pasta: Path, base: str):
    """requests com a lista de ACs padrão mais as que o gateway do Serpro não mandar (buscadas pelo AIA)."""
    import certifi
    import requests

    s = requests.Session()
    extra = cadeia_do_site(pasta, base + "/token")
    if extra:
        pacote = pasta / "cadeia-serpro-completa.pem"
        pacote.write_bytes(Path(certifi.where()).read_bytes() + b"\n" + extra.read_bytes())
        s.verify = str(pacote)
    return s


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chave", required=True, help="chave(s) de NF-e (55), separadas por vírgula")
    ap.add_argument("--demonstracao", action="store_true", help="usa o ambiente de demonstração (trial) do Serpro")
    ap.add_argument("--base", default=serpro_nfe.GATEWAY, help="endereço do gateway, se o contrato indicar outro")
    a = ap.parse_args()

    chaves = [nfse.so_digitos(c) for c in a.chave.split(",") if nfse.so_digitos(c)]
    invalidas = [c for c in chaves if not nfce.chave_valida(c) or c[20:22] != "55"]
    if invalidas:
        sys.exit(f"Chave(s) inválida(s) ou que não são de NF-e (55): {', '.join(invalidas)}")
    if len(chaves) > MAXIMO:
        sys.exit(f"No teste, no máximo {MAXIMO} chaves por vez (cada consulta é cobrada).")
    ck = os.environ.get("SERPRO_CONSUMER_KEY") or getpass.getpass("Consumer Key do Serpro (não aparece na tela): ")
    cs = os.environ.get("SERPRO_CONSUMER_SECRET") or getpass.getpass("Consumer Secret do Serpro (não aparece): ")
    saida = AQUI.parent.parent / "teste_nfe_emitidas" / "serpro"
    saida.mkdir(parents=True, exist_ok=True)
    cliente = serpro_nfe.ClienteSerpro(ck, cs, http=_sessao(saida.parent, a.base), base=a.base,
                                       demonstracao=a.demonstracao)
    print(f"\nSerpro Consulta NF-e ({'demonstração' if a.demonstracao else 'produção'})")

    for ch in chaves:
        print(f"\nNF-e nº {int(ch[25:34])} série {ch[22:25]} do CNPJ {ch[6:20]}")
        try:
            dados = cliente.nota(ch)
        except serpro_nfe.ErroSerpro as e:
            print(f"   -> não veio: {e}")
            if not e.temporario:
                return 1
            continue
        if dados is None:
            print("   -> o Serpro não tem esta nota (404)")
            continue
        (saida / f"{ch}.json").write_text(json.dumps(dados, ensure_ascii=False, indent=1), encoding="utf-8")
        r = serpro_nfe.resumir(dados, ch)
        print(f"   -> dados recebidos: chave confere {'SIM' if r['chave_confere'] else 'NÃO'} · situação "
              f"{r['situacao'] or '?'} · {r['itens']} item(ns) · campos {', '.join(r['campos']) or '-'}")
    print(f"\nArquivos em {saida} (ficam só no seu computador)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
