"""Spec 03: o adaptador real do Drive contra uma API v3 mínima local. Nenhum serviço externo."""
from __future__ import annotations

import hashlib
import json
import os
import traceback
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
    servidor.esperas = []
    monkeypatch.setattr(drive_api.time, "sleep", servidor.esperas.append)
    servidor.robo = Drive("gdrive", servidor.url)
    yield servidor
    servidor.srv.shutdown()


def test_ciclo_de_um_arquivo_por_identificador(lab):
    robo, dados = lab.robo, os.urandom(300_000)
    pasta, id_ = robo.novos_ids(2)
    assert robo.ver(id_) is None and robo.baixar(id_) is None
    assert robo.criar_pasta(pasta, "Empresas", "root") and not robo.criar_pasta(pasta, "Empresas", "root")
    criado = robo.criar(id_, "a.zip", pasta, dados)
    assert criado == robo.ver(id_) == {"id": id_, "nome": "a.zip", "md5": hashlib.md5(dados).hexdigest(), "lixeira": False, "pais": [pasta]}
    assert not robo.criar(id_, "a.zip", pasta, b"outro"), "repetir com o mesmo identificador não cria nem altera"
    assert robo.baixar(id_) == dados
    assert robo.atualizar(id_, b"novo")["md5"] == hashlib.md5(b"novo").hexdigest()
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
    lab.validade = timedelta(seconds=5)
    assert lab.robo.ver("x") is None and lab.robo.ver("x") is None
    assert lab.comandos == ["config", "about", "config"]


def test_autorizacao_curta_nao_chama_o_rclone_a_cada_pedido(lab):
    lab.validade = timedelta(seconds=60)
    for _ in range(5):
        lab.robo.ver("x")
    assert lab.comandos == ["config"]


def test_autorizacao_recusada_e_lida_de_novo_uma_vez(lab):
    lab.robo.ver("x")
    lab.token = "renovado pelo timer"
    assert lab.robo.ver("x") is None and lab.comandos == ["config"] * 2
    lab.falhas = [401, 401]
    with pytest.raises(DriveIndisponivel, match="autorização"):
        lab.robo.ver("x")


def _acoes(robo):
    return (lambda: robo.ver("x"), lambda: robo.novos_ids(1), lambda: robo.criar("i", "n", "root", b"x"), lambda: robo.lixeira("x"))


@pytest.mark.parametrize("falha", [302, 400, 403, (403, "insufficientFilePermissions")])
def test_recusa_definitiva_nao_e_repetida_nem_vira_arquivo_ausente(lab, falha):
    for acao in _acoes(lab.robo):
        lab.falhas = [falha]
        with pytest.raises(DriveIndisponivel) as erro:
            acao()
        assert "ficticio" not in str(erro.value)
    lab.falhas = [0, falha]  # a segunda etapa do envio
    with pytest.raises(DriveIndisponivel):
        lab.robo.criar("i", "n", "root", b"x")
    assert lab.robo.ver("i") is None and lab.esperas == []


@pytest.mark.parametrize("falha", [429, 500, 503, (403, "userRateLimitExceeded")])
def test_drive_ocupado_espera_e_repete_ate_o_limite(lab, falha):
    lab.falhas = [falha] * 3 + [0, falha]
    assert lab.robo.criar("i", "n", "root", b"x")["id"] == "i"
    assert len(lab.esperas) == 4 and lab.esperas == sorted(lab.esperas)
    lab.falhas = [falha] * 50
    with pytest.raises(DriveIndisponivel):
        lab.robo.ver("i")
    assert len(lab.falhas) == 44


def test_erro_de_envio_nao_leva_o_endereco_que_autoriza_a_gravar(lab):
    sessao = os.urandom(8).hex()
    with pytest.raises(DriveIndisponivel) as erro:
        lab.robo._pedir("PUT", f"http://127.0.0.1:9/envio?upload_id={sessao}", data=b"x")
    assert sessao not in "".join(traceback.format_exception(erro.value))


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


def test_repeticoes_do_envio_cabem_no_prazo_dele(lab, monkeypatch):
    monkeypatch.setattr(drive_api, "LIMITE_DO_ENVIO", 3)
    lab.falhas = [503] * 50
    with pytest.raises(DriveIndisponivel):
        lab.robo.criar("i", "n", "root", b"x")
    assert sum(lab.esperas) <= 4.5 and len(lab.esperas) < len(drive_api.ESPERAS)
