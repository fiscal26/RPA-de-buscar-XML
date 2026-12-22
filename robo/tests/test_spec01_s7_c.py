"""Spec 01, S7 (revisor C, 22/12/2026): áreas internas da raiz v2 na cópia periódica do Drive.

A unidade é executada a partir das linhas de servidor/drive.sh (rclone real com destino local). As áreas são criadas
pelas próprias funções do robô (area_do_contexto, Cache da NFS-e, reserva da caixa ATF, abrir_empresa). Dados
fictícios, nenhum serviço real."""
from __future__ import annotations

import os
import time
import uuid
from pathlib import Path

import pytest

import nfse
import suspensos
from armazenamento import area_do_contexto, liberar_caixa_atf, reservar_caixa_atf
from test_spec01_robo_parado_c import _rodar_unidade
from test_spec01_suspensos import A, B, _arquivo_do_escritorio

CNPJ = "11222333000181"
rclone_real = pytest.mark.skipif(not Path("/usr/bin/rclone").is_file(), reason="rclone indisponível")
INTERNAS = ("_cache", "_nao_identificados", "_sem_empresa", "_relatorios", "_caixas_atf", "_travas")


@pytest.fixture(autouse=True)
def config_vazia(tmp_path, monkeypatch):
    config = tmp_path / "rclone.conf"
    config.touch()
    monkeypatch.setenv("RCLONE_CONFIG", str(config))


def _envelhecer(raiz: Path):
    cinco_min = time.time() - 300  # passou do --min-age 2m
    for p in raiz.rglob("*"):
        if p.is_file() and "_diagnostico" not in p.parts:
            os.utime(p, (cinco_min, cinco_min))


def _areas_internas(raiz: Path, org: str) -> list[Path]:
    """O que o robô grava para o escritório fora de portal/org_<uuid>: cache da NFS-e, originais para conferência e
    anexos de outra empresa da mesma execução."""
    cache = nfse.Cache(area_do_contexto(raiz, "_cache", "portal", org, CNPJ))
    cache.indice["ultimo_nsu"] = 1
    cache.salvar()
    execucao = str(uuid.uuid4())
    feitos = [cache.pasta / "indice.json"]
    for area in ("_nao_identificados", "_sem_empresa"):
        arquivo = area_do_contexto(raiz, area, "portal", org, execucao) / "anexo.xml"
        arquivo.write_bytes(f"<nota org='{org}'/>".encode())
        feitos.append(arquivo)
    return feitos


def _no_drive(destino: Path) -> list[str]:
    return sorted(p.relative_to(destino).as_posix() for p in destino.rglob("*") if p.is_file())


@rclone_real
@pytest.mark.xfail(strict=True, reason="C15-P2-01: o filtro de suspensão só cobre portal/org_<uuid>; cache, originais "
                   "para conferência e anexos do escritório suspenso vão ao Drive (PO-78-28/30)")
def test_c15_suspenso_nao_tem_nada_novo_no_drive_nem_nas_areas_internas(tmp_path):
    raiz, destino, casa = tmp_path / "raiz", tmp_path / "drive", tmp_path / "casa"
    for p in (raiz, destino, casa):
        p.mkdir()
    internas_a = _areas_internas(raiz, A)
    b = _arquivo_do_escritorio(raiz, B, "b.xml")
    _envelhecer(raiz)
    suspensos.gravar(raiz, [A], ativos=[B])
    passos = _rodar_unidade(raiz, destino, casa)
    assert (destino / b.relative_to(raiz)).is_file(), f"controle: o vizinho não recebeu: {passos}"
    vazados = [x for x in _no_drive(destino) if A in x]
    assert vazados == [], f"arquivos do suspenso no Drive: {vazados}"
    assert all(not (destino / p.relative_to(raiz)).exists() for p in internas_a)


@rclone_real
@pytest.mark.xfail(strict=True, reason="C15-P2-02: áreas internas (cache, caixas ATF, travas, conferência) vão ao Drive, "
                   "contra docs/planos/integracao-isolamento-escritorios.md; o índice do cache e a reserva da caixa "
                   "regravados fazem a cópia com --immutable terminar com 6")
def test_c15_areas_internas_nunca_vao_ao_drive_e_a_copia_termina_bem(tmp_path):
    raiz, destino, casa = tmp_path / "raiz", tmp_path / "drive", tmp_path / "casa"
    for p in (raiz, destino, casa):
        p.mkdir()
    _arquivo_do_escritorio(raiz, B, "b.xml")  # abre a empresa: cria também _travas/<contexto>.lock
    _areas_internas(raiz, B)
    cache = nfse.Cache(area_do_contexto(raiz, "_cache", "portal", B, CNPJ))
    execucao = str(uuid.uuid4())
    caixa = reservar_caixa_atf(raiz, "login-ficticio", execucao)
    codigos = []
    for ciclo in (1, 2):
        suspensos.gravar(raiz, [], ativos=[B])
        _envelhecer(raiz)
        codigos.append([c for d, c in _rodar_unidade(raiz, destino, casa) if d == "ExecStart"][0])
        if ciclo == 1:  # nova consulta da NFS-e e nova execução no mesmo login do ATF
            cache.indice["ultimo_nsu"] = 2
            cache.salvar()
            liberar_caixa_atf(caixa, execucao)
            execucao = str(uuid.uuid4())
            caixa = reservar_caixa_atf(raiz, "login-ficticio", execucao)
    internas = [x for x in _no_drive(destino) if any(f"/{area}/" in f"/{x}" for area in INTERNAS)]
    assert internas == [], f"áreas internas no Drive: {internas}"
    assert codigos == [0, 0], f"código da cópia periódica por ciclo: {codigos}"
