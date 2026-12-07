"""Leva para a pasta da competência os ZIPs (e XMLs) do ATF que versões anteriores do robô guardaram
dentro da pasta do tipo. Ex.:
    015-Padaria Central/112026/NF-e Saida - R$ 48.213,90/NF-e Saida 2026-11.zip
 -> 015-Padaria Central/112026/NF-e Saida 2026-11.zip
O nome do arquivo não muda. A pasta do tipo (com o total e os PDFs) continua onde está.

Na VPS (primeiro só mostra o que faria, sem mexer em nada):
    sudo -u lotivisse /home/lotivisse/xml/venv/bin/python /home/lotivisse/xml/app/robo/mover_zips_antigos.py /home/lotivisse/xml/arquivos
Para mover de verdade, acrescente --mover. Com --drive, verifica e coloca a cópia no novo caminho do Google Drive:
    ... /home/lotivisse/xml/app/robo/mover_zips_antigos.py /home/lotivisse/xml/arquivos --mover --drive

Cada mudança do Drive é anotada em <pasta acima da raiz>/.mover_zips_pendentes_drive.json ANTES de o arquivo local ser
mexido e só sai de lá depois que o conteúdo no destino for verificado por SHA-256. A cópia remota antiga permanece
até o destino ser comprovado. Se o Drive falhar,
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


def hash_local(arq: Path, algoritmo: str) -> str:
    digest = hashlib.new(algoritmo)
    with arq.open("rb") as dados:
        for bloco in iter(lambda: dados.read(1024 * 1024), b""):
            digest.update(bloco)
    return digest.hexdigest()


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

    def anotar(self, origem: str, destino: str, hash_md5: str, hash_sha256: str):
        self.itens = [i for i in self.itens if i["origem"] != origem]
        self.itens.append({"origem": origem, "destino": destino, "md5": hash_md5, "sha256": hash_sha256})
        self.gravar()

    def concluir(self, item: dict):
        self.itens = [i for i in self.itens if i != item]
        self.gravar()


def _rclone(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["rclone", *args], capture_output=True, text=True)


def _erro(r: subprocess.CompletedProcess) -> str:
    linhas = (r.stderr or "").strip().splitlines()
    return linhas[-1] if linhas else f"código {r.returncode}"


def existe_remoto(caminho: str) -> bool:
    """Lista a pasta, pois uma consulta pelo nome pode ocultar homônimos no Drive."""
    pasta, nome = caminho.rsplit("/", 1)
    r = _rclone("lsjson", "--no-mimetype", "--timeout", "60s", pasta)
    if r.returncode != 0:
        if any(t in (r.stderr or "").lower() for t in ("not found", "doesn't exist", "no such file")):
            return False
        raise FalhaDrive(_erro(r))
    try:
        itens = json.loads(r.stdout or "[]")
    except ValueError:
        raise FalhaDrive("resposta do rclone ilegível") from None
    if not isinstance(itens, list) or any(not isinstance(item, dict) or not isinstance(item.get("Name"), str) for item in itens):
        raise FalhaDrive("resposta do rclone ilegível")
    encontrados = [item for item in itens if item["Name"] == nome]
    if len(encontrados) > 1 or (encontrados and encontrados[0].get("IsDir") is not False):
        raise FalhaDrive("o Drive não identificou um único arquivo nesse caminho")
    return bool(encontrados)


def sha256_remoto(caminho: str) -> str:
    r = _rclone("hashsum", "SHA-256", "--download", "--timeout", "60s", caminho)
    if r.returncode != 0:
        raise FalhaDrive(_erro(r))
    linhas = r.stdout.splitlines()
    partes = linhas[0].split(maxsplit=1) if len(linhas) == 1 else []
    if not partes or not re.fullmatch(r"[a-fA-F0-9]{64}", partes[0]):
        raise FalhaDrive("o Drive não comprovou o conteúdo do arquivo")
    return partes[0].lower()


def aplicar(remoto: str, raiz: Path, item: dict) -> str:
    """Deixa o Drive com o destino igual ao arquivo local e sem a origem. Pode ser repetido sem efeito extra."""
    origem, destino = f"{remoto}/{item['origem']}", f"{remoto}/{item['destino']}"
    local = raiz / item["destino"]
    if not local.is_file():
        raise FalhaDrive(f"o arquivo local {item['destino']} mudou ou sumiu; confira antes de repetir")
    esperado = hash_local(local, "sha256")
    legado = item.get("sha256") is None
    if (legado and hash_local(local, "md5") != item["md5"]) or (not legado and item["sha256"] != esperado):
        raise FalhaDrive(f"o arquivo local {item['destino']} mudou; confira antes de repetir")
    no_destino = existe_remoto(destino)
    if no_destino and sha256_remoto(destino) != esperado:
        raise FalhaDrive(f"já existe outro arquivo em {item['destino']} no Drive; confira")
    na_origem = existe_remoto(origem)
    if na_origem and sha256_remoto(origem) != esperado:
        raise FalhaDrive(f"no Drive, {item['origem']} é diferente do arquivo movido; não apaguei")
    if not no_destino:
        r = _rclone("copyto", str(local), destino, "--immutable")
        if r.returncode != 0:
            raise FalhaDrive(_erro(r))
        if not existe_remoto(destino) or sha256_remoto(destino) != esperado:
            raise FalhaDrive(f"o Drive não confirmou {item['destino']}")
        feito = "enviado do servidor e conferido"
        # Neste intervalo, o Drive ainda contém as duas cópias. Confere novamente a antiga.
        na_origem = existe_remoto(origem)
        if na_origem and sha256_remoto(origem) != esperado:
            raise FalhaDrive(f"no Drive, {item['origem']} mudou durante a cópia; não apaguei")
    else:
        feito = "destino já conferido"
    if na_origem:
        r = _rclone("deletefile", origem)
        if r.returncode != 0:
            raise FalhaDrive(_erro(r))
        feito += "; cópia antiga apagada"
    return feito


def retomar(remoto: str, raiz: Path, pendencias: Pendencias) -> int:
    """Tenta de novo cada pendência do Drive. Devolve quantas continuam pendentes."""
    for item in list(pendencias.itens):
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
    pendencias = Pendencias(raiz)
    print("MOVENDO" if a.mover else "SIMULAÇÃO (nada é mexido; use --mover para valer)", "em", raiz)
    if pendencias.itens:
        print(f"\n{len(pendencias.itens)} mudança(s) do Drive pendente(s) de execuções anteriores:")
        if no_drive:
            retomar(remoto, raiz, pendencias)
        else:
            for item in pendencias.itens:
                print(f"  {item['origem']}\n    -> {item['destino']}")
            print("  (para concluir, rode de novo com --mover --drive)")
        print()

    anotadas = 0

    def anotar(de: Path, para: Path | None, igual_a: Path | None):  # antes de mexer no disco local
        nonlocal anotadas
        pendencias.anotar(de.relative_to(raiz).as_posix(), (para or igual_a).relative_to(raiz).as_posix(),
                          hash_local(de, "md5"), hash_local(de, "sha256"))
        anotadas += 1

    total = repetidos = 0
    for tipo, mes in pastas_do_tipo(raiz):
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
                print(f"      Drive: verificar e copiar de {remoto}/{de.relative_to(raiz).as_posix()} "
                      f"para {remoto}/{para.relative_to(raiz).as_posix()}")
    if no_drive and anotadas:
        print(f"\nDrive ({anotadas} mudança(s) anotada(s)):")
        retomar(remoto, raiz, pendencias)
    verbo = "movido(s)" if a.mover else "a mover"
    print(f"\n{total} arquivo(s) {verbo}; {repetidos} cópia(s) repetida(s).")
    if pendencias.itens:
        print(f"ATENÇÃO: {len(pendencias.itens)} mudança(s) do Drive pendente(s), anotada(s) em {pendencias.arquivo}. "
              "Rode de novo com --mover --drive.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
