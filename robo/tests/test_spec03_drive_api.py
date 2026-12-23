"""Spec 03: o adaptador real do Drive contra uma API v3 mínima local. Nenhum serviço externo."""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

import drive_api
from drive_api import Drive, DriveIndisponivel
from drive_de_mentira import DriveDeMentira, DrivePorHttp


@pytest.fixture
def lab(monkeypatch):
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    servidor = DrivePorHttp(DriveDeMentira())
    servidor.comandos, servidor.validade = [], timedelta(hours=1)

    def rclone(*args):
        servidor.comandos.append(args[0])
        if args[0] == "about":
            servidor.token, servidor.validade = "renovado", timedelta(hours=1)
        expira = f"{datetime.now(timezone.utc) + servidor.validade:%Y-%m-%dT%H:%M:%S}.123456789Z"  # como o rclone grava
        return json.dumps({"gdrive": {"token": json.dumps({"access_token": servidor.token, "expiry": expira})}})
    monkeypatch.setattr(drive_api, "_rclone", rclone)
    servidor.robo = Drive("gdrive", servidor.url)
    yield servidor
    servidor.srv.shutdown()


def test_ciclo_de_um_arquivo_por_identificador(lab):
    robo, dados = lab.robo, os.urandom(300_000)
    pasta, id_ = robo.novos_ids(2)
    assert robo.ver(id_) is None and robo.baixar(id_) is None
    assert robo.criar_pasta(pasta, "Empresas", "root") and not robo.criar_pasta(pasta, "Empresas", "root")
    assert robo.criar(id_, "a.zip", pasta, dados)
    assert robo.ver(id_) == {"id": id_, "nome": "a.zip", "md5": hashlib.md5(dados).hexdigest(), "lixeira": False, "pais": [pasta]}
    assert not robo.criar(id_, "a.zip", pasta, b"outro"), "repetir com o mesmo identificador não cria nem altera"
    assert robo.baixar(id_) == dados
    robo.atualizar(id_, b"novo")
    assert robo.baixar(id_) == b"novo"
    robo.atualizar(id_, b"")
    assert robo.baixar(id_) == b""
    robo.lixeira(id_)
    assert robo.ver(id_)["lixeira"] and robo.listar(pasta) == []


def test_busca_le_todas_as_paginas_e_escapa_o_nome(lab):
    for nome in ("a", "b", "c", "d", "Loja d'Água \\ 1"):
        lab.drive.pastas(nome)
    assert len(lab.robo.listar("root", so_pastas=True)) == 5
    assert [f["nome"] for f in lab.robo.listar("root", "Loja d'Água \\ 1")] == ["Loja d'Água \\ 1"]


def test_autorizacao_vencida_e_renovada_pelo_rclone_uma_vez(lab):
    lab.validade = timedelta(seconds=30)
    assert lab.robo.ver("x") is None and lab.robo.ver("x") is None
    assert lab.comandos == ["config", "about", "config"]


@pytest.mark.parametrize("codigo", [302, 400, 401, 403, 429, 500, 503])
def test_resposta_inesperada_nunca_vira_arquivo_ausente(lab, codigo):
    for acao in (lambda: lab.robo.ver("x"), lambda: lab.robo.novos_ids(1), lambda: lab.robo.criar("i", "n", "root", b"x"), lambda: lab.robo.lixeira("x")):
        lab.falhas = [codigo]
        with pytest.raises(DriveIndisponivel) as erro:
            acao()
        assert "ficticio" not in str(erro.value)
    lab.falhas = [0, codigo]  # a segunda etapa do envio
    with pytest.raises(DriveIndisponivel):
        lab.robo.criar("i", "n", "root", b"x")
    assert lab.robo.ver("i") is None


def test_envio_tem_limite_no_total_e_so_vai_ao_endereco_do_drive(lab, monkeypatch):
    monkeypatch.setattr(drive_api, "LIMITE_DO_ENVIO", -1)
    with pytest.raises(DriveIndisponivel):
        lab.robo.criar("i", "n", "root", b"x" * 100_000)
    assert lab.robo.ver("i") is None
    monkeypatch.setattr(drive_api, "LIMITE_DO_ENVIO", 60)
    lab.url = "http://outro.invalid"
    with pytest.raises(DriveIndisponivel, match="inesperado"):
        lab.robo.criar("i", "n", "root", b"x")


def test_rclone_sem_autorizacao_nao_mostra_a_configuracao(monkeypatch):
    monkeypatch.setattr(drive_api, "_rclone", lambda *a: json.dumps({"gdrive": {"token": "segredo-ficticio"}}))
    with pytest.raises(DriveIndisponivel) as erro:
        Drive("gdrive", "http://127.0.0.1:1").ver("x")
    assert "segredo" not in str(erro.value)
