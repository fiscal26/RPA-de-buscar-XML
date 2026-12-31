"""Spec 06, R33/R34, cópia periódica: raiz montada pelo próprio produto para dois escritórios com o MESMO código e
apelido de empresa, com conferência de XML, registros, travas, cache, temporário e não identificados. Roda o rclone real com as
opções copiadas de servidor/drive.sh e lista o que chegou. Drive = pasta local. Dados fictícios."""
import os
import re
import shlex
import subprocess
import time
from pathlib import Path

import pytest

import arquivos
import drive_pdfs
from armazenamento import ContextoArmazenamento, abrir_empresa, area_do_contexto, pasta_da_competencia
from util import IE_EMPRESA, nfe

ORGS = {"00000000-0000-4000-8000-0000000000a1": "Contabil A", "00000000-0000-4000-8000-0000000000b2": "Contabil B"}
CNPJ, OUTRO = "11222333000181", "45723174000110"
DRIVE_SH = Path(__file__).resolve().parents[2] / "servidor" / "drive.sh"


def _opcoes_da_copia(raiz: Path, remoto: str) -> list[str]:
    texto = DRIVE_SH.read_text(encoding="utf-8")
    m = re.search(r"^ExecStart=/usr/bin/flock -w 60 \S+ (/usr/bin/rclone copy .*?--log-level NOTICE)$", texto, re.S | re.M)
    cmd = m.group(1).replace("\\\n", " ").replace("/home/lotivisse/xml/arquivos", str(raiz)).replace('"gdrive:${PASTA_DRIVE}"', remoto)
    partes = shlex.split(cmd)
    i = partes.index("--log-file")
    del partes[i:i + 2]
    return ["rclone", *partes[1:]]


def _montar(raiz: Path, com_conferencia: bool):
    for org, nome in ORGS.items():
        ctx = ContextoArmazenamento("portal", org, "sefaz_pb", "ie", IE_EMPRESA, "Padaria", "7", nome)
        alvo = arquivos.Alvo(IE_EMPRESA, CNPJ, ["nfe_saida"])
        v1 = nfe(CNPJ, OUTRO, 1, ie_emit=IE_EMPRESA, valor=10)
        brutos = [("a.xml", v1), ("b.xml", nfe(CNPJ, OUTRO, 2, ie_emit=IE_EMPRESA, valor=20))]
        if com_conferencia:
            brutos.append(("c.xml", v1.replace(b"<xNome>DESTINATARIO", b"<xNome>DESTINATARIO 2")))  # outra versão da nota 1
        with abrir_empresa(raiz, ctx) as empresa:
            arquivos.salvar_originais(brutos, empresa, alvo, "nfe_saida", "2026-09")
            mes = pasta_da_competencia(empresa, "2026-09")
            (mes / ".v2-abc123.zip").write_bytes(b"PK temporario")  # gravação interrompida
        cache = area_do_contexto(raiz, "_cache", "portal", org, CNPJ)
        (cache / "indice.json").write_text("{}")
        (area_do_contexto(raiz, "_nao_identificados", "portal", org, "00000000-0000-4000-8000-00000000e1e1") / "x.zip").write_bytes(b"PK")
        (area_do_contexto(raiz, "_diagnostico", "portal", org, "00000000-0000-4000-8000-00000000e1e1") / "log.txt").write_text("diag")
    (raiz / "_diagnostico").mkdir(exist_ok=True)
    (raiz / "_diagnostico" / "publicacao-drive.lock").touch()
    drive_pdfs.escrever_exclusoes_copia(raiz, raiz / "_diagnostico" / "drive-exclusoes.txt")
    velho = time.time() - 3600
    for p in raiz.rglob("*"):
        os.utime(p, (velho, velho), follow_symlinks=False)


INTERNO = re.compile(r"(^|/)(_diagnostico|_cache|_travas|_nao_identificados|_sem_empresa|_relatorios)(/|$)|(^|/)\.v2-|"
                     r"(^|/)empresa\.json$|\.lock$|\.json$")


@pytest.mark.parametrize("com_conferencia", [False, True], ids=["controle", "com-conferencia"])
def test_copia_periodica_nao_leva_interno_e_separa_escritorios(tmp_path, monkeypatch, com_conferencia):
    raiz, drive = tmp_path / "arquivos", tmp_path / "drive"
    raiz.mkdir()
    drive.mkdir()
    _montar(raiz, com_conferencia)
    conf = tmp_path / "rclone.conf"
    conf.write_text(f"[gdrive]\ntype = alias\nremote = {drive}\n")
    env = {k: v for k, v in os.environ.items() if "proxy" not in k.lower()} | {"RCLONE_CONFIG": str(conf)}
    cmd = _opcoes_da_copia(raiz, "gdrive:RPA")
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=120)
    assert r.returncode == 0, r.stderr[-800:]
    no_servidor = sorted(p.relative_to(raiz).as_posix() for p in raiz.rglob("*") if p.is_file())
    chegou = sorted(p.relative_to(drive / "RPA").as_posix() for p in (drive / "RPA").rglob("*") if p.is_file())
    print("\nSERVIDOR:", *no_servidor, sep="\n  ")
    print("DRIVE:", *chegou, sep="\n  ")
    internos = [c for c in chegou if INTERNO.search(c)]
    assert not internos, internos
    for org in ORGS:
        dele = [c for c in chegou if f"/org_{org}" in c]
        assert dele and all(c.startswith(f"Arquivos por empresa v2/portal/org_{org}--") for c in dele), dele
    assert len(chegou) == len({c for c in chegou}) and len([c for c in chegou if c.endswith("a.xml") or "2026-09" in c]) >= 2
    conferencia = [c for c in chegou if "/Conferir XML/" in c]
    print("CONFERIR XML NO DRIVE:", conferencia)
    if not com_conferencia:
        assert not conferencia
