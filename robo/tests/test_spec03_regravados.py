"""Spec 03, B3-01: o arquivo que o robô regrava no mesmo caminho (lote e planilha da NFS-e, MEI, NF-e recebida que ganha
protocolo, monitores) precisa chegar ao Drive atualizado. Regressão do 9f05332: com --immutable na cópia periódica, o
lote com a nota cancelada ficava no Drive para sempre.

A unidade de servidor/drive.sh roda linha a linha, com rclone local de verdade; as gravações são as funções do robô com
cliente simulado; o resultado é lido dos arquivos do destino. O que o escritório alterou, apagou ou criou não é tocado."""
import json
import re
import subprocess
from datetime import timedelta
from pathlib import Path

import armazenamento
import drive_regravados
import nfe
import nfse
import suspensos
from armazenamento import ContextoArmazenamento, PASTA_CONTEXTOS
from test_nfse import CLIENTE, DONO, PortalFalso, cliente, evento_xml, nota_xml
from test_spec01_po_78_30 import (A, B, _agora, _envelhecer, _lista, _nota, amb, certificado, pytestmark)  # noqa: F401

C1, C2 = (f"2507507{i:043d}" for i in (1, 2))
COMP = "2026-09"


def _envelhecer_tudo(raiz: Path):
    for arq in (raiz / PASTA_CONTEXTOS).rglob("*"):
        if arq.is_file():
            _envelhecer(arq)


def _nfse(amb, org, *docs):
    ctx = ContextoArmazenamento("portal", org, "nfse_nacional", "cnpj", DONO, "Lotivisse", "7", "Esc")
    r = nfse.baixar_competencia(cliente(PortalFalso([(i, *d) for i, d in enumerate(docs, 1)])), ctx, COMP, amb.raiz, pdf=False)
    _envelhecer_tudo(amb.raiz)
    return r.lotes[0].relative_to(amb.raiz), r.relatorio.relative_to(amb.raiz)


N1 = ("NFSE", C1, nota_xml(C1, "1", DONO, CLIENTE, "Cliente", 1000.0, iss=50.0))
N2 = ("NFSE", C2, nota_xml(C2, "2", DONO, CLIENTE, "Cliente", 500.0))
CANCELA_1 = ("EVENTO", C1, evento_xml(C1))


def _codigos(amb):
    amb.saidas.clear()
    return {(d, ignora): c for d, ignora, c in amb.unidade() if c}


def _pronto(amb, *orgs):
    for org in orgs:
        amb.banco.org(org, True)
    _lista(amb.raiz, [], timedelta(seconds=20), ativos=list(orgs))


def test_lote_da_nfse_com_nota_cancelada_e_atualizado_no_drive(amb):
    _pronto(amb, B)
    lote, planilha = _nfse(amb, B, N1)
    assert not _codigos(amb)
    assert (amb.destino / lote).read_bytes() == (amb.raiz / lote).read_bytes()
    _nfse(amb, B, N1, N2, CANCELA_1)
    assert not _codigos(amb), amb.saidas
    for rel in (lote, planilha):
        assert (amb.destino / rel).read_bytes() == (amb.raiz / rel).read_bytes(), rel.name
    assert C2.encode() in (amb.destino / lote).read_bytes()
    assert C1.encode() not in (amb.destino / lote).read_bytes(), "a nota cancelada continua no lote do Drive"


def test_varias_regravacoes_entre_dois_ciclos_ainda_reconhecem_a_versao_do_drive(amb):
    _pronto(amb, B)
    lote, _ = _nfse(amb, B, N1)
    _codigos(amb)
    _nfse(amb, B, N1, N2)
    _nfse(amb, B, N1, N2, CANCELA_1)
    assert not _codigos(amb), amb.saidas
    assert (amb.destino / lote).read_bytes() == (amb.raiz / lote).read_bytes()


def test_recebida_que_ganha_protocolo_troca_xml_e_danfe(amb, monkeypatch):
    from nfe_exemplo import contexto_recebidas, proc_nfe
    monkeypatch.setattr(nfe, "danfe", lambda xml: b"%PDF-" + (b"COM" if b"<nProt>" in xml else b"SEM"))
    ctx = contexto_recebidas()
    _pronto(amb, ctx.contexto_id)
    completo = proc_nfe(1, valor=100.0)
    corpo = re.search(rb"<NFe[ >].*?</NFe>", completo, re.S).group(0)
    rel = nfe.salvar_nota(amb.raiz, ctx, nfe.ler_nota(corpo), corpo).relative_to(amb.raiz)
    _envelhecer_tudo(amb.raiz)
    _codigos(amb)
    nfe.salvar_nota(amb.raiz, ctx, nfe.ler_nota(completo), completo)
    _envelhecer_tudo(amb.raiz)
    assert not _codigos(amb), amb.saidas
    assert (amb.destino / rel).read_bytes() == completo
    assert (amb.destino / rel.with_suffix(".pdf")).read_bytes() == b"%PDF-COM"


def test_arquivo_alterado_pelo_escritorio_nao_e_sobrescrito(amb):
    _pronto(amb, B)
    lote, _ = _nfse(amb, B, N1)
    _codigos(amb)
    (amb.destino / lote).write_bytes(b"anotado pelo escritorio")
    _nfse(amb, B, N1, N2)
    _codigos(amb)
    assert (amb.destino / lote).read_bytes() == b"anotado pelo escritorio"
    assert "escritório" in "".join(amb.saidas) and lote.name in "".join(amb.saidas), "o conflito precisa aparecer no log"


def test_original_que_nao_foi_regravado_pelo_robo_continua_imutavel(amb):
    """Troca de bytes que não passou pela gravação do robô (disco danificado, cópia manual) não sai para o Drive."""
    _pronto(amb, B)
    rel = _nota(amb.raiz, B, "1.xml")
    _codigos(amb)
    enviado = (amb.destino / rel).read_bytes()
    (amb.raiz / rel).write_bytes(b"corrompido")
    _envelhecer(amb.raiz / rel)
    _codigos(amb)
    assert (amb.destino / rel).read_bytes() == enviado


def test_suspenso_nao_recebe_a_atualizacao_e_recebe_ao_ser_reativado(amb):
    _pronto(amb, A, B)
    lotes = {org: _nfse(amb, org, N1)[0] for org in (A, B)}
    _codigos(amb)
    antigo = (amb.destino / lotes[A]).read_bytes()
    amb.banco.org(A, False)
    for org in (A, B):
        _nfse(amb, org, N1, N2)
    _codigos(amb)
    assert (amb.destino / lotes[A]).read_bytes() == antigo
    assert (amb.destino / lotes[B]).read_bytes() == (amb.raiz / lotes[B]).read_bytes()
    amb.banco.org(A, True)
    _codigos(amb)
    assert (amb.destino / lotes[A]).read_bytes() == (amb.raiz / lotes[A]).read_bytes()


def test_banco_fora_e_lista_vencida_nada_e_atualizado(amb):
    _pronto(amb, B)
    lote, _ = _nfse(amb, B, N1)
    _codigos(amb)
    antigo = (amb.destino / lote).read_bytes()
    amb.banco.modo = "erro"
    for nome in (suspensos.LISTA, suspensos.ULTIMA_VALIDA):  # o robô parou há um dia
        arq = amb.raiz / "_diagnostico" / nome
        velha = json.loads(arq.read_text(encoding="utf-8")) | {"gerado_em": (_agora() - timedelta(days=1)).isoformat()}
        arq.write_text(json.dumps(velha), encoding="utf-8")
    _nfse(amb, B, N1, N2)
    _codigos(amb)
    assert (amb.destino / lote).read_bytes() == antigo


def test_interrupcao_na_atualizacao_e_retomada_no_ciclo_seguinte(amb, monkeypatch):
    _pronto(amb, B)
    lote, _ = _nfse(amb, B, N1)
    _codigos(amb)
    _nfse(amb, B, N1, N2)
    antigo, real = (amb.destino / lote).read_bytes(), drive_regravados._rclone

    def cai_ao_copiar(*args):
        if args[0] == "copy":
            raise subprocess.CalledProcessError(1, "rclone")
        return real(*args)
    monkeypatch.setattr(drive_regravados, "_rclone", cai_ao_copiar)
    exclusoes = amb.raiz / "_diagnostico" / suspensos.EXCLUSOES_COPIA
    assert drive_regravados.atualizar(amb.raiz, str(amb.destino), exclusoes) == 1
    assert (amb.destino / lote).read_bytes() == antigo
    assert not _codigos(amb), amb.saidas
    assert (amb.destino / lote).read_bytes() == (amb.raiz / lote).read_bytes()


def test_escritorio_reativado_depois_de_45_dias_recebe_a_versao_regravada(amb):
    """A cópia única do reativado recusa arquivo diferente e se dá por concluída: a versão nova vem desta rotina."""
    _pronto(amb, B)
    lote, _ = _nfse(amb, B, N1)
    _codigos(amb)
    _nfse(amb, B, N1, N2)
    for arq in (amb.raiz / PASTA_CONTEXTOS).rglob("*"):
        if arq.is_file():
            _envelhecer(arq, dias=45)
    _codigos(amb)
    assert (amb.destino / lote).read_bytes() == (amb.raiz / lote).read_bytes()


def test_arquivo_apagado_pelo_escritorio_nao_e_recriado_por_esta_rotina(amb):
    _pronto(amb, B)
    lote, _ = _nfse(amb, B, N1)
    _codigos(amb)
    (amb.destino / lote).unlink()
    _nfse(amb, B, N1, N2)
    exclusoes = amb.raiz / "_diagnostico" / suspensos.EXCLUSOES_COPIA
    assert drive_regravados.atualizar(amb.raiz, str(amb.destino), exclusoes) == 0
    assert not (amb.destino / lote).exists()


def test_controle_interno_nao_vai_para_a_pasta_do_escritorio(amb):
    """empresa.json (identificadores internos) e o JSON do MEI são controles do robô, regravados fora do registro."""
    _pronto(amb, B)
    _nfse(amb, B, N1)
    mei = next((amb.raiz / PASTA_CONTEXTOS / "portal").glob("*/*/*")) / "Dossiê MEI"
    mei.mkdir()
    for nome in ("Faturamento MEI 2026.json", "Faturamento MEI 2026.xlsx"):
        (mei / nome).write_bytes(b"{}")
    _envelhecer_tudo(amb.raiz)
    _codigos(amb)
    nomes = {p.name for p in amb.destino.rglob("*") if p.is_file()}
    assert "Faturamento MEI 2026.xlsx" in nomes
    assert not {n for n in nomes if n.endswith(".json")}


def test_registro_so_guarda_o_que_mudou_e_fica_fora_do_drive(amb):
    _pronto(amb, B)
    lote, _ = _nfse(amb, B, N1)
    _nfse(amb, B, N1, N2)  # o XML da primeira nota é regravado igual e não entra no registro
    registros = list((amb.raiz / "_diagnostico" / armazenamento.PASTA_REGRAVADOS).glob("*.json"))
    assert len(registros) == 1
    caminhos = json.loads(registros[0].read_text(encoding="utf-8"))["arquivos"]
    assert lote.as_posix() in caminhos and not any(c.endswith(f"{C1}.xml") for c in caminhos)
    _codigos(amb)
    assert not any("_diagnostico" in p.parts for p in amb.destino.rglob("*"))


def test_registro_ilegivel_preserva_o_drive_e_nao_impede_a_gravacao(amb):
    _pronto(amb, B)
    lote, _ = _nfse(amb, B, N1)
    _codigos(amb)
    antigo = (amb.destino / lote).read_bytes()
    pasta = amb.raiz / "_diagnostico" / armazenamento.PASTA_REGRAVADOS
    pasta.mkdir(parents=True, exist_ok=True)
    _nfse(amb, B, N1, N2)
    next(pasta.glob("*.json")).write_text("{quebrado", encoding="utf-8")
    _codigos(amb)
    assert (amb.destino / lote).read_bytes() == antigo
    _nfse(amb, B, N1, N2, CANCELA_1)  # continua gravando
    assert C1.encode() not in (amb.raiz / lote).read_bytes()
