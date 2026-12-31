"""Spec 04, item 8: a lista da limpeza de 60 dias. Banco real, acervo no disco e Drive de mentira. Dados fictícios."""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from datetime import datetime, timedelta, timezone

import pytest

import arquivos
import aviso_pasta
import limpeza
from armazenamento import PASTA_CONTEXTOS
from test_spec03_publicador_pg import A, IE, MES, OUTRO, amb, lab, nfe, nota, pg, pytestmark, zipar  # noqa: F401

ZIP = ("a.zip", zipar(nota(1), nota(2)))


def _registrar(lab, *arqs, encerrar=True):  # noqa: F811
    """Como o robô: registra no banco, publica e encerra."""
    t = lab.tarefa
    # a coleta que o laboratório já registrou, de outro mês, dá lugar a esta
    for a in [*lab.raiz.rglob("n0.xml")]:
        shutil.rmtree(a.parents[1])
    lab.sql(f"""set session_replication_role=replica; delete from xml_entrega_tarefas; delete from xml_entregas;
        update xml_agendamentos set competencia='{MES}-01';
        update xml_tarefas set status='processando', entrega_desfecho=null, reserva_ate=now() + interval '15 minutes' where id='{t["id"]}'""")
    recebidos = lab.pedido(*arqs)
    lab.rpc("xml_entrega_registrar", p_tarefa=t["id"], p_tentativa=t["tentativa_id"], p_campos={"status": "concluido", "detalhes": {}},
            p_arquivos=[{"servico": s, "caminho": c, "md5": m, "tamanho": 1} for s, c, m in recebidos])
    if encerrar:
        assert lab.rpc("xml_entrega_encerrar", p_tarefa=t["id"], p_tentativa=t["tentativa_id"], p_arquivos=lab.robo.entregar(t, MES, recebidos)) is True


@pytest.fixture
def velho(lab):  # noqa: F811
    _registrar(lab, ZIP)
    return lab


def _listar(lab, dias=61, **k):  # noqa: F811
    antes = {p: p.stat().st_mtime_ns for p in lab.raiz.rglob("*")}
    situacao = json.loads(lab.sql(f"set role service_role; select public.xml_limpeza_situacao('{A}')").splitlines()[-1])
    meses = limpeza.listar(lab.raiz, A, situacao, datetime.now(timezone.utc) + timedelta(days=dias), **k)
    assert {p: p.stat().st_mtime_ns for p in lab.raiz.rglob("*")} == antes, "a lista não muda nada no servidor"
    return meses


def _motivos(lab, **k):  # noqa: F811
    [mes] = _listar(lab, **k)
    assert (mes.org, mes.ie, mes.competencia) == (A, IE, MES)
    return dict(mes.motivos)


def test_mes_inteiro_confirmado_ha_60_dias_poderia_sair(velho):
    velho.acervo("aviso do sistema.txt", b"x")
    [mes] = _listar(velho, drive=velho.real)
    assert mes.liberado and (mes.arquivos, mes.derivados, mes.tamanho) == (1, 1, len(ZIP[1]))
    assert _motivos(velho, dias=59) == {"recente": 1}


@pytest.mark.parametrize("mudanca, motivo", [
    ("update organizacoes set ativo=false", "suspenso"),
    ("update xml_publicacoes set estado='retirar'", "pela_metade"),
    ("update xml_publicacoes set solto=true where texto is null", "nota_solta"),
    ("update xml_pasta_meses set versao=0", "nao_publicado"),
    ("update xml_entregas set estado='so_na_vps', confirmada_em=null", "so_no_servidor"),
    ("update xml_entregas set estado='pendente', confirmada_em=null", "nao_entregue"),
    ("update xml_entregas set estado='conflito', confirmada_em=null", "nao_entregue"),
    ("update xml_entregas set estado='cancelada', motivo='pedido_cancelado', confirmada_em=null", "so_de_cancelado"),
    ("update xml_entregas set estado='cancelada', motivo='substituida', confirmada_em=null", "nao_entregue"),
    ("delete from xml_entregas", "sem_pedido"),
    ("insert into xml_pasta_conferencias(pasta_id,competencia,item,versoes,vale,aplicada) select id,'2026-09-01','nota:1','[1,2]','1',true from xml_pastas_entrega", "conferencia"),
    ("alter table organizacoes disable trigger xml_drive_rota_mudar; update organizacoes set drive_rotas=null", "rota_antiga"),
])
def test_cada_motivo_prende_o_mes(velho, mudanca, motivo):
    velho.sql(f"set session_replication_role=replica; {mudanca}")
    assert _motivos(velho).get(motivo) == 1


def test_versoes_a_conferir_no_servidor_prendem_mesmo_sem_registro_no_banco(velho):
    """Quem guarda a outra versão da nota é a pasta Conferir XML, fora da pasta do mês."""
    [z] = velho.raiz.rglob("a.zip")
    outra = z.parents[1] / arquivos.PASTA_CONFERIR_XML / z.parent.name / ("1" * 44) / "Versão 1.xml"
    outra.parent.mkdir(parents=True)
    outra.write_bytes(b"x")
    assert _motivos(velho) == {"conferencia": 1}


def test_arquivo_sem_registro_e_md5_diferente_prendem(velho):
    velho.acervo("outro.zip", zipar(nota(3)))
    assert _motivos(velho) == {"sem_registro": 1}
    velho.acervo("a.zip", zipar(nota(4)))
    assert _motivos(velho) == {"sem_registro": 2}


@pytest.mark.parametrize("fila", ["entregas-atf/suspensas", "entregas-sem-destino", "entregas-v2"])
def test_pedido_em_andamento_no_banco_ou_no_disco_prende(lab, fila):  # noqa: F811
    _registrar(lab, ZIP, encerrar=False)
    assert _motivos(lab)["pedido_aberto"] == 1
    lab.sql("set session_replication_role=replica; update xml_tarefas set status='concluido'")
    assert "pedido_aberto" not in _motivos(lab)
    fila = lab.raiz / "_diagnostico" / fila
    fila.mkdir(parents=True, exist_ok=True)
    (fila / "x.json").write_text(json.dumps({"escopo": {"org_id": A, "ie": IE, "data_inicio": f"{MES}-01"}}))
    assert _motivos(lab)["pedido_aberto"] == 1


def test_atalho_no_lugar_do_arquivo_prende(velho, tmp_path):
    """O conteúdo está certo, mas fora do acervo: a lista não segue atalho."""
    [z] = velho.raiz.rglob("a.zip")
    fora = tmp_path / "fora.zip"
    fora.write_bytes(z.read_bytes())
    z.unlink()
    z.symlink_to(fora)
    assert _motivos(velho) == {"ilegivel": 1}


def test_aviso_da_pasta_mudado_no_drive_nao_prende(lab):  # noqa: F811
    _registrar(lab, ("a.zip", zipar(nota(1), nfe(OUTRO, OUTRO, 50))))
    lab.sql("set session_replication_role=replica; update xml_publicacoes set solto=false; update xml_entregas set estado='confirmada', confirmada_em=now()")
    assert _motivos(lab, drive=lab.real) == {}, "o mês poderia sair: o Drive é consultado"
    [aviso] = [i for i, f in lab.real.f.items() if f["nome"] == aviso_pasta.NOME]
    lab.real.f[aviso]["dados"] = b"anotado pelo escritorio"
    assert _motivos(lab, drive=lab.real) == {}


def test_no_drive_so_o_que_foi_alterado_prende(velho):
    f = velho.real.f[velho.real.achar("a.zip")]
    certo = f["dados"]
    f["dados"] = b"alterado"
    assert _motivos(velho, drive=velho.real) == {"drive_diferente": 1} and _motivos(velho) == {}
    f["lixeira"] = True
    assert _motivos(velho, drive=velho.real) == {}, "alterado e depois apagado: não há mais o que conferir"
    f["dados"] = certo
    assert _motivos(velho, drive=velho.real) == {}

    class Fora:
        def ver(self, _):
            raise OSError("rede")
    assert _motivos(velho, drive=Fora()) == {"drive_sem_resposta": 1}


def test_nfse_dossie_e_cache_nao_entram_e_mes_repetido_prende(velho):
    [mes] = [p for p in velho.raiz.rglob("*") if p.is_dir() and p.name in (MES, "092026")]
    for outra in ("_cache", "Dossiê MEI", "132026"):
        (mes.parent / outra).mkdir()
        (mes.parent / outra / "x.xml").write_bytes(b"x")
    (mes.parents[2] / "nfse_nacional" / "cnpj_1" / "092026").mkdir(parents=True)
    assert _motivos(velho) == {}
    (mes.parent / (MES if mes.name != MES else "092026")).mkdir()
    assert [dict(m.motivos) for m in _listar(velho)] == [{"pasta_repetida": 1}] * 2


def test_o_programa_mostra_os_numeros_e_grava_a_lista(velho, monkeypatch, capsys, tmp_path):
    import config
    import robo_xml

    class Portal:
        def __init__(self, *a):
            pass

        def rpc(self, funcao, p_org):
            return velho.rpc(funcao, p_org=p_org)
    monkeypatch.setattr(robo_xml, "Portal", Portal)
    monkeypatch.setattr(config, "carregar", lambda **k: {"portal": {"supabase_url": "", "chave_service_role": ""}, "pastas": {"destino": str(velho.raiz)}})
    fora = "00000000-0000-4000-8000-0000000000ff"
    (velho.raiz / PASTA_CONTEXTOS / "portal" / f"org_{fora}").mkdir()
    lista = tmp_path / "lista.csv"
    md5 = hashlib.md5(ZIP[1]).hexdigest()
    assert limpeza.main(["--csv", str(lista)]) == 0
    saida = capsys.readouterr().out
    assert "Poderiam sair: 0" in saida and "Entregue há menos de 60 dias: 1 (em 1, é o único)" in saida and "Nada foi apagado." in saida
    assert "use --conferir-drive" in saida and fora in saida
    assert f"{A};{IE};{MES};1;{len(ZIP[1])};fica;Entregue há menos de 60 dias" in lista.read_text("utf-8-sig")
    assert hashlib.md5(next(velho.raiz.rglob("a.zip")).read_bytes()).hexdigest() == md5


def test_todo_motivo_tem_texto_e_ninguem_do_portal_le_a_situacao(velho):
    assert limpeza.resumo([limpeza.Mes(A, IE, MES, motivos=limpeza.Counter({m: 1})) for m in limpeza.MOTIVOS], True).count("é o único") == len(limpeza.MOTIVOS)
    for papel in ("anon", "authenticated"):
        with pytest.raises(RuntimeError, match="permission denied"):
            velho.sql(f"set role {papel}; select public.xml_limpeza_situacao('{A}')")
    assert "limpeza" in sys.modules
