"""PO-78-27/28/30: a ferramenta manual mover_zips_antigos.py --mover --drive também não pode mandar nada novo ao
Drive do escritório suspenso (hoje ela faz copyto do arquivo local quando o Drive não tem origem nem destino).
rclone real, local → local; nenhum Drive, dados fictícios."""
from __future__ import annotations

import os
from pathlib import Path

import pytest

import mover_zips_antigos as m
import suspensos
from armazenamento import ContextoArmazenamento, abrir_empresa, criar_subpasta_validada, pasta_da_competencia

RCLONE = Path("/usr/bin/rclone")
pytestmark = pytest.mark.skipif(not RCLONE.is_file(), reason="rclone indisponível")
S = "00000000-0000-4000-8000-0000000000a1"  # suspenso
B = "00000000-0000-4000-8000-0000000000b1"  # ativo


def _zip_antigo(raiz: Path, org: str) -> Path:
    """ZIP do layout antigo, dentro da pasta do tipo, na árvore v2 do escritório."""
    ctx = ContextoArmazenamento("portal", org, "nfe_emitidas", "cnpj", "11222333000181", "Padaria", "15", "Contábil")
    with abrir_empresa(raiz, ctx) as empresa:
        mes = pasta_da_competencia(empresa, "2026-11")
    tipo = criar_subpasta_validada(mes, "NF-e Saida - R$ 10,00")
    arq = tipo / "NF-e Saida 2026-11.zip"
    arq.write_bytes(b"PK\x03\x04 ficticio " + org.encode())
    return mes


def test_mover_zips_com_drive_nao_envia_nada_ao_suspenso_e_move_o_ativo(tmp_path_factory, monkeypatch):
    base = tmp_path_factory.mktemp("mz")
    raiz, nuvem = base / "arquivos", base / "drive"
    raiz.mkdir()
    nuvem.mkdir()
    (base / "rclone.conf").touch()
    monkeypatch.setenv("RCLONE_CONFIG", str(base / "rclone.conf"))
    for org in (S, B):
        _zip_antigo(raiz, org)
    suspensos.gravar(raiz, [S], ativos=[B]) if "ativos" in suspensos.gravar.__code__.co_varnames \
        else suspensos.gravar(raiz, [S])  # robô ligado, lista em dia
    m.main([str(raiz), "--mover", "--drive", str(nuvem)])
    no_drive = [p.relative_to(nuvem).as_posix() for p in nuvem.rglob("*") if p.is_file()]
    assert not [p for p in no_drive if S in p], no_drive  # nada novo no Drive do suspenso
    assert any(B in p and p.endswith("/112026/NF-e Saida 2026-11.zip") for p in no_drive), no_drive


def test_mover_zips_com_drive_e_lista_vencida_nao_mexe_no_drive(tmp_path_factory, monkeypatch):
    """Sem uma lista atual não há como saber quem está suspenso: nada vai ao Drive (S1/PO-78-30)."""
    from datetime import datetime, timedelta, timezone
    base = tmp_path_factory.mktemp("mz")
    raiz, nuvem = base / "arquivos", base / "drive"
    raiz.mkdir()
    nuvem.mkdir()
    (base / "rclone.conf").touch()
    monkeypatch.setenv("RCLONE_CONFIG", str(base / "rclone.conf"))
    _zip_antigo(raiz, S)
    suspensos.gravar(raiz, [], agora=datetime.now(timezone.utc) - timedelta(days=1))  # S suspenso depois disso
    codigo = m.main([str(raiz), "--mover", "--drive", str(nuvem)])
    assert not any(p.is_file() for p in nuvem.rglob("*"))
    assert codigo != 0
