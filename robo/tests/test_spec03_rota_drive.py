"""Spec 03, 02-F: rota de entrega por escritório e origem. A unidade real do timer (linhas de servidor/drive.sh), o
schema em PostgreSQL real e o Drive numa pasta local (rclone). Dados fictícios; nenhum serviço externo."""
from __future__ import annotations

import json
import os
import shutil
import time
import urllib.error
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

import drive_pdfs
import drive_regravados
import mover_zips_antigos
import rotas_drive
import suspensos
import suspensos_banco
from armazenamento import (ContextoArmazenamento, abrir_empresa, criar_subpasta_validada, pasta_da_competencia,
                           registrar_versao_anterior)
from drive_de_mentira import DriveDeMentira
from observar_entregas import observar
from publicador_pasta import PublicadorPasta
from test_spec01_s6_c import _Banco, _casa, _rodar, precisa
from test_spec02_entrega_e2e_pg import A, _coleta, _estados, _passada, _status, amb, pg  # noqa: F401
from test_spec02_entrega_e2e_pg import pytestmark as com_pg
from test_spec03_publicador_pg import CNPJ, OUTRO
from util import nfe

B = "00000000-0000-4000-8000-0000000000b2"


def _arquivo(raiz: Path, org: str, origem: str, nome: str, dias: float = 0.01, conteudo: bytes | None = None) -> str:
    chave = ("ie", "160100003") if origem == "sefaz_pb" else ("cnpj", "11222333000181")
    with abrir_empresa(raiz, ContextoArmazenamento("portal", org, origem, *chave, "Padaria", "15", "Contábil")) as empresa:
        arquivo = criar_subpasta_validada(pasta_da_competencia(empresa, "2026-11"), "NF-e") / nome
    arquivo.write_bytes(conteudo or f"{org} {origem} {nome}".encode())
    _envelhecer(arquivo, dias)
    return arquivo.relative_to(raiz).as_posix()


def _envelhecer(arquivo: Path, dias: float = 0.01) -> None:
    antes = time.time() - dias * 86400
    os.utime(arquivo, (antes, antes))


@pytest.fixture
def lab(amb, tmp_path):  # noqa: F811
    """O ambiente da entrega por tarefa mais a unidade do timer, que lê os escritórios do mesmo banco."""
    amb.sql(f"insert into organizacoes(id,nome) values('{B}','Esc 2')")
    banco = _Banco(tmp_path, [])
    casa = _casa(tmp_path, banco.porta)

    def rodar(ok=True):
        banco.linhas[:] = json.loads(amb.sql("select json_agg(json_build_object('id',id,'ativo',ativo,'drive_rotas',drive_rotas)) from organizacoes"))
        passos = _rodar(amb.raiz, amb.drive, casa, banco.cert)
        assert ok is None or all(c == 0 for _, c, _ in passos) is ok, passos
        return passos
    amb.rodar, amb.banco = rodar, banco
    amb.rota = lambda valor: amb.sql(f"update organizacoes set drive_rotas="
                                     f"{'null' if valor is None else repr(json.dumps({'sefaz_pb': valor}))} where id='{A}'")
    amb.no_drive = lambda rel: (amb.drive / rel).is_file()
    yield amb
    banco.parar()


def _cancelar(amb, t):  # noqa: F811
    ag = amb.sql(f"select agendamento_id from xml_tarefas where id='{t['id']}'")
    assert amb.sql(f"select xml_cancelar_agendamento('{ag}')") == "1"


@com_pg
@precisa
def test_corte_de_um_escritorio_cancelado_fica_fora_autorizado_chega_uma_vez_e_o_resto_continua(lab):
    nova = DriveDeMentira()  # a pasta do escritório, só da entrega nova
    nova.pastas(f"pasta/Arquivos por empresa v2/portal/org_{A}--Contábil")
    lab.publicador.pasta = PublicadorPasta(lab.raiz, "gdrive:pasta", nova, lab.portal)
    lab.sql(f"insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('{A}','160100003','7','Padaria')")
    hoje = date.today()
    nota = lambda n, atras=0: nfe(CNPJ, OUTRO, n, data=f"{(hoje.replace(day=1) - timedelta(days=28 * atras)):%Y-%m}-01")  # noqa: E731
    na_nova = lambda: [d for _, copias in sorted(nova.arvore().items()) for d in copias]  # noqa: E731
    outras = [_arquivo(lab.raiz, A, o, f"{o}.xml") for o in ("nfse_nacional", "nfe_emitidas")]
    vizinho = _arquivo(lab.raiz, B, "sefaz_pb", "vizinho.xml")

    # 1. preparando: ninguém escreve na pasta do ATF; o resto continua
    lab.rota("preparando")
    cancelada, [rel_c] = _coleta(lab, meses_atras=1, conteudo=nota(1, 1))
    _cancelar(lab, cancelada)
    valida, [rel_v] = _coleta(lab, conteudo=nota(2))
    for rel in (rel_c, rel_v):
        _envelhecer(lab.raiz / rel)
    _passada(lab)
    lab.rodar()
    assert not lab.no_drive(rel_c) and not lab.no_drive(rel_v) and na_nova() == []
    assert all(map(lab.no_drive, [*outras, vizinho]))
    assert _status(lab, valida) == "entregando"
    registros = json.loads(lab.sql("select json_agg(e)::text from xml_entregas e"))
    assert observar(lab.raiz, A, registros) == {"total": 2, "sem_registro": [], "cancelados_em_disco": [rel_c]}

    # 2. nova: só a entrega nova escreve, na pasta do escritório, e uma vez
    lab.rota("nova")
    lab.rodar()
    assert not lab.no_drive(rel_v) and na_nova() == [], "a cópia periódica não escreve mais na pasta"
    _passada(lab)
    assert na_nova() == [nota(2)] and not lab.no_drive(rel_v) and not lab.no_drive(rel_c)
    assert (_status(lab, valida), _estados(lab)) in {("concluido", "cancelada,confirmada"), ("concluido", "confirmada,cancelada")}
    _passada(lab)
    lab.rodar()
    assert na_nova() == [nota(2)] and not lab.no_drive(rel_v) and not lab.no_drive(rel_c)

    # 3. pausada: o pedido espera; reaberta, segue
    lab.rota("pausada")
    t2, [rel2] = _coleta(lab, meses_atras=2, conteudo=nota(3, 2))
    _envelhecer(lab.raiz / rel2)
    _passada(lab)
    lab.rodar()
    assert not lab.no_drive(rel2) and na_nova() == [nota(2)] and _status(lab, t2) == "entregando"
    for _ in range(4):  # pausa longa: a espera entre as tentativas não cresce como na falha do Drive
        lab.publicador._espera = {nome: (falhas, 0.0) for nome, (falhas, _) in lab.publicador._espera.items()}
        lab.publicador.processar(lab.portal.atualizar_tarefa_reservada, motivo=lab.portal.motivo_recusa, banco=lab.portal)
    [(_, volta)] = lab.publicador._espera.values()
    assert volta - time.monotonic() <= 60, "a retomada demoraria a aparecer na tela"
    assert "em pausa" in lab.sql(f"select mensagem from xml_tarefas where id='{t2['id']}'")
    lab.rota("nova")
    _passada(lab)
    assert sorted(na_nova()) == sorted([nota(2), nota(3, 2)]) and not lab.no_drive(rel2) and _status(lab, t2) == "concluido"


@com_pg
@precisa
def test_escritorio_sem_rota_continua_como_antes(lab):
    t, [rel] = _coleta(lab)
    _envelhecer(lab.raiz / rel)
    _passada(lab)
    assert lab.no_drive(rel) and _status(lab, t) == "concluido"
    avulso = _arquivo(lab.raiz, A, "sefaz_pb", "avulso.xml")
    lab.rodar()
    assert lab.no_drive(avulso)
    lab.rota("preparando")
    lab.rota(None)  # desistir antes da primeira entrega nova é permitido
    outro = _arquivo(lab.raiz, A, "sefaz_pb", "outro.xml")
    lab.rodar()
    assert lab.no_drive(outro)


@com_pg
@precisa
def test_reativado_com_rota_recebe_as_outras_origens_e_nao_o_atf(lab):
    lab.rota("preparando")
    lab.rota("nova")
    lab.sql(f"update organizacoes set ativo=false where id='{A}'")
    lab.rodar()
    atf, nfse = _arquivo(lab.raiz, A, "sefaz_pb", "retido.xml", 40), _arquivo(lab.raiz, A, "nfse_nacional", "retido.xml", 40)
    # suspenso há 60 dias: os dois estão na janela do reativado e fora da janela da cópia periódica
    desde = (datetime.now(timezone.utc) - timedelta(days=60)).isoformat()
    (lab.raiz / "_diagnostico" / suspensos.DESDE).write_text(json.dumps({"desde": {A: desde}}), encoding="utf-8")
    lab.rodar()
    assert not lab.no_drive(atf) and not lab.no_drive(nfse)
    lab.sql(f"update organizacoes set ativo=true where id='{A}'")
    lab.rodar()
    assert lab.no_drive(nfse) and not lab.no_drive(atf)
    assert suspensos.reativados_pendentes(lab.raiz) == []


@com_pg
@precisa
def test_regravado_da_pasta_com_rota_nao_e_atualizado_pela_rotina(lab):
    rels = [_arquivo(lab.raiz, A, o, "lote.xml", conteudo=b"versao 1") for o in ("sefaz_pb", "nfse_nacional")]
    lab.rodar()
    lab.rota("preparando")
    for rel in rels:
        registrar_versao_anterior(lab.raiz / rel)
        (lab.raiz / rel).write_bytes(b"versao 2")
        _envelhecer(lab.raiz / rel)
    lab.rodar()
    assert [(lab.drive / rel).read_bytes() for rel in rels] == [b"versao 1", b"versao 2"]


@com_pg
@precisa
def test_recusado_do_drive_deixa_de_ser_avisado_quando_a_pasta_passa_a_entrega_nova(lab):
    """O arquivo que alguém alterou no Drive: na pasta nova esta rotina não o confere mais, e o aviso ficaria preso no sino."""
    rels = [_arquivo(lab.raiz, A, o, "lote.xml", conteudo=b"versao 1") for o in ("sefaz_pb", "nfse_nacional")]
    lab.rodar()
    for rel in rels:
        (lab.drive / rel).write_bytes(b"anotado pelo escritorio")
        registrar_versao_anterior(lab.raiz / rel)
        (lab.raiz / rel).write_bytes(b"versao 2")
        _envelhecer(lab.raiz / rel)
    lab.rodar(ok=False)  # a cópia periódica acusa o conflito
    assert drive_regravados.recusados_no_drive(lab.raiz)["quantidade"] == 2
    lab.rota("preparando")
    lab.rodar(ok=False)
    visto = drive_regravados.recusados_no_drive(lab.raiz)
    assert visto["quantidade"] == 1 and "nfse_nacional" in visto["exemplos"][0]


@precisa
@pytest.mark.parametrize("com_rota", ["sefaz_pb", "nfse_nacional"])
@pytest.mark.parametrize("rotina", ["reativado", "regravado"])
def test_rota_que_muda_depois_das_exclusoes_ja_vale_para_a_copia_seguinte(tmp_path, monkeypatch, rotina, com_rota):
    """A cópia de um escritório pode levar horas: as exclusões do começo da unidade ainda não têm a rota."""
    raiz, drive, exclusoes = tmp_path / "raiz", tmp_path / "drive", tmp_path / "raiz" / "_diagnostico" / "drive-exclusoes.txt"
    drive.mkdir()
    raiz.mkdir()
    (tmp_path / "rclone.conf").touch()
    monkeypatch.setenv("RCLONE_CONFIG", str(tmp_path / "rclone.conf"))
    rels = [_arquivo(raiz, A, o, "lote.xml", conteudo=b"versao 1") for o in ("sefaz_pb", "nfse_nacional")]
    if rotina == "regravado":
        for rel in rels:
            (drive / rel).parent.mkdir(parents=True)
            (drive / rel).write_bytes(b"versao 1")
            _envelhecer(drive / rel, 1)
            registrar_versao_anterior(raiz / rel)
            (raiz / rel).write_bytes(b"versao 2")
            _envelhecer(raiz / rel)
    else:
        suspensos.gravar(raiz, [A])
    suspensos.gravar(raiz, [], ativos=[A])
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    monkeypatch.setattr(suspensos_banco, "atualizar", lambda r, c: rotas_drive.gravar(
        r, ({A if com_rota == "sefaz_pb" else f"{A}/{com_rota}"}, {A})) or True)
    if rotina == "regravado":
        assert drive_regravados.atualizar(raiz, str(drive), exclusoes, tmp_path) == 0
        assert [(drive / rel).read_bytes() for rel in rels] == [
            b"versao 1" if f"/{com_rota}/" in rel else b"versao 2" for rel in rels]
    else:
        assert drive_pdfs.copiar_reativados(raiz, str(drive), exclusoes, tmp_path) == 0
        assert [(drive / rel).is_file() for rel in rels] == [f"/{com_rota}/" not in rel for rel in rels]


@com_pg
@precisa
def test_banco_fora_do_ar_nada_sai_e_a_rota_conhecida_continua(lab):
    lab.rota("preparando")
    lab.rodar()
    rel = _arquivo(lab.raiz, A, "sefaz_pb", "novo.xml")
    lab.banco.modo = "erro"
    lab.rodar(ok=False)
    assert not lab.no_drive(rel) and rotas_drive.ler(lab.raiz) == {A}


@com_pg
def test_banco_so_aceita_as_mudancas_de_rota_previstas(lab):
    for proibida in ("nova", "pausada", "legado"):
        with pytest.raises(RuntimeError):
            lab.rota(proibida)
    lab.rota("preparando")
    with pytest.raises(RuntimeError):
        lab.rota("pausada")
    for ligada in ("nova", "pausada"):
        lab.rota(ligada)
        for volta in (None, "preparando"):
            with pytest.raises(RuntimeError, match="permitido"):
                lab.rota(volta)
    for invalida in ('{}', '[]', 'null', '{"nfse":"preparando"}', '{"sefaz_pb":"nova","nfse":"nova"}'):
        with pytest.raises(RuntimeError):
            lab.sql(f"update organizacoes set drive_rotas='{invalida}' where id='{B}'")
    with pytest.raises(RuntimeError):
        lab.sql("""insert into organizacoes(nome,drive_rotas) values('C','{"sefaz_pb":"nova"}')""")
    lab.sql(f"update organizacoes set nome='Esc 1 novo' where id='{A}'")  # as outras mudanças do escritório seguem livres


# ---------------------------------------------------------------------------------- lista de rotas, sem serviços
def _pedir(linhas, total=None):
    return lambda p: (linhas[int(p["offset"]):][:1000], f"x/{len(linhas) if total is None else total}")


def test_lista_do_banco_incompleta_ou_estranha_nao_vale():
    nova = {"sefaz_pb": "nova"}
    assert rotas_drive.ler_banco(_pedir([{"id": A, "drive_rotas": nova}, {"id": B, "drive_rotas": None}])) == ({A}, {A, B})
    muitos = [{"id": f"10000000-0000-4000-8000-{n:012x}", "drive_rotas": None} for n in range(1500)] + [{"id": A, "drive_rotas": nova}]
    assert rotas_drive.ler_banco(_pedir(muitos))[0] == {A}
    for linhas, total in [([{"id": A, "drive_rotas": nova}], 2), ([{"id": A, "drive_rotas": nova}] * 2, 2),
                          ([{"id": A, "drive_rotas": {"sefaz_pb": "legado"}}], 1), ([{"id": A, "drive_rotas": {"nfse": "nova"}}], 1),
                          ({"message": "erro"}, 1)]:
        with pytest.raises(ValueError):
            rotas_drive.ler_banco(lambda p, li=linhas, t=total: (li if isinstance(li, dict) else li[int(p["offset"]):], f"x/{t}"))


def test_rota_da_nfse_vale_so_para_a_pasta_dela_e_nao_para_o_envio_dos_outros(tmp_path):
    """Implantado antes da migração que permite gravá-la: chave desconhecida para a cópia de todos os escritórios."""
    nfse = f"{A}/nfse_nacional"
    rotas = rotas_drive.ler_banco(_pedir([{"id": A, "drive_rotas": {"nfse_nacional": "nova"}}, {"id": B, "drive_rotas": {"sefaz_pb": "nova", "nfse_nacional": "preparando"}}]))
    assert rotas == ({nfse, B, f"{B}/nfse_nacional"}, {A, B})
    for invalida in ({}, {"nfse_nacional": "legado"}, {"nfse_nacional": ["nova"]}, {"sefaz_pb": "nova", "nfe": "nova"}):
        with pytest.raises(rotas_drive.RotasInvalidas):
            rotas_drive.ler_banco(_pedir([{"id": A, "drive_rotas": invalida}]))
    rotas_drive.gravar(tmp_path, rotas)
    assert rotas_drive.ler(tmp_path) == rotas[0]
    pasta = lambda org, origem: f"Arquivos por empresa v2/portal/org_{org}--Esc/{origem}/x/092026/lote.xml"  # noqa: E731
    assert [rotas_drive.contem(rotas[0], pasta(org, o)) for org in (A, B) for o in ("sefaz_pb", "nfse_nacional", "nfe_emitidas")] == [
        False, True, False, True, True, False]
    assert len(rotas_drive.exclusoes(tmp_path)) == 3 and f"/Arquivos por empresa v2/portal/org_{A}*/nfse_nacional/**\n" in rotas_drive.exclusoes(tmp_path)
    rotas_drive.gravar(tmp_path, ({B}, {B}))  # A foi excluído do banco: a pasta dele não volta para a cópia periódica
    assert rotas_drive.ler(tmp_path) == {nfse, B}
    lista = tmp_path / "_diagnostico" / rotas_drive.LISTA
    lista.write_text(json.dumps({"escritorios": [A]}), encoding="utf-8")  # gravada pela versão anterior
    assert rotas_drive.ler(tmp_path) == {A}


def test_banco_sem_a_coluna_so_vale_se_nenhum_escritorio_tem_rota(tmp_path, monkeypatch):
    def pedidor(*_):
        def pedir(params):
            if "drive_rotas" in params["select"]:
                raise urllib.error.HTTPError("u", 400, "x", {}, __import__("io").BytesIO(b'{"code":"42703"}'))
            return [{"id": A, "ativo": True}], "0-0/1"
        return pedir
    monkeypatch.setattr(suspensos_banco, "_pedidor", pedidor)
    monkeypatch.setattr(suspensos_banco, "_configuracao", lambda c: ("https://x", "y"))
    assert suspensos_banco.atualizar(tmp_path, tmp_path) and rotas_drive.ler(tmp_path) == set()
    rotas_drive.gravar(tmp_path, ({A}, {A}))
    assert not suspensos_banco.atualizar(tmp_path, tmp_path)
    assert rotas_drive.ler(tmp_path) == {A}


def test_escritorio_excluido_do_banco_nao_volta_para_a_copia_periodica(tmp_path):
    rotas_drive.gravar(tmp_path, ({A, B}, {A, B}))
    rotas_drive.gravar(tmp_path, (set(), {B}))
    assert rotas_drive.ler(tmp_path) == {A}


def test_lista_em_disco_ilegivel_para_a_copia_e_e_refeita_pelo_banco(tmp_path):
    suspensos.gravar(tmp_path, [])
    lista = tmp_path / "_diagnostico" / rotas_drive.LISTA
    lista.write_text("{corrompido", encoding="utf-8")
    with pytest.raises(rotas_drive.RotasInvalidas):
        drive_pdfs.escrever_exclusoes_copia(tmp_path, tmp_path / "_diagnostico" / "drive-exclusoes.txt")
    rotas_drive.gravar(tmp_path, ({A}, {A}))
    assert rotas_drive.ler(tmp_path) == {A}


def test_rota_nao_conta_como_suspensao_nem_reativacao(tmp_path):
    suspensos.gravar(tmp_path, [], ativos=[A])
    rotas_drive.gravar(tmp_path, ({A}, {A}))
    rotas_drive.gravar(tmp_path, (set(), {A}))
    suspensos.gravar(tmp_path, [], ativos=[A])
    assert suspensos.reativados_pendentes(tmp_path) == [] and suspensos.suspensos_para_copia(tmp_path) == []
    assert not any(suspensos.e_exclusao_de_suspensao(x.strip()) for x in rotas_drive.exclusoes(tmp_path))


@precisa
@pytest.mark.parametrize("com_rota", [False, True])
def test_ferramenta_de_zips_antigos_nao_mexe_na_pasta_com_rota(tmp_path, monkeypatch, com_rota):
    """A rota é perguntada ao banco: a lista em disco, sem o escritório, pode ser de um ciclo antigo. Nada muda na VPS."""
    raiz, drive = tmp_path / "raiz", tmp_path / "drive"
    drive.mkdir()
    raiz.mkdir()
    (tmp_path / "rclone.conf").touch()
    monkeypatch.setenv("RCLONE_CONFIG", str(tmp_path / "rclone.conf"))
    with abrir_empresa(raiz, ContextoArmazenamento("portal", A, "sefaz_pb", "ie", "160100003", "Padaria", "15", "Esc")) as empresa:
        antigo = empresa / "112026" / "NF-e Saida - R$ 10,00" / "NF-e Saida 2026-11.zip"
    antigo.parent.mkdir(parents=True)
    antigo.write_bytes(b"PK")
    (drive / antigo.relative_to(raiz)).parent.mkdir(parents=True)
    (drive / antigo.relative_to(raiz)).write_bytes(b"PK")
    monkeypatch.setattr(suspensos_banco, "_configuracao", lambda c: ("https://x", "y"))
    monkeypatch.setattr(suspensos_banco, "consultar", lambda *a: ([], [A]))
    monkeypatch.setattr(suspensos_banco, "consultar_rotas", lambda *a: ({A} if com_rota else set(), {A}))
    novo = antigo.parent.parent / antigo.name
    assert mover_zips_antigos.main([str(raiz), "--mover", "--drive", str(drive)]) == int(com_rota)
    assert (antigo.is_file(), novo.is_file()) == (com_rota, not com_rota)
    assert (drive / novo.relative_to(raiz)).is_file() is not com_rota
    assert not mover_zips_antigos.Pendencias(raiz).itens


@precisa
def test_diagnostico_do_corte_mostra_so_o_que_falta_no_drive(tmp_path, monkeypatch):
    raiz, drive = tmp_path / "raiz", tmp_path / "drive"
    raiz.mkdir()
    (tmp_path / "rclone.conf").touch()
    monkeypatch.setenv("RCLONE_CONFIG", str(tmp_path / "rclone.conf"))
    entregue, falta, outro = (_arquivo(raiz, A, "sefaz_pb", n) for n in ("entregue.xml", "falta.xml", "outro.xml"))
    mei = (raiz / entregue).parents[2] / "Dossiê MEI"
    mei.mkdir()
    (mei / "Faturamento MEI 2026.json").write_text("{}")
    assert observar(raiz, A, [], str(drive))["sem_registro"] == sorted((entregue, falta, outro)), "pasta ainda não existe no Drive"
    (drive / entregue).parent.mkdir(parents=True)
    (drive / entregue).write_bytes((raiz / entregue).read_bytes())
    (drive / outro).write_bytes(b"outro conteudo")
    assert observar(raiz, A, [], str(drive)) == {"total": 3, "sem_registro": sorted((falta, outro)), "cancelados_em_disco": []}
    # a NFS-e não tem registro no banco: vale o que o Drive mostra
    la, fora, mudou = (_arquivo(raiz, A, "nfse_nacional", n) for n in ("la.xml", "fora.xml", "mudou.xml"))
    (drive / la).parent.mkdir(parents=True)
    (drive / la).write_bytes((raiz / la).read_bytes())
    (drive / mudou).write_bytes(b"outro conteudo")
    (raiz / la).parent.joinpath("_diagnostico").mkdir()
    (raiz / la).parent.joinpath("_diagnostico", "entrega.json").write_text("{}")
    visto = observar(raiz, A, [], str(drive))
    assert (visto["total_nfse"], visto["nfse_fora_do_drive"]) == (3, sorted((fora, mudou)))
    shutil.rmtree((raiz / entregue).parents[2])  # N3 do C: escritório que só tem NFS-e
    assert observar(raiz, A, [], str(drive)) == {"total": 0, "sem_registro": [], "cancelados_em_disco": [], "total_nfse": 3,
                                                 "nfse_fora_do_drive": sorted((fora, mudou))}
