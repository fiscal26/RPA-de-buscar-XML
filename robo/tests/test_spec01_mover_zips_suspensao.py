"""PO-78-27/28/30: a ferramenta manual mover_zips_antigos.py --mover --drive também não pode mandar nada novo ao
Drive do escritório suspenso (hoje ela faz copyto do arquivo local quando o Drive não tem origem nem destino).
rclone real, local → local; nenhum Drive, dados fictícios."""
from __future__ import annotations

from pathlib import Path

import pytest

import mover_zips_antigos as m
import suspensos
from test_spec01_s6_c import _Banco, _casa, _linha
from util import IE_EMPRESA
from armazenamento import ContextoArmazenamento, abrir_empresa, criar_subpasta_validada, pasta_da_competencia

RCLONE = Path("/usr/bin/rclone")
pytestmark = pytest.mark.skipif(not RCLONE.is_file(), reason="rclone indisponível")
S = "00000000-0000-4000-8000-0000000000a1"  # suspenso
B = "00000000-0000-4000-8000-0000000000b1"  # ativo


def _zip_antigo(raiz: Path, org: str) -> Path:
    """ZIP do layout antigo, dentro da pasta do tipo, na árvore v2 do escritório."""
    ctx = ContextoArmazenamento("portal", org, "sefaz_pb", "ie", IE_EMPRESA, "Padaria", "15", "Contábil")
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
    # A cópia ainda vê uma lista local recente de antes da suspensão. A autorização vem do banco.
    suspensos.gravar(raiz, [], ativos=[S, B])
    banco = _Banco(base, [_linha(S, False), _linha(B, True)])
    try:
        monkeypatch.setenv("SSL_CERT_FILE", str(banco.cert))
        monkeypatch.setenv("no_proxy", "localhost")
        monkeypatch.setattr(m, "CONFIG", _casa(base, banco.porta) / "config.json")
        m.main([str(raiz), "--mover", "--drive", str(nuvem)])
    finally:
        banco.parar()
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
    monkeypatch.setattr(m, "CONFIG", base / "inexistente.json")
    codigo = m.main([str(raiz), "--mover", "--drive", str(nuvem)])
    assert not any(p.is_file() for p in nuvem.rglob("*"))
    assert codigo != 0
