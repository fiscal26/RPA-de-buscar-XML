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

Cada mudança do Drive é anotada em <pasta acima da raiz>/.mover_zips_pendentes_drive.json ANTES de o arquivo local ser
mexido e só sai de lá depois que o Drive confirma o destino (mesmo MD5 do arquivo local). Se o Drive falhar,
o script termina com código 1 e a próxima execução com --mover --drive retoma as pendências (pode repetir
quantas vezes precisar: o que já foi feito não é refeito). Se o Drive não tiver nem a origem nem o destino
(arquivo fora da janela do envio automático), o arquivo local é enviado para o destino.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import arquivos  # noqa: E402
import suspensos  # noqa: E402

# só as pastas de notas que vêm de Minhas Mensagens (faturas, extrato etc. não mudam)
TIPOS_XML = ("nfe_saida", "nfe_entrada", "nfce", "cte_rem", "cte_dest")
_MES = re.compile(r"\d{6}|\d{4}-\d{2}")


def pastas_do_tipo(raiz: Path):
    """(pasta do tipo, pasta da competência) em qualquer nível abaixo de raiz: serve tanto para
    "Arquivos baixados/<empresa>/<MMAAAA>" quanto para "Arquivos por empresa v2/.../<MMAAAA>"."""
    nomes = [arquivos.TIPOS[t] for t in TIPOS_XML]
    for mes in sorted(p for p in raiz.rglob("*") if p.is_dir() and not p.is_symlink() and _MES.fullmatch(p.name)):
        for tipo in sorted(mes.iterdir()):
            if tipo.is_dir() and not tipo.is_symlink() and any(tipo.name == n or tipo.name.startswith(n + " - R$") for n in nomes):
                yield tipo, mes


def pasta_drive() -> str:
    try:
        for linha in Path("/etc/lotivisse/xml-drive.env").read_text().splitlines():
            if linha.startswith("PASTA_DRIVE="):
                return linha.split("=", 1)[1].strip()
    except OSError:
        pass
    return "RPA XML LotiVisse"


PENDENCIAS = ".mover_zips_pendentes_drive.json"


class FalhaDrive(Exception):
    pass


def md5(arq: Path) -> str:
    return hashlib.md5(arq.read_bytes()).hexdigest()


class Pendencias:
    """Mudanças do Drive ainda não confirmadas, gravadas em disco a cada alteração (troca atômica)."""

    def __init__(self, raiz: Path):
        # fica ao lado da raiz, não dentro: o envio automático copia a raiz inteira para o Drive do escritório
        self.arquivo = raiz.parent / PENDENCIAS
        try:
            self.itens: list[dict] = json.loads(self.arquivo.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.itens = []

    def gravar(self):
        if not self.itens:
            self.arquivo.unlink(missing_ok=True)
            return
        tmp = self.arquivo.with_name(self.arquivo.name + ".tmp")
        tmp.write_text(json.dumps(self.itens, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.arquivo)

    def anotar(self, origem: str, destino: str, hash_md5: str):
        self.itens = [i for i in self.itens if i["origem"] != origem]
        self.itens.append({"origem": origem, "destino": destino, "md5": hash_md5})
        self.gravar()

    def concluir(self, item: dict):
        self.itens = [i for i in self.itens if i != item]
        self.gravar()


def _rclone(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["rclone", *args], capture_output=True, text=True)


def _erro(r: subprocess.CompletedProcess) -> str:
    linhas = (r.stderr or "").strip().splitlines()
    return linhas[-1] if linhas else f"código {r.returncode}"


def estado_remoto(caminho: str) -> dict | None:
    """{"md5": ..., "tamanho": ...} do arquivo no Drive; None se não existe. Falha de acesso = FalhaDrive."""
    r = _rclone("lsjson", "--hash", "--files-only", "--no-mimetype", caminho)
    if r.returncode != 0:
        if any(t in (r.stderr or "").lower() for t in ("not found", "doesn't exist", "no such file")):
            return None
        raise FalhaDrive(_erro(r))
    try:
        itens = json.loads(r.stdout or "[]")
    except ValueError:
        raise FalhaDrive("resposta do rclone ilegível") from None
    if not itens:
        return None
    return {"md5": ((itens[0].get("Hashes") or {}).get("md5") or "").lower(), "tamanho": itens[0].get("Size")}


def _confere(estado: dict | None, item: dict, local: Path) -> bool:
    if estado is None:
        return False
    if estado["md5"]:
        return estado["md5"] == item["md5"]
    return estado["tamanho"] == local.stat().st_size  # remoto sem MD5: confere ao menos o tamanho


def aplicar(remoto: str, raiz: Path, item: dict) -> str:
    """Deixa o Drive com o destino igual ao arquivo local e sem a origem. Pode ser repetido sem efeito extra."""
    origem, destino = f"{remoto}/{item['origem']}", f"{remoto}/{item['destino']}"
    local = raiz / item["destino"]
    if not local.is_file() or md5(local) != item["md5"]:
        raise FalhaDrive(f"o arquivo local {item['destino']} mudou ou sumiu; confira antes de repetir")
    no_destino = estado_remoto(destino)
    if no_destino is not None and not _confere(no_destino, item, local):
        raise FalhaDrive(f"já existe outro arquivo em {item['destino']} no Drive; confira")
    na_origem = estado_remoto(origem)
    if no_destino is None:
        if na_origem is not None and _confere(na_origem, item, local):
            r = _rclone("moveto", origem, destino)
            feito = "movido dentro do Drive"
        else:
            r = _rclone("copyto", str(local), destino)  # fora da janela do envio automático: manda o local
            feito = "enviado do servidor"
        if r.returncode != 0:
            raise FalhaDrive(_erro(r))
        if not _confere(estado_remoto(destino), item, local):
            raise FalhaDrive(f"o Drive não confirmou {item['destino']}")
        na_origem = estado_remoto(origem)
    else:
        feito = "destino já conferido"
    if na_origem is not None:  # só apaga a cópia antiga depois de conferir o destino
        if not _confere(na_origem, item, local):
            raise FalhaDrive(f"no Drive, {item['origem']} é diferente do arquivo movido; não apaguei")
        r = _rclone("deletefile", origem)
        if r.returncode != 0:
            raise FalhaDrive(_erro(r))
        feito += "; cópia antiga apagada"
    return feito


def comando_drive(remoto: str, origem: str, destino: str) -> str:
    cmd = ["rclone", "moveto", f"{remoto}/{origem}", f"{remoto}/{destino}"]
    return "      Drive: " + " ".join(f'"{c}"' if " " in c else c for c in cmd)


def retomar(remoto: str, raiz: Path, pendencias: Pendencias, fora: frozenset = frozenset()) -> int:
    """Tenta de novo cada pendência do Drive. Devolve quantas continuam pendentes. Escritório suspenso fica pendente
    (PO-78-27/30: nada novo vai ao Drive dele)."""
    for item in list(pendencias.itens):
        if any(org in item["origem"] or org in item["destino"] for org in fora):
            print(f"  {item['origem']}\n      Drive: escritório suspenso; fica pendente")
            continue
        try:
            feito = aplicar(remoto, raiz, item)
        except (FalhaDrive, OSError) as e:
            print(f"  {item['origem']}\n    -> {item['destino']}\n      Drive: NÃO consegui ({e}); fica pendente")
            continue
        pendencias.concluir(item)
        print(f"  {item['origem']}\n    -> {item['destino']}\n      Drive: ok ({feito})")
    return len(pendencias.itens)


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
    no_drive = a.mover and remoto is not None
    fora: frozenset = frozenset()
    if no_drive:  # PO-78-27/30: sem uma lista atual não há como saber quem está suspenso; nada é feito
        try:
            fora = frozenset(suspensos.suspensos_para_copia(raiz) or [])
        except suspensos.ListaSuspensosInvalida as e:
            print(f"Não mexi em nada: {e}")
            return 1
    pendencias = Pendencias(raiz)
    print("MOVENDO" if a.mover else "SIMULAÇÃO (nada é mexido; use --mover para valer)", "em", raiz)
    if pendencias.itens:
        print(f"\n{len(pendencias.itens)} mudança(s) do Drive pendente(s) de execuções anteriores:")
        if no_drive:
            retomar(remoto, raiz, pendencias, fora)
        else:
            for item in pendencias.itens:
                print(f"  {item['origem']}\n    -> {item['destino']}")
            print("  (para concluir, rode de novo com --mover --drive)")
        print()

    def anotar(de: Path, para: Path | None, igual_a: Path | None):  # antes de mexer no disco local
        pendencias.anotar(de.relative_to(raiz).as_posix(), (para or igual_a).relative_to(raiz).as_posix(), md5(de))

    total = repetidos = 0
    ja_pendentes = len(pendencias.itens)
    for tipo, mes in pastas_do_tipo(raiz):
        if any(org in tipo.relative_to(raiz).as_posix() for org in fora):
            continue  # suspenso: nem o local muda (o Drive dele ficaria desencontrado na reativação)
        for de, para in arquivos._mover_antigos(tipo, mes, simular=not a.mover,
                                                antes_de_mexer=anotar if no_drive else None):
            if para is None:
                repetidos += 1
                print(f"  {de.relative_to(raiz)}\n    -> já existe igual na pasta da competência; a cópia repetida "
                      + ("foi apagada" if a.mover else "será apagada"))
            else:
                total += 1
                print(f"  {de.relative_to(raiz)}\n    -> {para.relative_to(raiz)}")
            if remoto is not None and not a.mover and para is not None:
                print(comando_drive(remoto, de.relative_to(raiz).as_posix(), para.relative_to(raiz).as_posix()))
    if no_drive and len(pendencias.itens) > ja_pendentes:
        print(f"\nDrive ({len(pendencias.itens) - ja_pendentes} mudança(s)):")
        retomar(remoto, raiz, pendencias, fora)
    verbo = "movido(s)" if a.mover else "a mover"
    print(f"\n{total} arquivo(s) {verbo}; {repetidos} cópia(s) repetida(s).")
    if pendencias.itens:
        print(f"ATENÇÃO: {len(pendencias.itens)} mudança(s) do Drive pendente(s), anotada(s) em {pendencias.arquivo}. "
              "Rode de novo com --mover --drive.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
