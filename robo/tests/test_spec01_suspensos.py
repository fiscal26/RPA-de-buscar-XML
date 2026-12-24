"""Spec 01 / PO-78-27 — escritório suspenso não recebe nada novo no Drive; ao reativar, o guardado na VPS segue.
Testes do autor (papel A) para as condições 27-1/27-2/27-3 do revisor C. O rclone real não está disponível aqui: as
regras de filtro são avaliadas por um emulador da semântica documentada (primeira regra que casa; '*' não cruza '/',
'**' cruza; '/' inicial ancora na raiz). A confirmação com rclone e Drive reais é item de homologação (Spec 06)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import drive_pdfs
import suspensos
from armazenamento import ContextoArmazenamento, abrir_empresa, criar_subpasta_validada, pasta_da_competencia

A = "00000000-0000-4000-8000-0000000000a1"
B = "00000000-0000-4000-8000-0000000000b1"
AGORA = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def raiz(tmp_path_factory):
    return tmp_path_factory.mktemp("r")


def _arquivo_do_escritorio(raiz: Path, org: str, nome: str, dias: int = 0) -> Path:
    ctx = ContextoArmazenamento("portal", org, "nfe_emitidas", "cnpj", "11222333000181", "Padaria", "15", "Contábil")
    with abrir_empresa(raiz, ctx) as empresa:
        pasta = criar_subpasta_validada(pasta_da_competencia(empresa, "2026-11"), "NF-e Emitidas")
    arquivo = pasta / nome
    arquivo.write_bytes(org.encode())
    if dias:
        antigo = time.time() - dias * 86400
        os.utime(arquivo, (antigo, antigo))
    return arquivo


# ---------------------------------------------------------------- emulador das regras de filtro do rclone
def _regex(padrao: str) -> re.Pattern:
    ancorado = padrao.startswith("/")
    corpo = re.escape(padrao.lstrip("/")).replace(r"\*\*", "\0").replace(r"\*", "[^/]*").replace("\0", ".*")
    return re.compile(("^" if ancorado else r"(^|.*/)") + corpo + "$")


def _copia(raiz: Path, regras: list[tuple[str, str]], max_age_dias: int | None = None) -> set[str]:
    """Arquivos que 'rclone copy raiz' enviaria com as regras (+/-) na ordem dada e a janela de idade."""
    compiladas = [(sinal, _regex(p)) for sinal, p in regras]
    enviados = set()
    for arq in raiz.rglob("*"):
        if not arq.is_file():
            continue
        rel = arq.relative_to(raiz).as_posix()
        if max_age_dias is not None and time.time() - arq.stat().st_mtime > max_age_dias * 86400:
            continue
        sinal = next((s for s, rx in compiladas if rx.match(rel)), "+")
        if sinal == "+":
            enviados.add(rel)
    return enviados


def _regras_do_timer(arquivo_exclusoes: Path) -> list[tuple[str, str]]:
    """As do ExecStart principal de drive.sh: --exclude _diagnostico/** --exclude .v2-*, os controles internos (Spec 03), --exclude-from <arquivo> e,
    depois das exclusões, --filter: só os documentos em portal/ (S7)."""
    linhas = [x for x in arquivo_exclusoes.read_text(encoding="utf-8").splitlines() if x.strip()]
    return [("-", x) for x in ("_diagnostico/**", ".v2-*", *drive_pdfs.CONTROLES_INTERNOS, *linhas)] + [
        ("+", "/Arquivos por empresa v2/portal/**"), ("-", "**")]


def _regras_do_filtro(arquivo: Path) -> list[tuple[str, str]]:
    return [(x[0], x[2:]) for x in arquivo.read_text(encoding="utf-8").splitlines() if x.strip()]


def test_emulador_confere_com_a_semantica_documentada():
    assert _regex("/Arquivos por empresa v2/portal/org_X*/**").match("Arquivos por empresa v2/portal/org_X--Esc/a/b.xml")
    assert not _regex("/Arquivos por empresa v2/portal/org_X*/**").match("x/Arquivos por empresa v2/portal/org_X/a.xml")
    assert _regex("_diagnostico/**").match("Arquivos por empresa v2/_diagnostico/portal/a.xml")
    assert not _regex("/a/*.xml").match("a/b/c.xml")


# ------------------------------------------------------------------------------------- lista (robô)
def test_lista_e_gravada_com_data_e_detecta_reativacao(raiz):
    assert suspensos.gravar(raiz, [A, B], agora=AGORA) == []
    dados = json.loads((raiz / "_diagnostico" / suspensos.LISTA).read_text())
    assert dados == {"gerado_em": AGORA.isoformat(), "suspensos": [A, B]}
    assert suspensos.gravar(raiz, [B], agora=AGORA) == [A]
    assert suspensos.reativados_pendentes(raiz) == [A]
    assert suspensos.gravar(raiz, [], agora=AGORA) == [B]
    assert suspensos.reativados_pendentes(raiz) == [A, B], "reativações se acumulam até a cópia"


def test_lista_anterior_corrompida_nao_inventa_reativacao(raiz):
    diag = raiz / "_diagnostico"
    diag.mkdir()
    (diag / suspensos.LISTA).write_text("{corrompido")
    assert suspensos.gravar(raiz, [], agora=AGORA) == []
    assert suspensos.reativados_pendentes(raiz) == []


def test_id_invalido_no_banco_nao_grava_lista(raiz):
    suspensos.gravar(raiz, [A], agora=AGORA)
    with pytest.raises(Exception):
        suspensos.gravar(raiz, ["../../etc"], agora=AGORA)
    assert json.loads((raiz / "_diagnostico" / suspensos.LISTA).read_text())["suspensos"] == [A]


# ------------------------------------------------------------------------- lista (cópia periódica, 27-3)
def test_lista_valida_e_usada_e_guardada_como_ultima(raiz):
    suspensos.gravar(raiz, [A], agora=AGORA)
    assert suspensos.suspensos_para_copia(raiz, agora=AGORA) == [A]
    assert (raiz / "_diagnostico" / suspensos.ULTIMA_VALIDA).is_file()


@pytest.mark.parametrize("conteudo", ["{corrompido", '{"suspensos": "x", "gerado_em": "2026"}', '{"suspensos": ["nao-uuid"], "gerado_em": "2026-12-18T00:00:00+00:00"}'])
def test_lista_ilegivel_usa_a_ultima_valida_e_nunca_vira_vazia(raiz, conteudo):
    suspensos.gravar(raiz, [A], agora=AGORA)
    suspensos.suspensos_para_copia(raiz, agora=AGORA)
    (raiz / "_diagnostico" / suspensos.LISTA).write_text(conteudo)
    assert suspensos.suspensos_para_copia(raiz, agora=AGORA) == [A]


def test_lista_ilegivel_sem_nenhuma_valida_impede_a_copia(raiz):
    (raiz / "_diagnostico").mkdir()
    (raiz / "_diagnostico" / suspensos.LISTA).write_text("{corrompido")
    with pytest.raises(suspensos.ListaSuspensosInvalida):
        suspensos.suspensos_para_copia(raiz, agora=AGORA)
    with pytest.raises(suspensos.ListaSuspensosInvalida):  # o ExecStartPre falha: o rclone não roda nesta vez
        drive_pdfs.escrever_exclusoes_copia(raiz, raiz / "_diagnostico" / "drive-exclusoes.txt")


def test_lista_ausente_na_primeira_implantacao_copia_com_aviso(raiz, caplog):
    assert suspensos.suspensos_para_copia(raiz, agora=AGORA) is None
    assert "primeira implantação" in caplog.text


def test_lista_ausente_depois_de_uma_valida_mantem_a_ultima(raiz):
    suspensos.gravar(raiz, [A], agora=AGORA)
    suspensos.suspensos_para_copia(raiz, agora=AGORA)
    (raiz / "_diagnostico" / suspensos.LISTA).unlink()
    assert suspensos.suspensos_para_copia(raiz, agora=AGORA) == [A]


# Contrato alterado pela PO-78-28 em 22/12/2026 (antes: a lista antiga valia por qualquer tempo, só com aviso). Com o robô
# parado, uma suspensão feita no portal não chega à lista: sem uma lista atual, nada vai ao Drive.
@pytest.mark.parametrize("idade, vale", [(timedelta(0), True), (timedelta(minutes=3), True),
                                         (timedelta(minutes=3, seconds=1), False), (timedelta(hours=2), False),
                                         (timedelta(minutes=-1), True), (timedelta(minutes=-1, seconds=-1), False)])
@pytest.mark.parametrize("origem", ["lista", "ultima-valida-lista-ausente", "ultima-valida-lista-ilegivel"])
def test_lista_so_vale_dentro_da_validade(raiz, idade, vale, origem):
    suspensos.gravar(raiz, [A], agora=AGORA)
    if origem != "lista":
        suspensos.suspensos_para_copia(raiz, agora=AGORA)
        lista = raiz / "_diagnostico" / suspensos.LISTA
        lista.unlink() if origem.endswith("ausente") else lista.write_text("{corrompido")
    if vale:
        assert suspensos.suspensos_para_copia(raiz, agora=AGORA + idade) == [A]
    else:
        with pytest.raises(suspensos.ListaSuspensosInvalida, match="fora da validade"):
            suspensos.suspensos_para_copia(raiz, agora=AGORA + idade)


# --------------------------------------------------------------------- timer: suspenso não vai, ativo vai
def test_timer_nao_copia_a_pasta_v2_do_suspenso_e_copia_a_dos_demais(raiz):
    a = _arquivo_do_escritorio(raiz, A, "a.xml")
    b = _arquivo_do_escritorio(raiz, B, "b.xml")
    suspensos.gravar(raiz, [A])
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    enviados = _copia(raiz, _regras_do_timer(exclusoes), max_age_dias=35)
    assert b.relative_to(raiz).as_posix() in enviados
    assert a.relative_to(raiz).as_posix() not in enviados
    assert a.read_bytes() == A.encode(), "nada é apagado na VPS"
    assert not any(x.startswith("_diagnostico/") for x in enviados)


def test_controle_sem_suspensao_o_timer_copia_os_dois(raiz):
    a = _arquivo_do_escritorio(raiz, A, "a.xml")
    suspensos.gravar(raiz, [])
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    assert a.relative_to(raiz).as_posix() in _copia(raiz, _regras_do_timer(exclusoes), max_age_dias=35)


# ------------------------------------------------------------- reativação: cópia única sem a janela (27-1)
class _Rclone:
    def __init__(self, raiz, falhar=False):
        self.raiz, self.falhar, self.chamadas, self.janelas = raiz, falhar, [], []

    def __call__(self, *args):
        # C10-P2-02: a cópia do reativado leva a janela contada da suspensão (não a de 35 dias a partir de hoje)
        assert args[0] == "copy" and "--max-age" in args and "--immutable" in args and "--checksum" in args
        filtro = Path(args[args.index("--filter-from") + 1])
        segundos = int(args[args.index("--max-age") + 1].rstrip("s"))
        self.janelas.append(segundos)
        self.chamadas.append((args, _copia(self.raiz, _regras_do_filtro(filtro), max_age_dias=segundos / 86400)))
        if self.falhar:
            raise subprocess.CalledProcessError(1, "rclone")
        return ""


def suspenso_ha_70_dias(raiz, orgs):
    suspensos.gravar(raiz, orgs, agora=datetime.now(timezone.utc) - timedelta(days=70))


def _preparar_reativacao(raiz):
    antigo = _arquivo_do_escritorio(raiz, A, "antigo.xml", dias=60)  # guardado durante a suspensão longa
    _arquivo_do_escritorio(raiz, A, "diag.xml")
    outro = _arquivo_do_escritorio(raiz, B, "b-antigo.xml", dias=60)
    suspenso_ha_70_dias(raiz, [A])  # o arquivo de 60 dias foi gravado durante a suspensão
    suspensos.gravar(raiz, [])
    exclusoes = raiz / "_diagnostico" / "drive-exclusoes.txt"
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    return antigo, outro, exclusoes


def test_reativado_recebe_o_que_passou_da_janela_de_35_dias(raiz, monkeypatch):
    antigo, outro, exclusoes = _preparar_reativacao(raiz)
    # sem o passo novo, o timer comum nunca enviaria o arquivo de 60 dias (C-01b 27-1)
    assert antigo.relative_to(raiz).as_posix() not in _copia(raiz, _regras_do_timer(exclusoes), max_age_dias=35)
    rclone = _Rclone(raiz)
    monkeypatch.setattr(drive_pdfs, "_rclone", rclone)
    assert drive_pdfs.copiar_reativados(raiz, "gdrive:X", exclusoes) == 0
    (_, enviados), = [c for c in rclone.chamadas]
    assert antigo.relative_to(raiz).as_posix() in enviados
    assert outro.relative_to(raiz).as_posix() not in enviados, "só a pasta do reativado"
    assert not any("_diagnostico" in x or "/.v2-" in x for x in enviados)
    assert suspensos.reativados_pendentes(raiz) == []
    assert not list((raiz / "_diagnostico").glob("*.filtro"))
    assert drive_pdfs.copiar_reativados(raiz, "gdrive:X", exclusoes) == 0 and len(rclone.chamadas) == 1


def test_falha_na_copia_do_reativado_mantem_pendente(raiz, monkeypatch):
    _, _, exclusoes = _preparar_reativacao(raiz)
    monkeypatch.setattr(drive_pdfs, "_rclone", _Rclone(raiz, falhar=True))
    assert drive_pdfs.copiar_reativados(raiz, "gdrive:X", exclusoes) == 1
    assert suspensos.reativados_pendentes(raiz) == [A]


def test_suspenso_de_novo_antes_da_copia_nao_recebe(raiz, monkeypatch):
    _, _, exclusoes = _preparar_reativacao(raiz)
    suspensos.gravar(raiz, [A])
    rclone = _Rclone(raiz)
    monkeypatch.setattr(drive_pdfs, "_rclone", rclone)
    assert drive_pdfs.copiar_reativados(raiz, "gdrive:X", exclusoes) == 0
    assert not rclone.chamadas and suspensos.reativados_pendentes(raiz) == [A]


def test_reativacao_respeita_exclusoes_dos_planos(raiz, monkeypatch):
    antigo, _, exclusoes = _preparar_reativacao(raiz)
    rel = antigo.relative_to(raiz).as_posix()
    exclusoes.write_text(exclusoes.read_text() + f"/{rel}\n")
    rclone = _Rclone(raiz)
    monkeypatch.setattr(drive_pdfs, "_rclone", rclone)
    drive_pdfs.copiar_reativados(raiz, "gdrive:X", exclusoes)
    assert rel not in rclone.chamadas[0][1]


def test_drive_sh_tem_o_passo_de_reativados_sob_a_mesma_trava():
    texto = (Path(__file__).resolve().parents[2] / "servidor" / "drive.sh").read_text(encoding="utf-8")
    linha = next(x for x in texto.splitlines() if "--reativados" in x)
    # B9-02: antes da cópia periódica e com "-" (a falha de um não impede o outro); depois das exclusões que ele lê
    assert linha.startswith("ExecStartPre=-/usr/bin/flock -w 60 /home/lotivisse/xml/arquivos/_diagnostico/publicacao-drive.lock")
    assert texto.index("--exclusoes-copia") < texto.index("--reativados") < texto.index("--max-age 35d")


# ------------------------------------------------------------------------------------- robô
def test_robo_mantem_a_lista_anterior_se_o_banco_falhar(raiz):
    import robo_xml

    class Portal:
        def __init__(self):
            self.resposta = [A]

        def situacao_escritorios(self):
            if isinstance(self.resposta, Exception):
                raise self.resposta
            return self.resposta, [B]
    robo = robo_xml.Robo.__new__(robo_xml.Robo)
    robo.cfg, robo.portal = {"pastas": {"destino": str(raiz)}}, Portal()
    robo._gravar_suspensos()
    antes = (raiz / "_diagnostico" / suspensos.LISTA).read_bytes()
    robo.portal.resposta = RuntimeError("banco fora")
    robo._gravar_suspensos()
    assert (raiz / "_diagnostico" / suspensos.LISTA).read_bytes() == antes


def _banco(monkeypatch, paginas):
    """Cada item: (linhas, total no Content-Range)."""
    import robo_xml
    pedidos, fila = [], list(paginas)

    class R:
        status_code, text = 200, ""

        def __init__(self, linhas, total):
            self.linhas, self.headers = linhas, {"Content-Range": f"0-0/{total}"}

        def json(self): return self.linhas
    monkeypatch.setattr(robo_xml.requests, "request",
                        lambda metodo, url, **kw: pedidos.append((metodo, url, kw)) or R(*fila.pop(0)))
    return robo_xml.Portal("https://banco.invalid", "chave-ficticia"), pedidos


def test_portal_separa_suspensos_e_ativos_lendo_todas_as_paginas(monkeypatch):
    portal, pedidos = _banco(monkeypatch, [([{"id": A, "ativo": False}], 2), ([{"id": B, "ativo": True}], 2)])
    assert portal.situacao_escritorios() == ([A], [B])
    assert all(url.endswith("/rest/v1/organizacoes") for _, url, _ in pedidos)
    assert [kw["params"]["offset"] for _, _, kw in pedidos] == ["0", "1"]
    assert pedidos[0][2]["headers"]["Prefer"] == "count=exact" and pedidos[0][2]["params"]["order"] == "id"


@pytest.mark.parametrize("paginas", [
    [([{"id": A, "ativo": False}], 2), ([], 2)],                              # acabou antes do total
    [([{"id": A, "ativo": False}], 2), ([{"id": A, "ativo": False}], 2)],     # linha repetida, uma ficou de fora
    [([{"id": A, "ativo": False}], "*")],                                     # sem total
    [({"message": "erro"}, 1)],                                               # não é lista
    [([{"id": A, "ativo": None}], 1)],                                        # situação desconhecida
])
def test_lista_incompleta_do_banco_nao_vale(monkeypatch, paginas):
    portal, _ = _banco(monkeypatch, paginas)
    with pytest.raises(RuntimeError):
        portal.situacao_escritorios()


def test_escritorio_excluido_do_banco_continua_fora_da_copia_e_so_o_ativo_e_reativado(raiz):
    suspensos.gravar(raiz, [A, B], agora=AGORA)
    assert suspensos.gravar(raiz, [], agora=AGORA, ativos=[B]) == [B]
    assert suspensos.suspensos_para_copia(raiz, agora=AGORA) == [A]
    assert suspensos.reativados_pendentes(raiz) == [B]


# ------------------------------------------------------------------- C-3: motivo da recusa na entrega
def test_entrega_suspensa_registra_o_motivo_sem_apagar_o_pedido(raiz):
    import uuid

    import entrega_drive
    entrega = entrega_drive.EntregaDrive(raiz, "gdrive:X")
    tarefa = {"id": str(uuid.uuid4()), "tentativa_id": str(uuid.uuid4())}
    entrega.registrar(tarefa, {"detalhes": {}}, {})
    consultas = []
    entrega.processar(lambda t, campos: False, motivo=lambda t: consultas.append(t) or "escritorio_inativo")
    assert (entrega.suspensas / f"{tarefa['tentativa_id']}.json").is_file(), "pedido guardado para retomar"
    linha = json.loads((entrega.fila / "recusas.jsonl").read_text().splitlines()[-1])
    assert (linha["tarefa"], linha["tentativa"], linha["motivo"]) == (tarefa["id"], tarefa["tentativa_id"], "escritorio_inativo")
    assert consultas == [{"id": tarefa["id"], "tentativa_id": tarefa["tentativa_id"]}]


def test_motivo_indisponivel_nao_impede_a_suspensao(raiz):
    import uuid

    import entrega_drive
    entrega = entrega_drive.EntregaDrive(raiz, "gdrive:X")
    tarefa = {"id": str(uuid.uuid4()), "tentativa_id": str(uuid.uuid4())}
    entrega.registrar(tarefa, {"detalhes": {}}, {})
    entrega.processar(lambda t, campos: False, motivo=lambda t: (_ for _ in ()).throw(RuntimeError("404")))
    assert (entrega.suspensas / f"{tarefa['tentativa_id']}.json").is_file()


def test_robo_grava_a_lista_antes_de_iniciar_qualquer_fila(monkeypatch, tmp_path):
    """27-3 (B9-05/S9): a lista sai do banco na partida, antes do primeiro ciclo de qualquer fila ou da entrega."""
    import robo_xml
    eventos = []

    class Fio:
        def __init__(self, *a, name=None, **k):
            self.nome = name

        def start(self):
            eventos.append(("fio", self.nome))
    monkeypatch.setattr(robo_xml.threading, "Thread", Fio)
    robo = robo_xml.Robo.__new__(robo_xml.Robo)
    robo.nome, robo.parar, robo.entrega_drive = "teste", True, object()
    robo.cfg = {"pastas": {"destino": str(tmp_path)},
                "portal": {"filas": ["nfse"], "monitor_nfe": True, "monitor_nfce": True, "intervalo_segundos": 0}}

    class Portal:
        url = "https://banco.invalid"
        pegar_lote_nfse = pegar_monitor = pegar_nfce = None
    robo.portal = Portal()
    robo._gravar_suspensos = lambda: eventos.append("lista")
    try:
        robo.rodar()
    except Exception:
        pass  # o que vem depois do laço não interessa aqui
    assert eventos and eventos[0] == "lista" and len(eventos) > 1, eventos


def test_gravacao_da_lista_e_atomica(raiz, monkeypatch):
    """27-2 (B9-05/S10): uma queda na troca do arquivo mantém a lista anterior inteira e não deixa temporário."""
    suspensos.gravar(raiz, [A], agora=AGORA)
    lista = raiz / "_diagnostico" / suspensos.LISTA
    antes = lista.read_bytes()
    original = Path.replace

    def falhar(self, alvo):
        if Path(alvo).name == suspensos.LISTA:
            raise OSError("queda no meio da troca")
        return original(self, alvo)
    monkeypatch.setattr(Path, "replace", falhar)
    with pytest.raises(OSError):
        suspensos.gravar(raiz, [A, B], agora=AGORA)
    monkeypatch.setattr(Path, "replace", original)
    assert lista.read_bytes() == antes
    assert suspensos.ler(lista)["suspensos"] == [A]
    assert not [p for p in lista.parent.iterdir() if p.name.startswith(".v2-")]


# ---------------------------------------------------------------- início da retenção desconhecido (B, rodada 5)
def _desde(raiz):
    return suspensos._ler_mapa(raiz / "_diagnostico" / suspensos.DESDE, "desde")


def test_build_anterior_sem_inicio_registrado_reativa_sem_janela(raiz):
    """Ressalva do B: lista de um build anterior com A, sem o registro do início; o robô reinicia (lista regravada)
    e A é reativado. A data da lista é a da última partida, não o início: a cópia roda sem janela."""
    agora = datetime.now(timezone.utc)
    (raiz / "_diagnostico").mkdir(exist_ok=True)
    suspensos.gravar_json_atomico(raiz / "_diagnostico" / suspensos.LISTA,
                                  {"gerado_em": (agora - timedelta(days=70)).isoformat(), "suspensos": [A]})
    suspensos.gravar(raiz, [A], agora=agora - timedelta(days=1))  # reinício do robô novo
    assert _desde(raiz) == {A: suspensos.DESCONHECIDO}
    assert suspensos.gravar(raiz, [], agora=agora) == [A]
    assert suspensos.janela_do_reativado(raiz, A, agora=agora) is None


def test_registro_do_inicio_ilegivel_nao_vira_agora(raiz):
    agora = datetime.now(timezone.utc)
    suspensos.gravar(raiz, [], agora=agora - timedelta(days=80))
    suspensos.gravar(raiz, [A], agora=agora - timedelta(days=70))
    (raiz / "_diagnostico" / suspensos.DESDE).write_text("{quebrado", encoding="utf-8")
    suspensos.gravar(raiz, [A, B], agora=agora - timedelta(days=1))
    assert _desde(raiz) == {A: suspensos.DESCONHECIDO, B: (agora - timedelta(days=1)).isoformat()}


def test_lista_anterior_ilegivel_ou_ausente_com_ultima_valida_deixa_desconhecido(raiz):
    agora = datetime.now(timezone.utc)
    diag = raiz / "_diagnostico"
    diag.mkdir(exist_ok=True)
    (diag / suspensos.LISTA).write_text("{quebrado", encoding="utf-8")
    suspensos.gravar(raiz, [A], agora=agora)
    assert _desde(raiz) == {A: suspensos.DESCONHECIDO}
    (diag / suspensos.LISTA).unlink()
    (diag / suspensos.DESDE).unlink()
    suspensos.gravar_json_atomico(diag / suspensos.ULTIMA_VALIDA, {"gerado_em": agora.isoformat(), "suspensos": [A]})
    suspensos.gravar(raiz, [A], agora=agora)
    assert _desde(raiz) == {A: suspensos.DESCONHECIDO}


def test_primeira_lista_desta_versao_marca_o_inicio_da_retencao(raiz):
    """Antes da primeira lista nada era retido (a cópia periódica entregava): a retenção começa agora."""
    agora = datetime.now(timezone.utc)
    suspensos.gravar(raiz, [A], agora=agora)
    assert _desde(raiz) == {A: agora.isoformat()}


def test_inicio_desconhecido_prevalece_ao_ressuspender(raiz):
    agora = datetime.now(timezone.utc)
    diag = raiz / "_diagnostico"
    diag.mkdir(exist_ok=True)
    suspensos.gravar_json_atomico(diag / suspensos.LISTA, {"gerado_em": agora.isoformat(), "suspensos": [A]})
    suspensos.gravar(raiz, [A], agora=agora - timedelta(days=9))       # build anterior: desconhecido
    suspensos.gravar(raiz, [], agora=agora - timedelta(days=8))        # reativado, cópia ainda não rodou
    suspensos.gravar(raiz, [A], agora=agora - timedelta(days=5))       # suspenso de novo: início conhecido
    suspensos.gravar(raiz, [], agora=agora)                            # reativado de novo
    assert suspensos.janela_do_reativado(raiz, A, agora=agora) is None
