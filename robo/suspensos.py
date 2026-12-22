"""PO-78-27: escritório suspenso não recebe nada novo no Drive, por nenhum caminho; ao reativar, o que ficou na VPS segue.

O robô grava em <raiz>/_diagnostico a lista de escritórios suspensos (lida do banco na partida e a cada ciclo) e
registra quem foi reativado. A cópia periódica (drive_pdfs.py, timer do systemd) exclui a pasta v2 dos suspensos e,
para os reativados, faz uma cópia única sem a janela de 35 dias. Nada é apagado: os arquivos continuam na VPS.

Latência máxima entre a suspensão e o fim das cópias periódicas (C-01b 27-2): com o robô ligado, até ele refazer a lista
(30 s); com o robô parado, a validade da lista (3 min; depois nada é copiado para ninguém). A cópia já em curso termina. O caminho por tarefa é bloqueado pelo banco na hora (migração 20261218100000).
"""
from __future__ import annotations

import json
import logging
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from armazenamento import PASTA_CONTEXTOS, ArmazenamentoOcupado, arquivo_validado, criar_subpasta_validada, \
    gravar_json_atomico, normalizar_id_contexto, trava_exclusiva

log = logging.getLogger("robo_xml")

LISTA = "escritorios-suspensos.json"
ULTIMA_VALIDA = "drive-suspensos-ultima-valida.json"  # cópia guardada pela cópia periódica
REATIVADOS = "drive-reativados.json"
DESDE = "drive-suspensos-desde.json"  # quando cada escritório entrou na lista (janela da cópia ao reativar)
JANELA_DIAS = 35  # a mesma do --max-age da cópia periódica (servidor/drive.sh)
DESCONHECIDO = "desconhecido"  # início da suspensão não observado: cópia do reativado sem janela
VALIDADE_MINUTOS = 3  # o robô regrava a lista a cada 30 s; vencida, a cópia não roda (PO-78-28, S1)
ADIANTADO_MINUTOS = 1  # tolerância para o relógio
EXCLUSOES_COPIA = "drive-exclusoes.txt"  # o --exclude-from da cópia periódica (servidor/drive.sh)
TRAVA_REGISTRO = "drive-suspensos.lock"  # robô (gravar) e timer (concluir) são processos diferentes (K-01)
ESPERA_TRAVA_SEGUNDOS = 60


class ListaSuspensosInvalida(ValueError):
    pass


def _diagnostico(raiz: Path) -> Path:
    return criar_subpasta_validada(Path(raiz).resolve(), "_diagnostico")


@contextmanager
def _trava_do_registro(diag: Path, espera: float = None):
    """K-01 (kit da PO, 21/12): o ler-alterar-gravar dos registros (lista, início da retenção e reativados) é feito
    sob uma trava de arquivo entre processos. Sem ela, a conclusão de um reativado no timer apagava o reativado que o
    robô acabara de registrar. Trechos curtos (sem cópia nem rede); a trava da publicação não serve, porque o robô
    não a segura e a cópia a mantém presa."""
    limite = time.monotonic() + (ESPERA_TRAVA_SEGUNDOS if espera is None else espera)
    while True:
        trava = trava_exclusiva(diag / TRAVA_REGISTRO)
        try:
            trava.__enter__()
        except ArmazenamentoOcupado:
            if time.monotonic() >= limite:
                raise
            time.sleep(0.05)
            continue
        break
    try:
        yield
    finally:
        trava.__exit__(None, None, None)


def _validar(dados) -> dict:
    if not isinstance(dados, dict) or not isinstance(dados.get("suspensos"), list) \
            or not isinstance(dados.get("gerado_em"), str):
        raise ListaSuspensosInvalida("Lista de escritórios suspensos sem o formato esperado.")
    try:
        datetime.fromisoformat(dados["gerado_em"])
        suspensos = sorted({normalizar_id_contexto(x) for x in dados["suspensos"]})
    except (TypeError, ValueError) as erro:
        raise ListaSuspensosInvalida(str(erro)) from erro
    return {"gerado_em": dados["gerado_em"], "suspensos": suspensos}


def ler(caminho: Path) -> dict | None:
    """None se o arquivo não existe; ListaSuspensosInvalida se existe e não se lê (nunca vira lista vazia)."""
    try:
        texto = caminho.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except OSError as erro:
        raise ListaSuspensosInvalida(f"Lista de suspensos ilegível: {erro}") from erro
    try:
        return _validar(json.loads(texto))
    except json.JSONDecodeError as erro:
        raise ListaSuspensosInvalida(f"Lista de suspensos corrompida: {erro}") from erro


def gravar(raiz: str | Path, suspensos: list[str], agora: datetime | None = None,
           ativos: list[str] | None = None) -> list[str]:
    """Grava a lista (atômica, com data e hora). Devolve os escritórios reativados desde a lista anterior, que ficam
    registrados para a cópia única sem a janela de idade. Uma lista anterior ilegível não inventa reativações.

    `ativos` são os escritórios que o banco mostra liberados: só eles contam como reativados. Quem estava suspenso e
    sumiu do banco (escritório excluído) continua na lista, e o que ficou retido não vai ao Drive (C13-P2-01)."""
    diag = _diagnostico(Path(raiz))
    with _trava_do_registro(diag):
        return _gravar(diag, suspensos, agora, ativos)


def _gravar(diag: Path, suspensos: list[str], agora: datetime | None, ativos: list[str] | None) -> list[str]:
    caminho = arquivo_validado(diag, LISTA)
    novos = sorted({normalizar_id_contexto(x) for x in suspensos})
    lista_ilegivel = False
    try:
        anterior = ler(caminho)
    except ListaSuspensosInvalida as erro:
        log.warning("Lista anterior de escritórios suspensos ilegível; nenhuma reativação deduzida: %s", erro)
        anterior, lista_ilegivel = None, True
    if anterior and ativos is not None:
        liberados = {normalizar_id_contexto(x) for x in ativos}
        novos = sorted(set(novos) | (set(anterior["suspensos"]) - liberados))
    reativados = sorted(set(anterior["suspensos"]) - set(novos)) if anterior else []
    momento = (agora or datetime.now(timezone.utc)).isoformat()
    desde = _ler_mapa(arquivo_validado(diag, DESDE), "desde")
    if reativados:
        registro = arquivo_validado(diag, REATIVADOS)
        try:
            dados = json.loads(registro.read_text(encoding="utf-8"))
            pendentes = set(dados.get("reativados", []))
            desde_pendentes = dict(dados.get("desde") or {})
        except FileNotFoundError:
            pendentes, desde_pendentes = set(), {}
        except (OSError, ValueError, AttributeError) as erro:
            log.warning("Registro de reativados ilegível; recriado: %s", erro)
            pendentes, desde_pendentes = set(), {}
        for org in reativados:  # suspenso de novo e reativado antes da cópia: vale o início mais antigo
            desde_pendentes[org] = _mais_antigo(desde.get(org) or DESCONHECIDO, desde_pendentes.get(org))
        gravar_json_atomico(registro, {"reativados": sorted(pendentes | set(reativados)), "desde": desde_pendentes})
        log.info("Escritório(s) reativado(s): %s. Os arquivos guardados na VPS seguem para o Drive.", ", ".join(reativados))
    # O que importa é quando a RETENÇÃO começou (o Drive deixou de receber o escritório), não quando a suspensão foi
    # feita no portal. Ela começa quando o escritório entra na lista. O início é conhecido em dois casos: lista anterior
    # válida sem o escritório (entrou agora) ou primeira lista desta versão (nenhuma lista nem última válida: até aqui
    # nada era retido). Nos demais (já estava na lista anterior sem início registrado, por build anterior ou registro
    # ilegível; lista anterior ilegível; lista ausente com última válida guardada), fica DESCONHECIDO e a cópia do
    # reativado roda sem janela: o lado seguro (B, rodada 5). A data da lista não serve: é regravada a cada partida.
    primeira_lista = anterior is None and not lista_ilegivel and not arquivo_validado(diag, ULTIMA_VALIDA).exists()
    observado = primeira_lista or (anterior is not None)
    novo_desde = {org: desde.get(org) or (momento if observado and (anterior is None or org not in anterior["suspensos"])
                                          else DESCONHECIDO)
                  for org in novos}
    if novo_desde != desde:
        gravar_json_atomico(arquivo_validado(diag, DESDE), {"desde": novo_desde})
    gravar_json_atomico(caminho, {"gerado_em": momento, "suspensos": novos})
    return reativados


def _conferir_validade(lista: dict, agora: datetime) -> None:
    gerado = datetime.fromisoformat(lista["gerado_em"])
    if gerado.tzinfo is None:  # B9-06: o robô grava em UTC; sem fuso (edição manual), lê como UTC
        gerado = gerado.replace(tzinfo=timezone.utc)
    minutos = (agora - gerado).total_seconds() / 60
    if not -ADIANTADO_MINUTOS <= minutos <= VALIDADE_MINUTOS:
        raise ListaSuspensosInvalida(f"Lista de escritórios suspensos fora da validade ({lista['gerado_em']}): o robô "
                                     "está parado ou o banco não responde. Nada vai ao Drive até a lista ser refeita.")


def suspensos_para_copia(raiz: str | Path, agora: datetime | None = None) -> list[str] | None:
    """Lista que a cópia ao Drive deve respeitar. Só vale a que o robô acabou de ler do banco (PO-78-28: sem uma decisão
    atual, uma suspensão feita com o robô parado não seria vista e o escritório continuaria recebendo):
    - lista válida e dentro da validade: usada e guardada como a última válida;
    - lista ilegível ou ausente: a última válida, também só dentro da validade;
    - sem nenhuma dentro da validade: ListaSuspensosInvalida (não copia nada; os arquivos ficam na VPS);
    - nenhuma lista jamais gravada: None (primeira implantação: copia normalmente, com aviso)."""
    diag = _diagnostico(Path(raiz))
    agora = agora or datetime.now(timezone.utc)
    ultima = arquivo_validado(diag, ULTIMA_VALIDA)
    try:
        atual = ler(arquivo_validado(diag, LISTA))
    except ListaSuspensosInvalida as erro:
        reserva = ler(ultima)
        if reserva is None:
            raise
        _conferir_validade(reserva, agora)
        log.warning("Lista de suspensos ilegível; usando a última válida (%s): %s", reserva["gerado_em"], erro)
        return reserva["suspensos"]
    if atual is None:
        reserva = ler(ultima)
        if reserva is None:
            log.warning("Lista de escritórios suspensos ainda não gravada pelo robô (primeira implantação): "
                        "a cópia segue sem exclusão por suspensão.")
            return None
        _conferir_validade(reserva, agora)
        log.warning("Lista de escritórios suspensos ausente; usando a última válida (%s).", reserva["gerado_em"])
        return reserva["suspensos"]
    _conferir_validade(atual, agora)
    gravar_json_atomico(ultima, atual)
    return atual["suspensos"]


def exclusoes(suspensos: list[str] | None) -> list[str]:
    """Filtros do rclone (ancorados na raiz) para a pasta v2 de cada escritório suspenso."""
    return [f"/{PASTA_CONTEXTOS}/portal/org_{org}*/**\n" for org in sorted(suspensos or [])]


def e_exclusao_de_suspensao(linha: str) -> bool:
    """A linha é uma das geradas por `exclusoes` (pasta inteira de um escritório), e não a de um plano."""
    prefixo, sufixo = f"/{PASTA_CONTEXTOS}/portal/org_", "*/**"
    if not (linha.startswith(prefixo) and linha.endswith(sufixo)):
        return False
    try:
        normalizar_id_contexto(linha[len(prefixo):-len(sufixo)])
    except ValueError:
        return False
    return True


def _mais_antigo(*valores: str | None) -> str:
    """Início mais antigo entre os registrados; DESCONHECIDO vence (não se sabe quanto antes começou)."""
    presentes = [v for v in valores if v]
    if DESCONHECIDO in presentes:
        return DESCONHECIDO
    return min(presentes, key=datetime.fromisoformat)


def _ler_mapa(caminho: Path, chave: str) -> dict[str, str]:
    try:
        dados = json.loads(caminho.read_text(encoding="utf-8")).get(chave) or {}
        return {normalizar_id_contexto(org): str(quando) for org, quando in dados.items()
                if quando == DESCONHECIDO or datetime.fromisoformat(str(quando)).tzinfo is not None}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, TypeError, AttributeError) as erro:
        log.warning("Registro %s ilegível; ignorado: %s", caminho.name, erro)
        return {}


def janela_do_reativado(raiz: str | Path, org: str, agora: datetime | None = None) -> int | None:
    """Idade máxima, em segundos, do que a cópia única do reativado leva ao Drive (C10-P2-02): o que mudou a partir de
    JANELA_DIAS antes da suspensão. Antes disso a cópia periódica já tinha entregado, e o que o escritório retirou do
    Drive depois não volta. None se a data da suspensão não for conhecida (cópia sem janela, com aviso)."""
    registro = arquivo_validado(_diagnostico(Path(raiz)), REATIVADOS)
    inicio = _ler_mapa(registro, "desde").get(normalizar_id_contexto(org))
    if inicio is None or inicio == DESCONHECIDO:
        return None
    decorrido = (agora or datetime.now(timezone.utc)) - datetime.fromisoformat(inicio)
    return int(max(decorrido.total_seconds(), 0)) + JANELA_DIAS * 86400


def reativados_pendentes(raiz: str | Path) -> list[str]:
    try:
        dados = json.loads(arquivo_validado(_diagnostico(Path(raiz)), REATIVADOS).read_text(encoding="utf-8"))
        return sorted({normalizar_id_contexto(x) for x in dados.get("reativados", [])})
    except FileNotFoundError:
        return []


def concluir_reativado(raiz: str | Path, org: str) -> None:
    diag = _diagnostico(Path(raiz))
    with _trava_do_registro(diag):
        registro = arquivo_validado(diag, REATIVADOS)
        restantes = [x for x in reativados_pendentes(raiz) if x != normalizar_id_contexto(org)]
        desde = {k: v for k, v in _ler_mapa(registro, "desde").items() if k in restantes}
        gravar_json_atomico(registro, {"reativados": restantes, "desde": desde})


def confirmar_efetivas(raiz: str | Path, pendentes: list[str]) -> list[str]:
    """PO-78-28: dos escritórios em "Suspensão em processamento", os que já têm a suspensão valendo para tudo.

    Só confirma com a trava da publicação livre (nenhuma cópia ao Drive em curso: a que já tinha começado termina
    antes) e regrava, sob essa trava, o arquivo de exclusões que a próxima cópia periódica lê (o do passo anterior da
    unidade pode ter sido preparado antes da lista nova). Daí em diante todo passo do timer, que toma a mesma trava,
    exclui o escritório. Com a trava ocupada, devolve [] e a confirmação fica para o próximo sinal de vida."""
    import drive_pdfs
    import entrega_drive
    raiz = Path(raiz).resolve()
    diag = _diagnostico(raiz)
    try:
        with entrega_drive.trava_publicacao(raiz, espera=0):
            atuais = set(suspensos_para_copia(raiz) or [])
            efetivas = sorted({normalizar_id_contexto(o) for o in pendentes} & atuais)
            if efetivas:
                drive_pdfs.escrever_exclusoes_copia(raiz, arquivo_validado(diag, EXCLUSOES_COPIA))
            return efetivas
    except entrega_drive.PublicacaoOcupada:
        return []
