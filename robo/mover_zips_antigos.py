"""Leva para a pasta da competência os ZIPs (e XMLs) do ATF que versões anteriores do robô guardaram
dentro da pasta do tipo. Ex.:
    015-Padaria Central/112026/NF-e Saida - R$ 48.213,90/NF-e Saida 2026-11.zip
 -> 015-Padaria Central/112026/NF-e Saida 2026-11.zip
O nome do arquivo não muda. A pasta do tipo (com o total e os PDFs) continua onde está.

Na VPS (primeiro só mostra o que faria, sem mexer em nada):
    sudo -u lotivisse /home/lotivisse/xml/venv/bin/python /home/lotivisse/xml/app/robo/mover_zips_antigos.py /home/lotivisse/xml/arquivos
Para mover de verdade, acrescente --mover. Com --drive, faz a mesma mudança no Google Drive
(move lá dentro, sem baixar nem subir de novo), para não ficar arquivo repetido no lugar antigo:
    ... /home/lotivisse/xml/app/robo/mover_zips_antigos.py /home/lotivisse/xml/arquivos --mover --drive
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import arquivos  # noqa: E402

# só as pastas de notas que vêm de Minhas Mensagens (faturas, extrato etc. não mudam)
TIPOS_XML = ("nfe_saida", "nfe_entrada", "nfce", "cte_rem", "cte_dest")
_MES = re.compile(r"\d{6}|\d{4}-\d{2}")


def pastas_do_tipo(raiz: Path):
    """(pasta do tipo, pasta da competência) dentro de cada "Arquivos baixados" encontrada em raiz."""
    nomes = [arquivos.TIPOS[t] for t in TIPOS_XML]
    bases = [raiz] if raiz.name == arquivos.PASTA_BAIXADOS else sorted(raiz.rglob(arquivos.PASTA_BAIXADOS))
    for base in bases:
        for mes in sorted(base.glob("*/*")):
            if not mes.is_dir() or not _MES.fullmatch(mes.name):
                continue
            for tipo in sorted(mes.iterdir()):
                if tipo.is_dir() and any(tipo.name == n or tipo.name.startswith(n + " - R$") for n in nomes):
                    yield tipo, mes


def pasta_drive() -> str:
    try:
        for linha in Path("/etc/lotivisse/xml-drive.env").read_text().splitlines():
            if linha.startswith("PASTA_DRIVE="):
                return linha.split("=", 1)[1].strip()
    except OSError:
        pass
    return "RPA XML LotiVisse"


def no_drive(remoto: str, raiz: Path, de: Path, para: Path | None, mover: bool) -> str:
    """Repete a mudança no Drive (rclone moveto/deletefile, dentro do próprio Drive)."""
    origem = f"{remoto}/{de.relative_to(raiz).as_posix()}"
    cmd = ["rclone", "deletefile", origem] if para is None else \
          ["rclone", "moveto", origem, f"{remoto}/{para.relative_to(raiz).as_posix()}"]
    if not mover:
        return "      Drive: " + " ".join(f'"{c}"' if " " in c else c for c in cmd)
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode == 0:
        return "      Drive: ok"
    erro = (r.stderr or "").strip().splitlines()
    if any("not found" in e.lower() or "doesn't exist" in e.lower() for e in erro):
        return "      Drive: não estava lá (nada a fazer; o envio automático manda o novo, se tiver até 35 dias)"
    return "      Drive: NÃO consegui (" + (erro[-1] if erro else f"código {r.returncode}") + ")"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("raiz", type=Path, help="pasta dos arquivos do robô (na VPS: /home/lotivisse/xml/arquivos)")
    ap.add_argument("--mover", action="store_true", help="move de verdade (sem isto, só mostra o que faria)")
    ap.add_argument("--drive", nargs="?", const="", default=None,
                    help="faz a mesma mudança no Google Drive (padrão: gdrive:<pasta do drive.sh>)")
    a = ap.parse_args(argv)
    raiz = a.raiz.resolve()
    if not raiz.is_dir():
        print(f"Não achei a pasta {raiz}")
        return 1
    remoto = None if a.drive is None else (a.drive or f"gdrive:{pasta_drive()}")
    print("MOVENDO" if a.mover else "SIMULAÇÃO (nada é mexido; use --mover para valer)", "em", raiz)
    total = repetidos = 0
    for tipo, mes in pastas_do_tipo(raiz):
        for de, para in arquivos._mover_antigos(tipo, mes, simular=not a.mover):
            if para is None:
                repetidos += 1
                print(f"  {de.relative_to(raiz)}\n    -> já existe igual na pasta da competência; a cópia repetida "
                      + ("foi apagada" if a.mover else "será apagada"))
            else:
                total += 1
                print(f"  {de.relative_to(raiz)}\n    -> {para.relative_to(raiz)}")
            if remoto is not None:
                print(no_drive(remoto, raiz, de, para, a.mover))
    verbo = "movido(s)" if a.mover else "a mover"
    print(f"\n{total} arquivo(s) {verbo}; {repetidos} cópia(s) repetida(s).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
