"""Spec 02 / D2 no robô, oráculos do revisor B escritos antes da implementação (E5, E15, E16, E18).
Caixa-preta: o robô roda em processo próprio (Robo._enviar_drive, uma passada) contra um portal fictício em HTTP
local e um Drive que é uma pasta local (rclone, remoto `alias`). O que se observa: as chamadas que chegam ao portal,
os bytes no destino e a fila local. O pedido de entrega nasce pela API atual (EntregaDrive.registrar), que é o
formato do robô antigo: o robô novo precisa migrá-lo (P2-3).
Lacunas de contrato: (1) o ponto de entrada do robô que esvazia a fila de saída não está no desenho; uso o
trabalhador de entrega atual; (2) a resposta de xml_entrega_registrar/confirmar não está definida: o portal
fictício responde `true`; (3) como o robô informa "arquivo local ausente ou alterado" não está definido."""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from armazenamento import ContextoArmazenamento, abrir_empresa, criar_subpasta_validada, pasta_da_competencia
from entrega_drive import EntregaDrive, assinatura

ROBO = Path(__file__).resolve().parent.parent
RCLONE = Path("/usr/bin/rclone")
D2 = "D2 ainda não implementado no robô (xml_entrega_registrar/autorizar/confirmar)"
pytestmark = [pytest.mark.skipif(not RCLONE.is_file(), reason="rclone indisponível"),
              pytest.mark.xfail(strict=True, reason=D2)]
A = "00000000-0000-4000-8000-0000000000a1"
TAREFA = {"id": "00000000-0000-4000-8000-0000000000f1", "tentativa_id": "00000000-0000-4000-8000-0000000000e1",
          "org_id": A, "ie": "160123451", "cnpj": "11222333000181", "data_inicio": "2026-11-01",
          "data_fim": "2026-11-30", "tipos": ["nfe_saida"]}
NOVAS = ("xml_entrega_registrar", "xml_entrega_autorizar", "xml_entrega_confirmar")
_TRABALHADOR = """
import sys
sys.path.insert(0, sys.argv[1])
import robo_xml, entrega_drive
r = object.__new__(robo_xml.Robo)
r.cfg = {"pastas": {"destino": sys.argv[2]}}
r.portal = robo_xml.Portal(sys.argv[3], "sb_ficticia", timeout=30)
r.entrega_drive = entrega_drive.EntregaDrive(sys.argv[2], "gdrive:pasta")
r.parar = False
robo_xml.time.sleep = lambda s: setattr(r, "parar", True)  # uma passada
r._enviar_drive()
"""


class Portal:
    """PostgREST fictício. `segurar` = nome da função cuja próxima chamada fica presa (para matar o robô nela);
    `suspenso` = resposta de autorizar; `sem_funcoes_novas` = banco antigo (404)."""

    def __init__(self):
        self.chamadas: list[tuple[str, dict, int]] = []
        self.segurar, self.segurando, self.suspenso, self.sem_funcoes_novas = None, threading.Event(), False, False
        self.apos_confirmar = None
        portal = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _responder(self, codigo, corpo):
                dados = json.dumps(corpo).encode()
                try:
                    self.send_response(codigo)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(dados)))
                    self.end_headers()
                    self.wfile.write(dados)
                except OSError:
                    pass

            def do_GET(self):
                self._responder(200, [])

            def do_POST(self):
                corpo = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                nome = self.path.rsplit("/", 1)[-1]
                if nome in NOVAS and portal.sem_funcoes_novas:
                    portal.chamadas.append((nome, corpo, 404))
                    return self._responder(404, {"message": "função inexistente"})
                portal.chamadas.append((nome, corpo, 200))
                if portal.segurar == nome:
                    portal.segurar = None
                    portal.segurando.set()
                    time.sleep(30)  # o robô morre esperando
                    return
                if nome == "xml_entrega_autorizar":
                    return self._responder(200, not portal.suspenso)
                if nome == "xml_entrega_confirmar" and portal.apos_confirmar:
                    portal.apos_confirmar()
                self._responder(200, True if nome != "xml_motivo_recusa" else None)

        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}"

    def de(self, nome):
        return [c for n, c, codigo in self.chamadas if n == nome and codigo == 200]


@pytest.fixture
def amb(tmp_path_factory):
    base = tmp_path_factory.mktemp("e")
    raiz, drive = base / "arquivos", base / "drive"
    raiz.mkdir()
    drive.mkdir()
    conf = base / "rclone.conf"
    conf.write_text(f"[gdrive]\ntype = alias\nremote = {drive}\n", encoding="utf-8")
    portal = Portal()
    env = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
    env.update(RCLONE_CONFIG=str(conf), NO_PROXY="127.0.0.1")
    script = base / "trabalhador.py"
    script.write_text(_TRABALHADOR, encoding="utf-8")

    class Amb:
        pass

    a = Amb()
    a.raiz, a.drive, a.portal = raiz, drive / "pasta", portal

    def iniciar():
        return subprocess.Popen([sys.executable, str(script), str(ROBO), str(raiz), portal.url], env=env,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def rodar():
        p = iniciar()
        saida, _ = p.communicate(timeout=120)
        return saida

    a.iniciar, a.rodar = iniciar, rodar
    yield a
    portal.srv.shutdown()


def _pedido(raiz: Path, n: int = 1) -> list[str]:
    """Coleta terminada: arquivos em disco e o pedido local (formato atual, do robô antigo)."""
    ctx = ContextoArmazenamento("portal", A, "nfe_emitidas", "cnpj", "11222333000181", "Padaria", "15", "Contábil")
    with abrir_empresa(raiz, ctx) as empresa:
        pasta = criar_subpasta_validada(pasta_da_competencia(empresa, "2026-11"), "NF-e Saida")
    rels = {}
    for i in range(n):
        arq = pasta / f"n{i}.xml"
        arq.write_bytes(f"<nfe>ficticia {i}</nfe>".encode())
        rels[arq.relative_to(raiz).as_posix()] = assinatura(arq)
    campos = {"status": "concluido", "mensagem": "Coleta concluída.", "qtd_xml": n,
              "detalhes": {"nfe_saida": {"situacao": "concluido", "arquivos": n}}}
    EntregaDrive(raiz, "gdrive:pasta").registrar(TAREFA, campos, {"nfe_saida": rels})
    return list(rels)


def _no_drive(amb, rel):
    p = amb.drive / rel
    return p.read_bytes() if p.is_file() else None


def _stat(amb, rel):
    s = (amb.drive / rel).stat()
    return s.st_ino, s.st_mtime_ns


def _matar_em(amb, funcao):
    amb.portal.segurar = funcao
    p = amb.iniciar()
    chegou = amb.portal.segurando.wait(20)
    p.send_signal(signal.SIGKILL)
    p.wait(10)
    assert chegou, f"o robô não chamou {funcao}"


def test_e5_morto_antes_do_registro_no_banco_o_pedido_local_e_registrado_e_entregue_uma_vez(amb):
    [rel] = _pedido(amb.raiz)
    _matar_em(amb, "xml_entrega_registrar")
    amb.rodar()
    regs = amb.portal.de("xml_entrega_registrar")
    assert {(c["p_tarefa"], c["p_tentativa"]) for c in regs} == {(TAREFA["id"], TAREFA["tentativa_id"])}
    assert all({a["caminho"] for a in c["p_arquivos"]} == {rel} for c in regs)
    assert _no_drive(amb, rel) == (amb.raiz / rel).read_bytes()
    assert [c["p_md5"] for c in amb.portal.de("xml_entrega_confirmar")][-1:] == [assinatura(amb.raiz / rel)]


def test_e5_morto_depois_do_drive_e_antes_da_confirmacao_so_confirma_sem_novo_envio(amb):
    [rel] = _pedido(amb.raiz)
    _matar_em(amb, "xml_entrega_confirmar")
    assert _no_drive(amb, rel) is not None, "o Drive já tinha recebido"
    antes = _stat(amb, rel)
    amb.rodar()
    assert _stat(amb, rel) == antes, "reenviou o que o Drive já tinha"
    assert amb.portal.de("xml_entrega_confirmar"), "a confirmação não foi refeita"


def test_e5_arquivo_local_alterado_nunca_e_confirmado_nem_enviado(amb):
    [rel] = _pedido(amb.raiz)
    (amb.raiz / rel).write_bytes(b"<nfe>outra</nfe>")
    amb.rodar()
    assert amb.portal.de("xml_entrega_registrar"), "o pedido local não chegou ao registro"
    assert _no_drive(amb, rel) is None
    assert not amb.portal.de("xml_entrega_confirmar")


def test_e15_pedido_do_robo_antigo_migra_uma_vez_e_e_entregue_uma_vez(amb):
    [rel] = _pedido(amb.raiz)
    amb.rodar()
    amb.rodar()
    regs = amb.portal.de("xml_entrega_registrar")
    assert {(c["p_tarefa"], c["p_tentativa"]) for c in regs} == {(TAREFA["id"], TAREFA["tentativa_id"])}
    assert _no_drive(amb, rel) == (amb.raiz / rel).read_bytes()
    assert not list((amb.raiz / "_diagnostico" / "entregas-atf").glob("*.json")), "o pedido antigo ficou para o robô antigo"
    finais = [c for c in amb.portal.de("xml_atualizar_tarefa_reservada") if "status" in c.get("p_campos", {})]
    assert not finais, "com banco novo, a tarefa não é encerrada pelo caminho antigo"


def test_e16_robo_novo_com_banco_antigo_mantem_o_fluxo_atual(amb):
    [rel] = _pedido(amb.raiz)
    amb.portal.sem_funcoes_novas = True
    amb.rodar()
    tentou = [n for n, _, codigo in amb.portal.chamadas if n == "xml_entrega_registrar" and codigo == 404]
    assert tentou, "o robô novo não consultou o registro de entrega"
    finais = [c["p_campos"]["status"] for c in amb.portal.de("xml_atualizar_tarefa_reservada") if "status" in c.get("p_campos", {})]
    assert finais == ["concluido"] and _no_drive(amb, rel) is not None


def test_e18_suspensao_entre_dois_arquivos_o_segundo_nao_sai_e_liberado_conclui_sem_repetir_o_primeiro(amb):
    rels = _pedido(amb.raiz, 2)
    amb.portal.apos_confirmar = lambda: setattr(amb.portal, "suspenso", True)  # suspenso logo depois do primeiro
    amb.rodar()
    enviados = [r for r in rels if _no_drive(amb, r) is not None]
    assert len(amb.portal.de("xml_entrega_autorizar")) >= 2, "o segundo arquivo não perguntou ao banco"
    assert len(enviados) == 1, enviados
    antes = _stat(amb, enviados[0])
    amb.portal.apos_confirmar, amb.portal.suspenso = None, False
    amb.rodar()
    assert all(_no_drive(amb, r) is not None for r in rels)
    assert _stat(amb, enviados[0]) == antes, "o primeiro foi enviado de novo"
