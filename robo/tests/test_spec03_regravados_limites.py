"""Spec 03, B3-01: limites da rotina que atualiza no Drive o que o robô regravou, com os valores por extenso."""
import json
import os
import subprocess
import time

import pytest

import armazenamento
import drive_regravados
import suspensos
from armazenamento import PASTA_CONTEXTOS
from test_spec01_po_78_30 import (A, B, X, Y, _envelhecer, _nota, amb, certificado, pytestmark)  # noqa: F401
from test_spec03_regravados import N1, _codigos, _nfse, _pronto, _regravavel, _rotina


def _regravados(amb, quantos, org=B):
    """Todos no Drive com V1 e refeitos com V2 na VPS."""
    rels = [_regravavel(amb, org, "V1", f"n{i:03d}.xml") for i in range(quantos)]
    _codigos(amb)
    for i in range(quantos):
        _regravavel(amb, org, "V2", f"n{i:03d}.xml")
    return rels


def _so_registro(amb, orgs, quantos):
    """Regravados sem cópia para o Drive: para os testes em que a parte é simulada."""
    for org in orgs:
        for i in range(quantos):
            _regravavel(amb, org, "V1", f"n{i:03d}.xml")
            _regravavel(amb, org, "V2", f"n{i:03d}.xml")
    (amb.raiz / "_diagnostico" / suspensos.EXCLUSOES_COPIA).write_text("", encoding="utf-8")


def _partes(monkeypatch, falha):
    """Uma parte por arquivo. `falha(org, nº da parte)` diz quais falham; devolve a ordem das tentativas."""
    tentativas = []

    def parte(_raiz, _remoto, _lista, org, _versoes, atuais):
        tentativas.append(org)
        if falha(org, tentativas.count(org)):
            raise subprocess.TimeoutExpired("rclone", 1)
        return dict(atuais)
    monkeypatch.setattr(drive_regravados, "_atualizar_parte", parte)
    monkeypatch.setattr(drive_regravados, "POR_VEZ", 1)
    return tentativas


def test_mesmo_tamanho_e_mesma_hora_ainda_e_atualizado(amb, monkeypatch):
    _pronto(amb, B)
    [rel] = _regravados(amb, 1)
    no_drive = (amb.destino / rel).stat()
    os.utime(amb.raiz / rel, ns=(no_drive.st_atime_ns, no_drive.st_mtime_ns))
    assert _rotina(amb, monkeypatch) == 0
    assert (amb.destino / rel).read_text() == "V2"


def test_o_que_ja_foi_conferido_fica_registrado_a_cada_parte(amb, monkeypatch):
    _pronto(amb, B)
    rels = [r.as_posix() for r in _regravados(amb, 30)]
    real, consultados = drive_regravados._rclone, []

    def rclone(*args, **k):
        if args[0] == "lsjson":
            with open(args[args.index("--files-from-raw") + 1], encoding="utf-8") as lista:
                consultados.append(lista.read().splitlines())
            if parar and rels[25] in consultados[-1]:
                raise KeyboardInterrupt  # a máquina reinicia na segunda parte
        return real(*args, **k)
    monkeypatch.setattr(drive_regravados, "_rclone", rclone)
    parar = True
    with pytest.raises(KeyboardInterrupt):
        _rotina(amb, monkeypatch)
    registro = json.loads((amb.raiz / "_diagnostico" / drive_regravados.CONFIRMADOS).read_text(encoding="utf-8"))
    assert sorted(registro["arquivos"]) == rels[:25]
    parar = False
    consultados.clear()
    assert _rotina(amb, monkeypatch) == 0
    assert consultados[0] == rels[25:], "o que já estava conferido foi consultado de novo"


def test_desiste_do_escritorio_depois_de_tres_falhas_seguidas(amb, monkeypatch):
    _pronto(amb, B)
    _so_registro(amb, [B], 6)
    tentativas = _partes(monkeypatch, lambda org, n: True)
    assert _rotina(amb, monkeypatch) == 1 and len(tentativas) == 3


def test_uma_parte_que_da_certo_zera_a_contagem_de_falhas(amb, monkeypatch):
    _pronto(amb, B)
    _so_registro(amb, [B], 6)
    tentativas = _partes(monkeypatch, lambda org, n: n not in (3, 6))
    assert _rotina(amb, monkeypatch) == 1 and len(tentativas) == 6


@pytest.mark.parametrize("com_falha,tentados", [((A, B), (A, B)), ((A, X), (A, B, X, Y))], ids=["seguidos", "alternados"])
def test_dois_escritorios_seguidos_com_falha_param_a_rotina(amb, monkeypatch, com_falha, tentados):
    _pronto(amb, A, B, X, Y)
    _so_registro(amb, (A, B, X, Y), 3)
    tentativas = _partes(monkeypatch, lambda org, n: org in com_falha)
    assert _rotina(amb, monkeypatch) == 1
    assert tuple(dict.fromkeys(tentativas)) == tentados


def test_arquivo_fora_da_copia_periodica_nao_e_atualizado(amb, monkeypatch):
    _pronto(amb, B)
    fica, vai = _regravados(amb, 2)
    exclusoes = amb.raiz / "_diagnostico" / suspensos.EXCLUSOES_COPIA
    exclusoes.write_text(f"{exclusoes.read_text(encoding='utf-8')}\n/{fica.as_posix()}\n", encoding="utf-8")
    assert _rotina(amb, monkeypatch) == 0
    assert [(amb.destino / r).read_text() for r in (fica, vai)] == ["V1", "V2"]


@pytest.mark.parametrize("segundos,texto", [(100, "V1"), (140, "V2")])
def test_arquivo_gravado_ha_menos_de_dois_minutos_espera(amb, monkeypatch, segundos, texto):
    _pronto(amb, B)
    [rel] = _regravados(amb, 1)
    os.utime(amb.raiz / rel, (time.time() - segundos,) * 2)
    _envelhecer(amb.destino / rel, dias=1)
    assert _rotina(amb, monkeypatch) == 0
    assert (amb.destino / rel).read_text() == texto


def test_versao_gravada_enquanto_a_rotina_atende_outro_escritorio_e_reconhecida(amb, monkeypatch, caplog):
    """O Drive tem V2; V3 é gravada depois de a rotina ler os registros. V2 é do robô, não do escritório."""
    _pronto(amb, A, B)
    rels = {org: _regravados(amb, 1, org)[0] for org in (A, B)}
    assert _rotina(amb, monkeypatch) == 0
    _envelhecer(amb.destino / rels[B], dias=1)
    _regravavel(amb, A, "V3", "n000.xml")

    def banco(*_):
        if (amb.raiz / rels[B]).read_text() == "V2":
            _regravavel(amb, B, "V3", "n000.xml")
        return True
    assert _rotina(amb, monkeypatch, banco=banco) == 0
    assert "alterado pelo" not in caplog.text
    assert (amb.destino / rels[B]).read_text() == "V3"


def test_controle_do_robo_dentro_da_empresa_nao_entra_no_registro(amb):
    rel = _regravavel(amb, B, "V1")
    registros = amb.raiz / "_diagnostico" / armazenamento.PASTA_REGRAVADOS
    pasta = (amb.raiz / rel).parent / "_diagnostico"
    pasta.mkdir()
    for texto in ("V1", "V2"):
        armazenamento.publicar_arquivo(pasta / "controle.json", lambda t: t.write_text(texto, encoding="utf-8"))
    assert not list(registros.glob("*.json"))


def test_controle_interno_nao_vai_ao_drive_na_copia_do_escritorio_reativado(amb):
    amb.banco.org(B, False)
    amb.unidade()
    lote, _ = _nfse(amb, B, N1)
    mei = next((amb.raiz / PASTA_CONTEXTOS / "portal").glob("*/*/*")) / "Dossiê MEI"
    mei.mkdir()
    (mei / "Faturamento MEI 2026.json").write_bytes(b"{}")
    for arq in (amb.raiz / PASTA_CONTEXTOS).rglob("*"):
        if arq.is_file():
            _envelhecer(arq, dias=20)
    amb.banco.org(B, True)
    _codigos(amb)
    assert (amb.destino / lote).is_file(), "".join(amb.saidas)
    assert not list(amb.destino.rglob("*.json"))


def test_falha_da_rotina_nao_impede_o_envio_das_notas_novas(amb):
    _pronto(amb, B)
    _regravados(amb, 1)
    (amb.raiz / "_diagnostico" / drive_regravados.CONFIRMADOS).unlink(missing_ok=True)
    (amb.raiz / "_diagnostico" / drive_regravados.CONFIRMADOS).mkdir()
    nova = _nota(amb.raiz, B, "nova.xml")
    assert any(ignora for _, ignora in _codigos(amb)), "a rotina precisava falhar neste teste"
    assert (amb.destino / nova).is_file()
