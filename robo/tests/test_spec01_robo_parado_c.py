"""Spec 01, rodada 2 (revisor C, 22/12/2026): refutação prévia do complemento "suspensão com o robô parado".

Os oráculos daqui não dependem de qual desenho for escolhido (consulta do timer ao banco, S1, ou validade da lista
gravada pelo robô): a unidade é executada a partir das próprias linhas de servidor/drive.sh, como o systemd faz com um
oneshot, e o banco é um emulador do PostgREST em memória. Dados fictícios, rclone com backend local, nenhuma rede real
(o endereço do banco no config.json de teste recusa a conexão)."""
from __future__ import annotations

import json
import os
import re
import shlex
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

import drive_pdfs
import suspensos
from test_spec01_suspensos import A, B, _arquivo_do_escritorio

REPO = Path(__file__).resolve().parents[2]
DRIVE_SH = REPO / "servidor" / "drive.sh"
rclone_real = pytest.mark.skipif(not Path("/usr/bin/rclone").is_file(), reason="rclone indisponível")


@pytest.fixture(autouse=True)
def config_vazia(tmp_path, monkeypatch):
    config = tmp_path / "rclone.conf"
    config.touch()
    monkeypatch.setenv("RCLONE_CONFIG", str(config))


# ------------------------------------------------------------------------- a unidade do timer, linha por linha
def _linhas_da_unidade() -> list[tuple[str, str]]:
    texto = DRIVE_SH.read_text(encoding="utf-8")
    inicio = texto.index("[Service]")
    unidade = texto[inicio:texto.index("\nEOF", inicio)].replace("\\\n", " ")
    linhas = []
    for linha in unidade.splitlines():
        diretiva, _, comando = linha.partition("=")
        if diretiva in ("ExecStartPre", "ExecStart", "ExecStopPost"):
            linhas.append((diretiva, comando))
    return linhas


def _rodar_unidade(raiz: Path, destino: Path, casa: Path) -> list[tuple[str, int]]:
    """Executa os ExecStartPre e o ExecStart em ordem; o primeiro que falha sem '-' encerra a sequência e a unidade
    falha; o ExecStopPost roda nos dois casos (systemd.service(5)). Os caminhos da VPS viram pastas do teste e o
    destino gdrive: vira uma pasta local. Qualquer passo novo (consulta ao banco, por exemplo) roda como está escrito."""
    trocas = [('"gdrive:${PASTA_DRIVE}"', shlex.quote(str(destino))), ("gdrive:${PASTA_DRIVE}", shlex.quote(str(destino))),
              ("/home/lotivisse/xml/arquivos", str(raiz)), ("/home/lotivisse/xml/app", str(REPO)),
              ("/home/lotivisse/xml/", f"{casa}/")]
    resultado, falhou = [], False
    for diretiva, comando in _linhas_da_unidade():
        if diretiva != "ExecStopPost" and falhou:
            continue
        ignora = comando.startswith("-")
        for de, para in trocas:
            comando = comando.replace(de, para)
        argv = shlex.split(comando.lstrip("-"))
        assert "${" not in " ".join(argv), f"variável sem valor no teste: {argv}"
        codigo = subprocess.run(argv, capture_output=True, text=True, timeout=120,
                                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}).returncode
        resultado.append((diretiva, codigo))
        if diretiva != "ExecStopPost" and codigo and not ignora:
            falhou = True
    return resultado


def _casa(tmp_path: Path) -> Path:
    """O /home/lotivisse/xml do teste: config.json com um banco que recusa a conexão e uma chave fictícia."""
    casa = tmp_path / "casa"
    casa.mkdir()
    (casa / "config.json").write_text(json.dumps({"portal": {
        "supabase_url": "http://127.0.0.1:9", "chave_service_role": "chave-ficticia-de-teste"}}), encoding="utf-8")
    return casa


@rclone_real
def test_c13_robo_parado_e_banco_fora_do_alcance_nada_novo_sai(tmp_path):
    raiz, destino = tmp_path / "raiz", tmp_path / "drive"
    raiz.mkdir()
    destino.mkdir()
    suspensos.gravar(raiz, [], agora=datetime.now(timezone.utc) - timedelta(minutes=15))  # último sinal do robô
    lista = (raiz / "_diagnostico" / suspensos.LISTA).read_bytes()
    # a PO suspende A no portal; o robô está parado e não regrava a lista
    novo = _arquivo_do_escritorio(raiz, A, "novo.xml", dias=1)
    passos = _rodar_unidade(raiz, destino, _casa(tmp_path))
    assert ("ExecStopPost", 0) in passos, f"o passo final precisa terminar bem mesmo com a unidade falhando: {passos}"
    assert not (destino / novo.relative_to(raiz)).exists(), f"arquivo novo do suspenso enviado: {passos}"
    assert (raiz / "_diagnostico" / suspensos.LISTA).read_bytes() == lista, "lista anterior regravada sem o banco"


# ---------------------------------------------------------------------------------- emulador do PostgREST
class _PostgREST:
    """Só o que o robô usa de /rest/v1/organizacoes: filtros is./eq./in., select, order, limit/offset, Range,
    Prefer: count=exact e o limite de linhas por resposta (max_rows, 1000 no Supabase)."""

    def __init__(self, linhas: list[dict], max_rows: int = 1000):
        self.linhas, self.max_rows, self.pedidos = linhas, max_rows, []

    def __call__(self, metodo, url, headers=None, params=None, json=None, timeout=None, **_):
        self.pedidos.append((metodo, url, dict(params or {}), dict(headers or {})))
        partes = urlsplit(url)
        if metodo == "POST" and partes.path == "/rest/v1/rpc/xml_confirmar_suspensoes":
            return _Resposta(len((json or {}).get("p_orgs") or []))
        assert metodo == "GET" and partes.path == "/rest/v1/organizacoes", (metodo, url)
        filtros = {k: v[0] for k, v in parse_qs(partes.query).items()}
        filtros.update({k: str(v) for k, v in (params or {}).items()})
        linhas = list(self.linhas)
        for campo, regra in filtros.items():
            if campo in ("select", "order", "limit", "offset"):
                continue
            op, _, valor = regra.partition(".")
            if op == "is":
                alvo = {"true": True, "false": False, "null": None}[valor]
                linhas = [x for x in linhas if x.get(campo) is alvo]
            elif op == "eq":
                linhas = [x for x in linhas if str(x.get(campo)).lower() == valor.lower()]
            elif op == "in":
                aceitos = {v.strip().strip('"') for v in valor.strip("()").split(",")}
                linhas = [x for x in linhas if str(x.get(campo)) in aceitos]
            else:
                raise AssertionError(f"filtro sem emulação: {campo}={regra}")
        if "order" in filtros:
            linhas.sort(key=lambda x: str(x.get(filtros["order"].split(".")[0])))
        total = len(linhas)
        inicio, fim = int(filtros.get("offset", 0)), None
        if "limit" in filtros:
            fim = inicio + int(filtros["limit"])
        faixa = (headers or {}).get("Range") or (headers or {}).get("range")
        if faixa:
            a, _, b = faixa.partition("-")
            inicio, fim = int(a), (int(b) + 1 if b else None)
        pagina = linhas[inicio:fim][: self.max_rows]
        colunas = filtros.get("select", "*")
        if colunas != "*":
            pagina = [{c: x.get(c) for c in colunas.split(",")} for x in pagina]
        contagem = "exact" in str((headers or {}).get("Prefer", ""))
        resposta = _Resposta(pagina)
        resposta.headers["Content-Range"] = (f"{inicio}-{inicio + len(pagina) - 1}" if pagina else "*") + \
            f"/{total if contagem else '*'}"
        return resposta


class _Resposta:
    status_code = 200

    def __init__(self, corpo):
        self.corpo, self.headers = corpo, {}
        self.text = __import__("json").dumps(corpo)

    def json(self):
        return self.corpo


def _robo(raiz: Path, banco: _PostgREST, monkeypatch):
    import robo_xml
    monkeypatch.setattr(robo_xml.requests, "request", banco)
    robo = robo_xml.Robo.__new__(robo_xml.Robo)
    robo.cfg = {"pastas": {"destino": str(raiz)}}
    robo.portal = robo_xml.Portal("https://banco.invalid", "chave-ficticia")
    return robo


def _copias_dos_reativados(raiz: Path, monkeypatch) -> list[str]:
    copiados = []

    def rclone_falso(*args):
        filtro = Path(args[args.index("--filter-from") + 1]).read_text(encoding="utf-8")
        copiados.extend(org for org in re.findall(r"org_([0-9a-f-]{36})", filtro))
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(drive_pdfs, "_rclone", rclone_falso)
    exclusoes = raiz / "_diagnostico" / suspensos.EXCLUSOES_COPIA
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    drive_pdfs.copiar_reativados(raiz, "remoto:", exclusoes)
    return copiados


def test_c13_escritorio_suspenso_e_excluido_nao_vira_reativado(tmp_path, monkeypatch):
    raiz = tmp_path / "raiz"
    raiz.mkdir()
    banco = _PostgREST([{"id": A, "ativo": False, "suspensao_efetiva_em": None},
                        {"id": B, "ativo": True, "suspensao_efetiva_em": None}])
    robo = _robo(raiz, banco, monkeypatch)
    robo._gravar_suspensos()
    _arquivo_do_escritorio(raiz, A, "retido.xml", dias=1)
    banco.linhas = [x for x in banco.linhas if x["id"] != A]  # excluirEscritorio: a linha sai do banco (cascata)
    robo._gravar_suspensos()
    assert _copias_dos_reativados(raiz, monkeypatch) == [], "escritório excluído recebeu a cópia de reativado"


def test_c13_lista_de_suspensos_truncada_pelo_postgrest_nao_libera_ninguem(tmp_path, monkeypatch):
    raiz = tmp_path / "raiz"
    raiz.mkdir()
    outros = [{"id": f"10000000-0000-4000-8000-{n:012x}", "ativo": False, "suspensao_efetiva_em": None}
              for n in range(1, 1001)]
    banco = _PostgREST([{"id": A, "ativo": False, "suspensao_efetiva_em": None}], max_rows=1000)
    robo = _robo(raiz, banco, monkeypatch)
    robo._gravar_suspensos()
    _arquivo_do_escritorio(raiz, A, "retido.xml", dias=1)
    banco.linhas = outros + banco.linhas  # mil outros suspensos depois: A passa a ser a linha 1001
    robo._gravar_suspensos()
    assert A not in suspensos.reativados_pendentes(raiz), "suspenso fora da primeira página tratado como reativado"
    assert _copias_dos_reativados(raiz, monkeypatch) == []


# ------------------------------------------------ rodada 5 (revisor C, 22/12/2026): correção em a636afa
def _linha(org, ativo):
    return {"id": org, "ativo": ativo, "suspensao_efetiva_em": None, "suspensa_em": None}


@pytest.mark.xfail(strict=True, reason="C14-P2-01: escritório reativado, com a cópia de reativado ainda pendente, e depois "
                   "excluído recebe no Drive o que ficou retido (a regra de C13-P2-01 só cobre quem ainda está na lista)")
def test_c14_reativado_pendente_e_depois_excluido_nao_recebe_o_retido(tmp_path, monkeypatch):
    raiz = tmp_path / "raiz"
    raiz.mkdir()
    banco = _PostgREST([_linha(A, False), _linha(B, True)])
    robo = _robo(raiz, banco, monkeypatch)
    robo._gravar_suspensos()
    _arquivo_do_escritorio(raiz, A, "retido.xml", dias=1)
    banco.linhas[0]["ativo"] = True  # liberado: fica pendente a cópia única do reativado
    robo._gravar_suspensos()
    assert suspensos.reativados_pendentes(raiz) == [A]
    banco.linhas = [x for x in banco.linhas if x["id"] != A]  # excluído antes de o timer copiar
    robo._gravar_suspensos()
    assert _copias_dos_reativados(raiz, monkeypatch) == [], "escritório excluído recebeu a cópia de reativado"


@pytest.mark.xfail(strict=True, reason="C14-P3-01: com a lista anterior ilegível, o escritório excluído enquanto suspenso "
                   "sai da lista e a cópia periódica deixa de excluí-lo (o retido dos últimos 35 dias vai ao Drive)")
def test_c14_lista_anterior_ilegivel_nao_tira_o_excluido_da_exclusao(tmp_path, monkeypatch):
    raiz = tmp_path / "raiz"
    raiz.mkdir()
    banco = _PostgREST([_linha(A, False), _linha(B, True)])
    robo = _robo(raiz, banco, monkeypatch)
    robo._gravar_suspensos()
    banco.linhas = [x for x in banco.linhas if x["id"] != A]
    robo._gravar_suspensos()  # A excluído: continua na lista (C13-P2-01)
    (raiz / "_diagnostico" / suspensos.LISTA).write_text("{corrompido", encoding="utf-8")
    robo._gravar_suspensos()
    assert A in suspensos.suspensos_para_copia(raiz)


class _PostgRESTMudando(_PostgREST):
    """Altera a tabela logo depois de servir a primeira página."""

    def __init__(self, linhas, mudar):
        super().__init__(linhas, max_rows=1000)
        self.mudar, self.paginas = mudar, 0

    def __call__(self, metodo, url, headers=None, params=None, **kw):
        resposta = super().__call__(metodo, url, headers=headers, params=params, **kw)
        if metodo == "GET" and (params or {}).get("select") == "id,ativo":
            self.paginas += 1
            if self.paginas == 1:
                self.mudar(self.linhas)
        return resposta


def _mil_e_um(suspenso_no_fim: str):
    linhas = [_linha(f"10000000-0000-4000-8000-{n:012x}", True) for n in range(1, 1001)]
    return linhas + [_linha(suspenso_no_fim, False)]  # order=id: o suspenso fica na segunda página


def test_c14_escritorio_excluido_entre_as_paginas_nao_reativa_nem_libera_o_suspenso(tmp_path, monkeypatch):
    """Refuta o ponto 3: excluir uma linha da primeira página entre as páginas desloca o suspenso para a primeira
    (já lida); a contagem fecha e a lista vem sem ele, mas quem já estava na lista continua fora da cópia."""
    raiz = tmp_path / "raiz"
    raiz.mkdir()
    z = "f0000000-0000-4000-8000-0000000000f1"
    banco = _PostgREST(_mil_e_um(z))
    robo = _robo(raiz, banco, monkeypatch)
    robo._gravar_suspensos()
    assert z in suspensos.suspensos_para_copia(raiz)
    mudando = _PostgRESTMudando(banco.linhas, lambda linhas: linhas.pop(3))
    robo = _robo(raiz, mudando, monkeypatch)
    robo._gravar_suspensos()
    assert mudando.paginas == 2
    assert z in suspensos.suspensos_para_copia(raiz) and suspensos.reativados_pendentes(raiz) == []


def test_c14_escritorio_criado_entre_as_paginas_recusa_a_lista(tmp_path, monkeypatch):
    raiz = tmp_path / "raiz"
    raiz.mkdir()
    z = "f0000000-0000-4000-8000-0000000000f1"
    banco = _PostgRESTMudando(_mil_e_um(z), lambda linhas: linhas.insert(0, _linha("00000000-0000-4000-8000-000000000001", True)))
    robo = _robo(raiz, banco, monkeypatch)
    robo._gravar_suspensos()
    assert not (raiz / "_diagnostico" / suspensos.LISTA).exists(), "lista com linha repetida e outra de fora foi gravada"


def test_c14_lista_que_vence_no_meio_dos_reativados_para_antes_da_proxima_copia(tmp_path, monkeypatch):
    raiz = tmp_path / "raiz"
    raiz.mkdir()
    suspensos.gravar(raiz, [A, B])
    suspensos.gravar(raiz, [])
    assert suspensos.reativados_pendentes(raiz) == [A, B]
    exclusoes = raiz / "_diagnostico" / suspensos.EXCLUSOES_COPIA
    drive_pdfs.escrever_exclusoes_copia(raiz, exclusoes)
    copiados = []

    def rclone_falso(*args):
        filtro = Path(args[args.index("--filter-from") + 1]).read_text(encoding="utf-8")
        copiados.append(A if f"org_{A}" in filtro else B)
        lista = raiz / "_diagnostico" / suspensos.LISTA  # a cópia de A durou mais que a validade; o robô parou
        dados = json.loads(lista.read_text(encoding="utf-8"))
        dados["gerado_em"] = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
        lista.write_text(json.dumps(dados), encoding="utf-8")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(drive_pdfs, "_rclone", rclone_falso)
    with pytest.raises(suspensos.ListaSuspensosInvalida):
        drive_pdfs.copiar_reativados(raiz, "remoto:", exclusoes)
    assert copiados == [A] and suspensos.reativados_pendentes(raiz) == [B]
