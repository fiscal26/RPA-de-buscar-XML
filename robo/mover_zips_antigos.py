"""Leva para a pasta da competência os ZIPs (e XMLs) do ATF que versões anteriores do robô guardaram
dentro da pasta do tipo. Ex.:
    015-Padaria Central/112026/NF-e Saida - R$ 48.213,90/NF-e Saida 2026-11.zip
 -> 015-Padaria Central/112026/NF-e Saida 2026-11.zip
O nome do arquivo não muda. A pasta do tipo (com o total e os PDFs) continua onde está.

Na VPS (primeiro só mostra o que faria, sem mexer em nada):
    sudo -u lotivisse /home/lotivisse/xml/venv/bin/python /home/lotivisse/xml/app/robo/mover_zips_antigos.py /home/lotivisse/xml/arquivos
Para mover de verdade, acrescente --mover. Com --drive, faz a mesma mudança no Google Drive
(move lá dentro, sem baixar nem subir de novo), para não ficar arquivo repetido no lugar antigo.
As mudanças no Drive vão várias ao mesmo tempo (--paralelo, padrão 8). --so-drive repete no Drive
o que já foi movido na VPS numa rodada anterior (lê a lista salva em --lista). --arrumar-drive confere o
próprio Drive e move o que ficou para trás (útil se a conexão caiu no meio).
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import arquivos  # noqa: E402

# só as pastas de notas que vêm de Minhas Mensagens (faturas, extrato etc. não mudam)
TIPOS_XML = ("nfe_saida", "nfe_entrada", "nfce", "cte_rem", "cte_dest")
_MES = re.compile(r"\d{6}|\d{4}-\d{2}")
_PROFUNDIDADE = 3  # "Arquivos baixados" fica na raiz ou dentro da pasta do escritório


def bases(raiz: Path) -> list[Path]:
    """As pastas "Arquivos baixados" até 3 níveis abaixo de raiz (sem varrer PDFs e afins)."""
    if raiz.name == arquivos.PASTA_BAIXADOS:
        return [raiz]
    achadas, nivel = [], [raiz]
    for _ in range(_PROFUNDIDADE):
        proximo = []
        for pasta in nivel:
            try:
                filhos = sorted(p for p in pasta.iterdir() if p.is_dir() and not p.is_symlink())
            except OSError:
                continue
            for p in filhos:
                (achadas if p.name == arquivos.PASTA_BAIXADOS else proximo).append(p)
        nivel = proximo
    return achadas


def pastas_do_tipo(raiz: Path):
    """(pasta do tipo, pasta da competência) dentro de cada "Arquivos baixados" encontrada em raiz."""
    nomes = [arquivos.TIPOS[t] for t in TIPOS_XML]
    for base in bases(raiz):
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


def comando_drive(remoto: str, de_rel: str, para_rel: str | None) -> list[str]:
    origem = f"{remoto}/{de_rel}"
    return ["rclone", "deletefile", origem] if para_rel is None else ["rclone", "moveto", origem, f"{remoto}/{para_rel}"]


def no_drive(cmd: list[str]) -> str:
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode == 0:
        return "ok"
    erro = (r.stderr or "").strip().splitlines()
    if any("not found" in e.lower() or "doesn't exist" in e.lower() for e in erro):
        return "não estava lá"
    return "NÃO consegui (" + (erro[-1] if erro else f"código {r.returncode}") + ")"


def aplicar_no_drive(remoto: str, mudancas: list[tuple[str, str | None]], paralelo: int) -> None:
    if not mudancas:
        return
    print(f"\nGoogle Drive: {len(mudancas)} mudança(s), {paralelo} por vez...", flush=True)
    contagem: dict[str, int] = {}
    inicio = time.time()
    with ThreadPoolExecutor(max_workers=max(1, paralelo)) as ex:
        futuros = {ex.submit(no_drive, comando_drive(remoto, de, para)): de for de, para in mudancas}
        for i, f in enumerate(as_completed(futuros), 1):
            res = f.result()
            chave = res if not res.startswith("NÃO") else "erro"
            contagem[chave] = contagem.get(chave, 0) + 1
            if res != "ok":
                print(f"  Drive {res}: {futuros[f]}", flush=True)
            if i % 20 == 0 or i == len(mudancas):
                print(f"  {i}/{len(mudancas)} no Drive ({time.time() - inicio:.0f}s)", flush=True)
    print("Drive: " + ", ".join(f"{v} {k}" for k, v in contagem.items()), flush=True)


def eh_pasta_do_tipo(nome: str) -> bool:
    return any(nome == n or nome.startswith(n + " - R$") for n in (arquivos.TIPOS[t] for t in TIPOS_XML))


def planejar_drive(linhas: list[str]) -> list[tuple[str, str | None]]:
    """A partir da listagem do Drive ("caminho<TAB>md5"), o que ainda está dentro da pasta do tipo e para onde vai.
    Se já existe arquivo igual (mesmo md5) na pasta da competência, a cópia antiga é apagada (None)."""
    hashes: dict[str, str] = {}
    for linha in linhas:
        caminho, _, md5 = linha.partition("\t")
        if caminho:
            hashes[caminho] = md5.strip()
    ocupados = set(hashes)
    plano: list[tuple[str, str | None]] = []
    for caminho in sorted(hashes):
        partes = caminho.split("/")
        if len(partes) < 3 or not eh_pasta_do_tipo(partes[-2]) or not _MES.fullmatch(partes[-3]):
            continue
        nome = partes[-1]
        if Path(nome).suffix.lower() not in (".zip", ".xml", ".gz"):
            continue
        mes = "/".join(partes[:-2])
        iguais = [c for c in ocupados if c.rsplit("/", 1)[0] == mes and hashes.get(c) and hashes.get(c) == hashes[caminho]]
        if iguais:
            plano.append((caminho, None))
            continue
        stem, ext = Path(nome).stem, Path(nome).suffix
        destino, n = f"{mes}/{nome}", 1
        while destino in ocupados:
            n += 1
            destino = f"{mes}/{stem} ({n}){ext}"
        ocupados.add(destino)
        hashes[destino] = hashes[caminho]
        plano.append((caminho, destino))
    return plano


def arrumar_drive(remoto: str, mover: bool, paralelo: int) -> int:
    """Confere o próprio Drive (uma listagem só) e leva para a pasta da competência o que ficou para trás."""
    print(f"Listando {remoto} (pode levar alguns minutos)...", flush=True)
    cmd = ["rclone", "lsf", "-R", "--files-only", "--format", "ph", "--hash", "MD5", "--separator", "\t",
           "--filter", "- _diagnostico/**", "--filter", "- PDF/**", "--filter", "+ *.zip", "--filter", "+ *.xml",
           "--filter", "+ *.gz", "--filter", "- *", remoto]
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        print("Não consegui listar o Drive: " + ((r.stderr or "").strip().splitlines() or [f"código {r.returncode}"])[-1])
        return 1
    plano = planejar_drive(r.stdout.splitlines())
    mover_n = sum(1 for _, d in plano if d)
    print(f"No Drive: {mover_n} arquivo(s) ainda dentro da pasta do tipo; {len(plano) - mover_n} cópia(s) repetida(s).",
          flush=True)
    for de, para in plano:
        print(f"  {de}\n    -> {para or 'cópia repetida: ' + ('apagada' if mover else 'será apagada')}", flush=True)
    if mover:
        aplicar_no_drive(remoto, plano, paralelo)
    elif plano:
        print("SIMULAÇÃO: nada foi mexido no Drive (use --mover para valer)")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("raiz", type=Path, help="pasta dos arquivos do robô (na VPS: /home/lotivisse/xml/arquivos)")
    ap.add_argument("--mover", action="store_true", help="move de verdade (sem isto, só mostra o que faria)")
    ap.add_argument("--drive", nargs="?", const="", default=None,
                    help="faz a mesma mudança no Google Drive (padrão: gdrive:<pasta do drive.sh>)")
    ap.add_argument("--paralelo", type=int, default=8, help="mudanças no Drive ao mesmo tempo (padrão 8)")
    ap.add_argument("--lista", type=Path, default=None,
                    help="arquivo onde guardar a lista do que foi movido na VPS (padrão: <raiz>/../zips_movidos.txt)")
    ap.add_argument("--so-drive", action="store_true", help="só repete no Drive a lista salva numa rodada anterior")
    ap.add_argument("--arrumar-drive", action="store_true",
                    help="confere o Drive e move o que ainda está dentro da pasta do tipo (não depende da lista)")
    a = ap.parse_args(argv)
    raiz = a.raiz.resolve()
    if not raiz.is_dir():
        print(f"Não achei a pasta {raiz}")
        return 1
    remoto = None if a.drive is None and not (a.so_drive or a.arrumar_drive) else (a.drive or f"gdrive:{pasta_drive()}")
    lista = a.lista or raiz.parent / "zips_movidos.txt"

    if a.arrumar_drive:
        return arrumar_drive(remoto, a.mover, a.paralelo)

    if a.so_drive:
        if not lista.is_file():
            print(f"Não achei a lista {lista}")
            return 1
        mudancas = []
        for linha in lista.read_text(encoding="utf-8").splitlines():
            de, _, para = linha.partition("\t")
            if de:
                mudancas.append((de, para or None))
        if a.mover:
            aplicar_no_drive(remoto, mudancas, a.paralelo)
        else:
            print(f"SIMULAÇÃO: {len(mudancas)} mudança(s) no Drive seriam feitas (use --mover para valer)")
        return 0

    print("MOVENDO" if a.mover else "SIMULAÇÃO (nada é mexido; use --mover para valer)", "em", raiz, flush=True)
    total = repetidos = pastas = 0
    mudancas: list[tuple[str, str | None]] = []
    registro = lista.open("a", encoding="utf-8") if a.mover else None  # gravada a cada arquivo: sobrevive a queda
    for tipo, mes in pastas_do_tipo(raiz):
        pastas += 1
        if pastas % 50 == 0:
            print(f"  ... {pastas} pasta(s) conferida(s)", flush=True)
        for de, para in arquivos._mover_antigos(tipo, mes, simular=not a.mover):
            de_rel = de.relative_to(raiz).as_posix()
            para_rel = None if para is None else para.relative_to(raiz).as_posix()
            mudancas.append((de_rel, para_rel))
            if registro:
                registro.write(f"{de_rel}\t{para_rel or ''}\n")
                registro.flush()
            if para is None:
                repetidos += 1
                print(f"  {de_rel}\n    -> cópia repetida: " + ("apagada" if a.mover else "será apagada"), flush=True)
            else:
                total += 1
                print(f"  {de_rel}\n    -> {para_rel}", flush=True)
    verbo = "movido(s)" if a.mover else "a mover"
    print(f"\n{total} arquivo(s) {verbo}; {repetidos} cópia(s) repetida(s); {pastas} pasta(s) conferida(s).", flush=True)
    if registro:
        registro.close()
        if mudancas:
            print(f"Lista salva em {lista}", flush=True)
    if remoto is not None:
        if a.mover:
            aplicar_no_drive(remoto, mudancas, a.paralelo)
        elif mudancas:
            print(f"No Drive seriam feitas {len(mudancas)} mudança(s), {a.paralelo} por vez.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
