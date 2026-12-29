"""Frente 03. Compara a pasta ATF de um escritório de teste com uma exportação local de xml_entregas e, com --drive, com
o que já está no Drive (só leitura): sobra o que ninguém entregou. A NFS-e da pasta antiga não tem registro no banco: com --drive, é
comparada direto com o Drive."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from armazenamento import PASTA_CONTEXTOS, normalizar_id_contexto, subpasta_existente_validada


def _listar(pasta: str) -> list[dict]:
    # Mesmos arquivos visíveis para a cópia, inclusive os que ainda não atingiram a idade mínima.
    r = subprocess.run(
        ["rclone", "lsjson", pasta, "--recursive", "--files-only", "--hash", "--hash-type", "MD5",
         "--exclude", ".v2-*", "--exclude", "_diagnostico/**", "--exclude", "/*/empresa.json",
         "--exclude", "/*/Dossiê MEI/Faturamento MEI *.json"],
        capture_output=True, text=True,
    )
    if r.returncode == 3:  # a pasta ainda não existe
        return []
    r.check_returncode()
    return json.loads(r.stdout)


def observar(raiz: Path, org: str, entregas: list[dict], drive: str | None = None) -> dict:
    org = normalizar_id_contexto(org)
    portal = subpasta_existente_validada(raiz, PASTA_CONTEXTOS, "portal")
    prefixo = f"org_{org}"
    pastas = [p.name for p in portal.iterdir() if p.name == prefixo or p.name.startswith(prefixo + "--")]
    if len(pastas) != 1:
        raise ValueError("Esperada uma única pasta do escritório de teste.")
    pasta = (portal / pastas[0] / "sefaz_pb").relative_to(raiz)
    # escritório que só usa a NFS-e não tem esta pasta
    atf = subpasta_existente_validada(portal, pastas[0], "sefaz_pb") if (raiz / pasta).is_dir() else None
    no_drive = {(i["Path"], i["Hashes"]["md5"]) for i in _listar(f"{drive.rstrip('/')}/{pasta.as_posix()}")} if drive and atf else set()
    registros = {(r["caminho"], r["md5"]): r for r in entregas if r["org_id"] == org}
    sem_registro, cancelados = [], []
    total = 0
    for item in _listar(str(atf.resolve())) if atf else ():
        total += 1
        caminho = (pasta / item["Path"]).as_posix()
        registro = registros.get((caminho, item["Hashes"]["md5"]))
        if registro is None or registro["tamanho"] != item["Size"]:
            if (item["Path"], item["Hashes"]["md5"]) not in no_drive:
                sem_registro.append(caminho)
        elif registro["estado"] == "cancelada":
            cancelados.append(caminho)
    saida = {"total": total, "sem_registro": sorted(sem_registro), "cancelados_em_disco": sorted(cancelados)}
    if drive and (portal / pastas[0] / "nfse_nacional").is_dir():
        nfse = subpasta_existente_validada(portal, pastas[0], "nfse_nacional")
        caminho = nfse.relative_to(raiz).as_posix()
        la = {(i["Path"], i["Hashes"]["md5"]) for i in _listar(f"{drive.rstrip('/')}/{caminho}")}
        aqui = _listar(str(nfse.resolve()))
        saida |= {"total_nfse": len(aqui), "nfse_fora_do_drive": sorted(f"{caminho}/{i['Path']}" for i in aqui if (i["Path"], i["Hashes"]["md5"]) not in la)}
    return saida


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raiz", type=Path)
    parser.add_argument("escritorio")
    parser.add_argument("--drive", help="pasta de destino, como gdrive:<pasta do drive.sh>")
    args = parser.parse_args()
    print(json.dumps(observar(args.raiz, args.escritorio, json.load(sys.stdin), args.drive), ensure_ascii=False, indent=2))
