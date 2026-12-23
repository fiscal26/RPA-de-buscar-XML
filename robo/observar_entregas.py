"""Frente 03. Compara a pasta ATF de um escritório de teste com uma exportação local de xml_entregas."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

from armazenamento import PASTA_CONTEXTOS, normalizar_id_contexto, subpasta_existente_validada


def observar(raiz: Path, org: str, entregas: list[dict]) -> dict:
    org = normalizar_id_contexto(org)
    portal = subpasta_existente_validada(raiz, PASTA_CONTEXTOS, "portal")
    prefixo = f"org_{org}"
    pastas = [p.name for p in portal.iterdir() if p.name == prefixo or p.name.startswith(prefixo + "--")]
    if len(pastas) != 1:
        raise ValueError("Esperada uma única pasta do escritório de teste.")
    atf = subpasta_existente_validada(portal, pastas[0], "sefaz_pb")
    # Mesmos arquivos visíveis para a cópia, inclusive os que ainda não atingiram a idade mínima.
    arquivos = subprocess.run(
        ["rclone", "lsjson", str(atf.resolve()), "--recursive", "--files-only", "--hash", "--hash-type", "MD5",
         "--exclude", ".v2-*", "--exclude", "_diagnostico/**", "--exclude", "/*/empresa.json"],
        check=True, capture_output=True, text=True,
    )
    registros = {(r["caminho"], r["md5"]): r for r in entregas if r["org_id"] == org}
    sem_registro, cancelados = [], []
    total = 0
    for item in json.loads(arquivos.stdout):
        total += 1
        caminho = (atf.relative_to(raiz) / item["Path"]).as_posix()
        registro = registros.get((caminho, item["Hashes"]["md5"]))
        if registro is None or registro["tamanho"] != item["Size"]:
            sem_registro.append(caminho)
        elif registro["estado"] == "cancelada":
            cancelados.append(caminho)
    return {"total": total, "sem_registro": sorted(sem_registro), "cancelados_em_disco": sorted(cancelados)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("raiz", type=Path)
    parser.add_argument("escritorio")
    args = parser.parse_args()
    print(json.dumps(observar(args.raiz, args.escritorio, json.load(sys.stdin)), ensure_ascii=False, indent=2))
