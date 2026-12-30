"""Ativação da V1: a conferência antes de ligar a entrega nova. Unidade real do timer, PostgreSQL real e Drive numa pasta local. Dados fictícios."""
from __future__ import annotations

import hashlib
import io
import json
import os
import threading
import urllib.error
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import conferir_rota
import rotas_drive
import suspensos_banco
from armazenamento import PASTA_CONTEXTOS, registrar_versao_anterior
from conferir_rota import comando, conferir, texto
from entrega_drive import trava_publicacao
from test_spec01_s6_c import precisa
from test_spec02_entrega_e2e_pg import A, _agendar, _coleta, amb, pg  # noqa: F401
from test_spec02_entrega_e2e_pg import pytestmark as com_pg
from test_spec03_rota_drive import B, _arquivo, _envelhecer, lab  # noqa: F401

pytestmark = [com_pg, precisa]
MONITORES = ("nfe_recebidas", "nfe_emitidas", "nfce_monitor")


def _ler(lab):  # noqa: F811
    def ler(tabela, params):
        onde = []
        for campo, filtro in params.items():
            if campo in ("select", "order"):
                continue
            onde.append({"is.null": f"{campo} is null", "not.is.null": f"{campo} is not null"}.get(filtro) or f"{campo}::text = '{filtro.removeprefix('eq.')}'")
        return json.loads(lab.sql(f"select coalesce(json_agg(x), '[]')::text from (select {params['select']} from {tabela} where {' and '.join(onde)}) x"))
    return ler


def _conferir(lab, origem="sefaz_pb", org=A, **extra):  # noqa: F811
    return conferir(lab.raiz, "gdrive:pasta", org, origem, _ler(lab), **extra)


def _rotas(lab, **rotas):  # noqa: F811
    lab.sql(f"update organizacoes set drive_rotas='{json.dumps(rotas)}' where id='{A}'")


def _ligar_atf(lab):  # noqa: F811
    _rotas(lab, sefaz_pb="preparando")
    _rotas(lab, sefaz_pb="nova")


def test_percurso_do_atf_ate_poder_ligar(lab):  # noqa: F811
    _arquivo(lab.raiz, A, "sefaz_pb", "coleta-com-erro.xml")
    antes = _conferir(lab)
    assert not antes.pode and "15 minutos" in antes.faltas[0] and "coleta-com-erro.xml" in antes.faltas[0]
    assert "Ainda não comece" in texto(antes, A, "sefaz_pb") and "update" not in texto(antes, A, "sefaz_pb")
    lab.rodar()
    limpo = _conferir(lab)
    assert limpo.pode and limpo.avisos == []
    lab.sql(comando(A, "sefaz_pb", "", "preparando"))
    cedo = _conferir(lab)
    assert cedo.rota == "preparando" and len(cedo.faltas) == 1 and "ainda não deixou" in cedo.faltas[0]
    lab.rodar()
    pronto = _conferir(lab)
    assert pronto.pode and "PODE LIGAR" in texto(pronto, A, "sefaz_pb")
    lab.sql(comando(A, "sefaz_pb", "preparando", "nova"))
    ligada = _conferir(lab)
    assert ligada.rota == "nova" and ligada.pode and "já está ligada" in texto(ligada, A, "sefaz_pb")


def test_arquivo_que_chegou_depois_da_ultima_copia_segura_e_desistir_resolve(lab):  # noqa: F811
    lab.sql(comando(A, "sefaz_pb", "", "preparando"))
    lab.rodar()
    rel = _arquivo(lab.raiz, A, "sefaz_pb", "tarde.xml")
    r = _conferir(lab)
    assert not r.pode and rel in r.faltas[0] and "Desista" in r.faltas[0] and "AINDA NÃO LIGUE" in texto(r, A, "sefaz_pb")
    lab.sql(comando(A, "sefaz_pb", "preparando", ""))
    assert lab.sql(f"select drive_rotas is null from organizacoes where id='{A}'") == "t"
    lab.rodar()
    lab.sql(comando(A, "sefaz_pb", "", "preparando"))
    lab.rodar()
    assert _conferir(lab).pode


def test_pedido_em_coleta_segura_so_a_origem_dele(lab):  # noqa: F811
    _agendar(lab, 1)
    assert lab.sql("select count(*) from xml_atf_reservar_lote('r1','',15)") == "1"
    assert "1 pedido(s) em coleta" in _conferir(lab).faltas[0]
    _ligar_atf(lab)
    assert _conferir(lab, "nfse_nacional").pode
    lab.sql(f"insert into xml_nfse_empresas(org_id,cnpj,nome) values('{A}','11222333000181','x')")
    lab.sql("update xml_tarefas set nfse_empresa_id=(select id from xml_nfse_empresas)")
    assert "em coleta" in _conferir(lab, "nfse_nacional").faltas[0]


def test_pedido_do_vizinho_nao_segura(lab):  # noqa: F811
    _agendar(lab, 1)
    lab.sql("select count(*) from xml_atf_reservar_lote('r1','',15)")
    assert _conferir(lab, org=B).pode, "escritório novo, sem pasta no servidor, também precisa chegar à entrega nova"


def test_o_que_esta_registrado_nao_segura_mesmo_sem_ter_chegado(lab):  # noqa: F811
    lab.sql(comando(A, "sefaz_pb", "", "preparando"))
    lab.rodar()
    _coleta(lab)
    assert _conferir(lab).pode


def test_linha_de_uma_tentativa_anterior_nao_vale(lab):  # noqa: F811
    lab.sql(comando(A, "sefaz_pb", "", "preparando"))
    lab.rodar()
    rotas_drive.gravar(lab.raiz, (set(), {A, B}))  # desistiu, o ciclo leu o banco, e religou antes de a lista da cópia ser refeita
    assert "ainda não deixou" in _conferir(lab).faltas[0]


def test_lista_de_rotas_sem_a_linha_da_copia_nao_vale(lab):  # noqa: F811
    lab.sql(comando(A, "sefaz_pb", "", "preparando"))
    lab.rodar()
    exclusoes = lab.raiz / "_diagnostico" / "drive-exclusoes.txt"
    exclusoes.write_text(exclusoes.read_text().replace(A, B))
    assert "ainda não deixou" in _conferir(lab).faltas[0]
    exclusoes.unlink()
    assert "ainda não deixou" in _conferir(lab).faltas[0]


def test_copia_em_andamento_segura(lab, monkeypatch):  # noqa: F811
    lab.sql(comando(A, "sefaz_pb", "", "preparando"))
    lab.rodar()
    monkeypatch.setattr(conferir_rota, "trava_publicacao", lambda raiz, espera: trava_publicacao(raiz, espera=0))
    with trava_publicacao(lab.raiz, espera=0):
        assert "em andamento" in _conferir(lab).faltas[0]
    assert _conferir(lab).pode


@pytest.mark.parametrize("pasta", ["entregas-atf", "entregas-atf/suspensas"])
def test_pedido_na_fila_da_versao_anterior_segura(lab, pasta):  # noqa: F811
    fila = lab.raiz / "_diagnostico" / pasta
    fila.mkdir(parents=True, exist_ok=True)
    (fila / "velho.json").write_text(json.dumps({"arquivos": {f"x/portal/org_{A.upper()}--Contábil/nota.xml": {}}}))
    assert "velho.json" in _conferir(lab).faltas[0]
    (fila / "velho.json").write_text(json.dumps({"arquivos": {f"x/portal/org_{B}/nota.xml": {}}}))
    assert _conferir(lab).pode


def test_velho_e_alterado_pelo_escritorio_avisam_e_nao_seguram(lab):  # noqa: F811
    mudou = _arquivo(lab.raiz, A, "sefaz_pb", "mudou.xml")
    lab.rodar()
    (lab.drive / mudou).write_bytes(b"anotado pelo escritorio")
    velho = _arquivo(lab.raiz, A, "sefaz_pb", "velho.xml", dias=35.1)
    r = _conferir(lab)
    assert r.pode and len(r.avisos) == 2
    assert velho in r.avisos[0] and "35 dias" in r.avisos[0] and mudou in r.avisos[1] and "reconheça" in r.avisos[1]
    _envelhecer(lab.raiz / velho, 34.9)
    assert velho in _conferir(lab).faltas[0], "a cópia ainda leva"
    muitos = [_arquivo(lab.raiz, A, "sefaz_pb", f"antigo-{i:02}.xml", dias=40) for i in range(30)]
    aviso = _conferir(lab).avisos[0]
    assert all(m in aviso for m in muitos), "nenhum fica sem nome"


def test_versao_anterior_do_proprio_robo_no_drive_segura_ate_ser_atualizada(lab):  # noqa: F811
    _ligar_atf(lab)
    lote = _arquivo(lab.raiz, A, "nfse_nacional", "lote.xml")
    lab.rodar()
    registrar_versao_anterior(lab.raiz / lote)
    (lab.raiz / lote).write_bytes(b"com a nota nova")
    _envelhecer(lab.raiz / lote)
    assert lote in _conferir(lab, "nfse_nacional").faltas[0]
    lab.rodar()
    assert (lab.drive / lote).read_bytes() == b"com a nota nova" and _conferir(lab, "nfse_nacional").pode


def test_nfse_mes_ja_registrado_no_pedido_vai_inteiro(lab):  # noqa: F811
    _ligar_atf(lab)
    nota = _arquivo(lab.raiz, A, "nfse_nacional", "nota.xml")
    mes = nota.rsplit("/", 2)[0]
    assert nota in _conferir(lab, "nfse_nacional").faltas[0]
    registro = (f"insert into xml_entregas(org_id,ie,competencia,servico,caminho,md5,estado) values('{A}','11222333000181','2026-11-03','nfse',"
                f"'{mes}/_diagnostico/entrega.json','{'0' * 32}','%s')")
    lab.sql(registro % "cancelada")
    assert not _conferir(lab, "nfse_nacional").pode, "pedido cancelado não leva o mês"
    lab.sql("delete from xml_entregas")
    lab.sql(registro % "pendente")
    r = _conferir(lab, "nfse_nacional")
    assert r.pode and "Não o cancele" in r.avisos[0] and "/".join(mes.split("/")[4:6]) in r.avisos[0]


def test_arquivo_so_de_pedido_cancelado_avisa(lab):  # noqa: F811
    nota = _arquivo(lab.raiz, A, "sefaz_pb", "nota.xml")
    md5 = hashlib.md5((lab.raiz / nota).read_bytes()).hexdigest()
    registro = f"insert into xml_entregas(org_id,ie,competencia,servico,caminho,md5,estado) values('{A}','161234567','2026-11-03','nfe_dest','{nota}','{md5}','%s')"
    lab.sql(registro % "cancelada")
    r = _conferir(lab)
    assert r.pode and "cancelado" in r.avisos[0] and nota in r.avisos[0]
    lab.sql(f"update xml_entregas set estado='pendente' where caminho='{nota}'")
    assert _conferir(lab).avisos == []
    (lab.raiz / nota).write_bytes(b"mudou depois do registro")
    _envelhecer(lab.raiz / nota)
    assert nota in _conferir(lab).faltas[0], "o registro vale para aquele conteúdo"


def test_duas_pastas_do_mesmo_escritorio_nao_sao_conferidas(lab):  # noqa: F811
    _arquivo(lab.raiz, A, "sefaz_pb", "nota.xml")
    pasta = next((lab.raiz / PASTA_CONTEXTOS / "portal").glob(f"org_{A}*"))
    pasta.with_name(f"org_{A}--Outro Nome").mkdir()
    with pytest.raises(ValueError, match="mais de uma pasta"):
        _conferir(lab)


@pytest.mark.parametrize(("mes", "dias"), [("112026", 36), ("2026-11", 1)])
def test_monitor_nota_velha_ou_em_pasta_antiga_tambem_avisa(lab, mes, dias):  # noqa: F811
    _ligar_atf(lab)
    nota = lab.raiz / _arquivo(lab.raiz, A, "nfe_emitidas", "nota.xml")
    pasta = next(p for p in nota.parents if p.name == "112026")
    pasta.rename(pasta.with_name(mes))
    nota = next(pasta.with_name(mes).rglob("nota.xml"))
    _envelhecer(nota, dias)
    r = _conferir(lab, "nfe_emitidas", agora=datetime.now(timezone.utc) + timedelta(days=40))
    assert r.pode and "2026-11" in r.avisos[0]


@pytest.mark.parametrize("origem", MONITORES)
def test_monitor_mes_antigo_so_no_servidor_avisa_o_que_pedir_e_nao_segura(lab, origem):  # noqa: F811
    assert "sefaz_pb" in _conferir(lab, origem).faltas[0]
    _rotas(lab, sefaz_pb="preparando")
    assert "sefaz_pb" in _conferir(lab, origem).faltas[0], "em preparo ainda não basta"
    _rotas(lab, sefaz_pb="nova")
    _arquivo(lab.raiz, A, origem, "nota.xml")  # competência 11/2026
    dezembro, janeiro = (datetime(a, m, 15, tzinfo=timezone.utc) for a, m in ((2026, 12), (2027, 1)))
    assert _conferir(lab, origem, agora=dezembro).avisos == [], "o mês anterior a entrega nova leva sozinha"
    r = _conferir(lab, origem, agora=janeiro)
    assert r.pode and "Entregar este mês" in r.avisos[0] and "2026-11" in r.avisos[0] and "11222333000181" in r.avisos[0]


def test_suspenso_nao_liga(lab):  # noqa: F811
    lab.sql(f"update organizacoes set ativo=false where id='{A}'")
    assert "suspenso" in _conferir(lab).faltas[0]


def test_comando_so_muda_a_origem_pedida_e_so_no_estado_conferido(lab):  # noqa: F811
    rotas = lambda: json.loads(lab.sql(f"select drive_rotas::text from organizacoes where id='{A}'"))  # noqa: E731
    _ligar_atf(lab)
    lab.sql(comando(A, "nfse_nacional", "", "preparando"))
    lab.sql(comando(A, "nfce_monitor", "", "preparando"))
    lab.sql(comando(A, "nfce_monitor", "preparando", "nova"))
    assert rotas() == {"sefaz_pb": "nova", "nfse_nacional": "preparando", "nfce_monitor": "nova"}
    lab.sql(comando(A, "nfse_nacional", "preparando", ""))
    assert rotas() == {"sefaz_pb": "nova", "nfce_monitor": "nova"}
    assert lab.sql(comando(A, "nfse_nacional", "preparando", "nova")) == "", "desistiu no meio: o comando velho não liga"
    lab.sql(comando(A, "nfse_nacional", "", "preparando"))
    lab.sql(f"update organizacoes set ativo=false where id='{A}'")
    assert lab.sql(comando(A, "nfse_nacional", "preparando", "nova")) == "", "suspenso nesse meio tempo"
    assert lab.sql(f"select drive_rotas is null from organizacoes where id='{B}'") == "t"


def test_pausada_ensina_a_retomar(lab):  # noqa: F811
    _ligar_atf(lab)
    _rotas(lab, sefaz_pb="pausada")
    _arquivo(lab.raiz, A, "sefaz_pb", "nota.xml")
    r = _conferir(lab)
    assert r.pode and r.avisos == [], "já ligada: não há o que conferir"
    saida = texto(r, A, "sefaz_pb")
    assert "pausada" in saida and comando(A, "sefaz_pb", "pausada", "nova") in saida


def test_leitura_do_banco_completa_ou_erro(monkeypatch):
    linhas = [{"n": i} for i in range(2500)]
    def pedidor(url, chave, tabela):
        assert tabela == "xml_entregas"
        return lambda p: (linhas[int(p["offset"]):][:min(400, int(p["limit"]))], f"x/{total}")  # o banco pode cortar antes de 1.000
    monkeypatch.setattr(suspensos_banco, "_pedidor", pedidor)
    total = 2500
    assert conferir_rota.leitor("u", "c")("xml_entregas", {}) == linhas
    total = 2501
    with pytest.raises(ValueError, match="incompleta"):
        conferir_rota.leitor("u", "c")("xml_entregas", {})


def test_leitura_pede_a_tabela_certa_ao_banco():
    """O pedido HTTP de verdade, contra um servidor local."""
    pedidos, faixa = [], ["0-0/1"]

    class Banco(BaseHTTPRequestHandler):
        def do_GET(self):
            pedidos.append((self.path, self.headers["apikey"]))
            self.send_response(200)
            if faixa[0]:
                self.send_header("Content-Range", faixa[0])
            self.end_headers()
            self.wfile.write(b'[{"caminho": "x"}]')

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Banco) as servidor:
        threading.Thread(target=servidor.serve_forever, daemon=True).start()
        try:
            ler = conferir_rota.leitor(f"http://127.0.0.1:{servidor.server_port}", "chave")
            assert ler("xml_entregas", {"org_id": f"eq.{A}"}) == [{"caminho": "x"}]
            assert pedidos[0][0].startswith("/rest/v1/xml_entregas?") and f"org_id=eq.{A}" in pedidos[0][0] and pedidos[0][1] == "chave"
            faixa[0] = ""  # sem o total, não dá para saber se veio tudo
            with pytest.raises(ValueError, match="inesperada"):
                ler("xml_entregas", {})
        finally:
            servidor.shutdown()


def test_linha_de_comando(lab, tmp_path, monkeypatch, capsys):  # noqa: F811
    config, ambiente = tmp_path / "config.json", tmp_path / "xml-drive.env"
    config.write_text(json.dumps({"portal": {"supabase_url": "https://banco.exemplo", "chave_service_role": "segredo"}, "pastas": {"destino": str(lab.raiz)}}))
    ambiente.write_text("PASTA_DRIVE=pasta\nDRIVE_RESERVA_PRIVADA=n\n")
    monkeypatch.setattr(conferir_rota, "AMBIENTE_DRIVE", ambiente)
    monkeypatch.setattr(conferir_rota, "leitor", lambda *a: _ler(lab))
    rodar = lambda *a: (conferir_rota.main([*a, "--config", str(config)]), "".join(capsys.readouterr()))  # noqa: E731
    codigo, saida = rodar(A, "sefaz_pb")
    assert codigo == 0 and comando(A, "sefaz_pb", "", "preparando") in saida
    _arquivo(lab.raiz, A, "sefaz_pb", "falta.xml")
    assert rodar(A, "sefaz_pb")[0] == 1
    assert rodar("esc-1", "sefaz_pb")[0] == 2
    codigo, saida = rodar("00000000-0000-4000-8000-0000000000ff", "sefaz_pb")
    assert codigo == 2 and "não encontrado" in saida and "NÃO LIGUE" in saida

    def recusa(*_):
        raise urllib.error.HTTPError("https://banco.exemplo?apikey=segredo", 401, "segredo", {}, io.BytesIO())
    monkeypatch.setattr(conferir_rota, "leitor", lambda *a: recusa)
    codigo, saida = rodar(A, "sefaz_pb")
    assert codigo == 2 and "HTTP 401" in saida and "segredo" not in saida

    def cai(*_):
        raise urllib.error.URLError("https://banco.exemplo segredo")
    monkeypatch.setattr(conferir_rota, "leitor", lambda *a: cai)
    codigo, saida = rodar(A, "sefaz_pb")
    assert codigo == 2 and "URLError" in saida and "segredo" not in saida and "banco.exemplo" not in saida
    dono = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: dono + 1)
    codigo, saida = rodar(A, "sefaz_pb")
    assert codigo == 2 and "sudo -u lotivisse" in saida
