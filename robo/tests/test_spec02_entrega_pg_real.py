"""Spec 02 / D2, oráculos de concorrência do revisor B em PostgreSQL real, com sessões psql separadas.
Contrato: docs/engineering/V1.0.0-SPEC02-DESENHO.md, "Refutação do C (22/12) e texto que vale".
- E13: registrar e confirmar simultâneos com arquivo comum: nenhum deadlock, nada perdido.
- Corrida registrar x reservar coleta com tentativa vencida: exatamente um vence, nos dois ordenamentos.
Pulado sem o binário em /var/tmp/lvlab/pg17. Banco descartável, dados fictícios. Falha esperada até o D2 existir.
Lacuna: os nomes das colunas de xml_entregas não estão no desenho; supõe-se `caminho` e `estado`."""
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import pytest

PG = Path("/var/tmp/lvlab/pg17/bin")
SCHEMA = Path(__file__).resolve().parents[2] / "web" / "supabase" / "schema.sql"
D2 = "D2 ainda não implementado (xml_entrega_registrar/confirmar e a situação 'entregando')"
pytestmark = [pytest.mark.skipif(not (PG / "postgres").is_file(), reason="PostgreSQL de laboratório ausente"),
              pytest.mark.xfail(strict=True, reason=D2)]
A = "00000000-0000-4000-8000-0000000000a1"
AUTH = """create schema auth; create table auth.users(id uuid primary key);
create role anon; create role authenticated; create role service_role bypassrls;
create function auth.uid() returns uuid language sql stable as $$select null::uuid$$;"""


def _como_nobody(cmd, **kw):
    return subprocess.run(["setpriv", "--reuid=nobody", "--regid=nogroup", "--clear-groups", *cmd],
                          capture_output=True, text=True, timeout=120, **kw)


@pytest.fixture(scope="module")
def pg():
    base = Path(tempfile.mkdtemp(prefix="lvpg-", dir=os.environ.get("TMPDIR", "/tmp")))
    dados, sock = base / "dados", base / "sock"
    sock.mkdir()
    shutil.chown(base, "nobody", "nogroup")
    shutil.chown(sock, "nobody", "nogroup")
    r = _como_nobody([str(PG / "initdb"), "-D", str(dados), "-U", "lab", "-A", "trust"])
    assert r.returncode == 0, r.stderr
    r = _como_nobody([str(PG / "pg_ctl"), "-D", str(dados), "-l", str(base / "log"), "-w", "start",
                      "-o", f"-k {sock} -c listen_addresses='' -c deadlock_timeout=200ms"])
    assert r.returncode == 0, r.stderr
    try:
        yield sock
    finally:
        _como_nobody([str(PG / "pg_ctl"), "-D", str(dados), "-m", "immediate", "stop"])
        shutil.rmtree(base, ignore_errors=True)


def _psql(sock, banco, sql: str) -> str:
    r = subprocess.run([str(PG / "psql"), "-X", "-q", "-At", "-v", "ON_ERROR_STOP=1", "-h", str(sock), "-U", "lab", "-d", banco],
                       input=sql, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-2000:]
    return r.stdout.strip()


class Sessao:
    """Uma conexão psql viva; `enviar` não espera, `ler` espera a resposta (ou o prazo)."""

    def __init__(self, sock, banco):
        self.p = subprocess.Popen([str(PG / "psql"), "-X", "-q", "-At", "-h", str(sock), "-U", "lab", "-d", banco],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.q: queue.Queue[str] = queue.Queue()
        threading.Thread(target=lambda: [self.q.put(l) for l in self.p.stdout], daemon=True).start()

    def enviar(self, sql: str):
        self.p.stdin.write(sql.rstrip().rstrip(";") + ";\n\\echo __FIM__\n")
        self.p.stdin.flush()

    def ler(self, prazo: float = 30) -> str:
        linhas, fim = [], time.time() + prazo
        while time.time() < fim:
            try:
                linha = self.q.get(timeout=0.2).rstrip("\n")
            except queue.Empty:
                continue
            if linha == "__FIM__":
                return "\n".join(linhas)
            linhas.append(linha)
        raise TimeoutError("\n".join(linhas) or "sessão sem resposta")

    def fechar(self):
        self.p.stdin.close()
        self.p.wait(10)


_n = [0]


def _banco(sock, empresas: int) -> str:
    _n[0] += 1
    nome = f"d2_{_n[0]}"
    _psql(sock, "postgres", f"create database {nome}")
    _psql(sock, nome, AUTH + "\n" + SCHEMA.read_text(encoding="utf-8"))
    sql = [f"insert into organizacoes(id,nome) values('{A}','Esc 1');",
           f"insert into xml_acessos(org_id,login,senha_cifrada) values('{A}','login1','v1:x');"]
    for i in range(1, empresas + 1):
        sql.append(f"insert into xml_empresas(org_id,ie,cnpj,nome,acesso_id,tipos) select '{A}','1601{i:05d}',"
                   f"'112223330{i:03d}81','Emp {i}',id,array['nfe_saida'] from xml_acessos where org_id='{A}';")
    _psql(sock, nome, "\n".join(sql))
    return nome


def _agendar_e_reservar(sock, banco, meses_atras: int = 0) -> list[tuple[str, str]]:
    _psql(sock, banco, f"""select xml_agendar_periodo('{A}'::uuid, null, (date_trunc('month', now()) - interval '{meses_atras} month')::date,
      (date_trunc('month', now()) - interval '{meses_atras} month')::date, now(), 'sefaz', 'x',
      (select jsonb_agg(jsonb_build_object('id', id, 'tipos', array['nfe_saida'])) from xml_empresas where org_id='{A}'), null)""")
    saida = _psql(sock, banco, "select id || '|' || tentativa_id from xml_atf_reservar_lote('r1', '', 15)")
    return [tuple(l.split("|")) for l in saida.splitlines() if l]


def _arq(nome: str, md5: str = "0" * 32) -> dict:
    return {"servico": "nfe_saida", "caminho": f"Arquivos por empresa v2/portal/org_{A}--Esc/sefaz_pb/{nome}", "md5": md5,
            "tamanho": 10}


def _registrar(t, tent, arqs) -> str:
    campos = {"mensagem": "ok", "qtd_xml": len(arqs), "detalhes": {"nfe_saida": {"situacao": "concluido", "arquivos": len(arqs)}}}
    return (f"select xml_entrega_registrar('{t}'::uuid, '{tent}'::uuid, '{json.dumps(campos)}'::jsonb, "
            f"'{json.dumps(arqs)}'::jsonb)")


def _confirmar(t, tent, a) -> str:
    return f"select xml_entrega_confirmar('{t}'::uuid, '{tent}'::uuid, '{a['caminho']}', '{a['md5']}')"


@pytest.mark.parametrize("rodada", range(8))
def test_e13_registrar_e_confirmar_simultaneos_com_arquivo_comum_sem_deadlock(pg, rodada):
    banco = _banco(pg, 2)
    (t1, e1), (t2, e2) = _agendar_e_reservar(pg, banco)
    comum, so1, so2 = _arq(f"r{rodada}/comum.xml"), _arq(f"r{rodada}/um.xml"), _arq(f"r{rodada}/dois.xml")
    _psql(pg, banco, _registrar(t1, e1, [comum, so1]))
    trava, s1, s2 = (Sessao(pg, banco) for _ in range(3))
    try:
        trava.enviar(f"begin; select 1 from organizacoes where id='{A}' for update")  # os dois partem juntos
        trava.ler()
        ordem = [(s1, _confirmar(t1, e1, comum)), (s2, _registrar(t2, e2, [comum, so2]))]
        for s, sql in (ordem if rodada % 2 else ordem[::-1]):
            s.enviar(sql)
        time.sleep(0.3)
        trava.enviar("commit")
        trava.ler()
        saidas = [s1.ler(60), s2.ler(60)]
    finally:
        for s in (trava, s1, s2):
            s.fechar()
    assert not any("ERROR" in x or "deadlock" in x for x in saidas), saidas
    _psql(pg, banco, _confirmar(t1, e1, so1) + ";\n" + _confirmar(t2, e2, so2))
    linhas = _psql(pg, banco, f"select estado from xml_entregas where caminho='{comum['caminho']}'").splitlines()
    assert linhas == ["confirmada"], linhas  # um registro só para o arquivo comum
    estados = _psql(pg, banco, f"select status from xml_tarefas where id in ('{t1}','{t2}') order by id").splitlines()
    assert estados == ["concluido", "concluido"], estados  # nada perdido


@pytest.mark.parametrize("primeiro", ["registrar", "reservar"])
def test_corrida_registrar_x_reservar_coleta_com_tentativa_vencida(pg, primeiro):
    banco = _banco(pg, 1)
    [(t, tent)] = _agendar_e_reservar(pg, banco)
    _psql(pg, banco, f"update xml_tarefas set reserva_ate = now() - interval '1 second' where id='{t}'")
    trava, s_reg, s_res = (Sessao(pg, banco) for _ in range(3))
    try:
        trava.enviar(f"begin; select 1 from xml_tarefas where id='{t}' for update")  # alinha as duas na mesma linha
        trava.ler()
        pedidos = {"registrar": (s_reg, _registrar(t, tent, [_arq("x.xml")])),
                   "reservar": (s_res, "select id || '|' || tentativa_id from xml_atf_reservar_lote('r2', '', 15)")}
        segundo = "reservar" if primeiro == "registrar" else "registrar"
        for nome in (primeiro, segundo):
            pedidos[nome][0].enviar(pedidos[nome][1])
            time.sleep(0.5)
        trava.enviar("commit")
        trava.ler()
        reg, res = s_reg.ler(60), s_res.ler(60)
    finally:
        for s in (trava, s_reg, s_res):
            s.fechar()
    assert "does not exist" not in reg, reg  # recusa limpa, não função ausente
    status, atual = _psql(pg, banco, f"select status || '|' || coalesce(tentativa_id::text,'') from xml_tarefas where id='{t}'").split("|")
    reservada_de_novo = any(l.startswith(t) for l in res.splitlines())
    entregas = int(_psql(pg, banco, f"select count(*) from xml_entrega_tarefas where tarefa_id='{t}'"))
    if primeiro == "registrar":  # a tentativa ainda é a da tarefa: o registro vale e a coleta não volta
        assert (status, atual, reservada_de_novo, entregas > 0) == ("entregando", tent, False, True), (reg, res)
    else:  # a coleta reiniciou a vencida e a reservou de novo: o registro da tentativa velha é recusado
        assert status == "processando" and atual != tent and reservada_de_novo and entregas == 0, (reg, res)
