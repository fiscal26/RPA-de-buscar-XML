"""Spec 04 (E8): o resultado de cada cópia periódica ao Drive (servidor/drive.sh), para o sino e o e-mail da LotiVisse.
Uso, na unidade do systemd: copia_drive.py inicio|fim <arquivos> <registro do rclone>. O código de saída do rclone não basta: um arquivo
diferente no Drive e uma falha de espaço na mesma cópia devolvem só a última."""
import json
import os
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

from armazenamento import arquivo_validado, criar_subpasta_validada, gravar_json_atomico
from recusa_drive import motivo_da_recusa

ESTADO = "copia-drive/resultado.json"  # separado: os arquivos de _diagnostico/ decidem quem está suspenso
LIMITE_LIDO = 5_000_000  # bytes do fim do registro: um ciclo com milhares de recusas repete sempre as mesmas linhas
SEM_NOTICIA = timedelta(hours=1)  # rotina parada: quem avisa é a consulta ao banco (suspensos.situacao_do_envio)
_TENTATIVA = re.compile(r"ERROR : Attempt \d+/\d+ failed")
_DIFERENTE = "immutable file modified"
ORDEM = ("sem_autorizacao", "sem_espaco", "inesperada", "drive_fora")


def classificar(registro: str) -> tuple[str, int]:
    """(motivo, arquivos diferentes no Drive) de uma cópia que falhou. Vale a última tentativa: o que passou nela já foi resolvido."""
    linhas = registro.splitlines()
    cortes = [i for i, linha in enumerate(linhas) if _TENTATIVA.search(linha)]
    if len(cortes) > 1:
        linhas = linhas[cortes[-2] + 1:]
    falhas = [linha for linha in linhas if (" ERROR : " in linha or " Failed to " in linha or "CRITICAL" in linha) and not _TENTATIVA.search(linha)]
    diferentes = sum(_DIFERENTE in linha and " ERROR : " in linha for linha in falhas)
    motivos = {motivo_da_recusa(linha) for linha in falhas if _DIFERENTE not in linha and "Can't retry any of the errors" not in linha
               and " Failed to copy with " not in linha}
    return next((m for m in ORDEM if m in motivos), "copia_conflito" if diferentes else "copia_parada"), diferentes


def _arquivo(raiz: Path) -> Path:
    *pastas, nome = PurePosixPath(ESTADO).parts
    return arquivo_validado(criar_subpasta_validada(raiz, "_diagnostico", *pastas), nome)


def _ler(raiz: Path) -> dict:
    try:
        dados = json.loads(_arquivo(raiz).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return dados if isinstance(dados, dict) else {}


def _gravar(raiz: Path, dados: dict) -> None:
    gravar_json_atomico(_arquivo(raiz), dados)


def _tamanho(registro: Path) -> int:
    return registro.stat().st_size if registro.exists() else 0


def inicio(raiz: Path, registro: Path) -> None:
    _gravar(raiz, {**_ler(raiz), "registro_em": _tamanho(registro)})


def fim(raiz: Path, registro: Path, resultado: str) -> None:
    antes, agora = _ler(raiz), datetime.now(timezone.utc).isoformat()
    if resultado == "success":
        _gravar(raiz, {"em": agora})
        return
    tamanho = _tamanho(registro)
    comeco = antes.get("registro_em", tamanho)  # sem o começo não se sabe quais linhas são desta cópia
    comeco = max(0 if comeco > tamanho else comeco, tamanho - LIMITE_LIDO)  # o registro pode ter sido rodado no meio
    texto = ""
    if tamanho > comeco:
        with registro.open("rb") as f:
            f.seek(comeco)
            texto = f.read().decode("utf-8", "replace")
    codigo, diferentes = classificar(texto)
    desde = antes["desde"] if antes.get("codigo") == codigo and antes.get("desde") else agora
    _gravar(raiz, {"em": agora, "codigo": codigo, "desde": desde, "diferentes": diferentes})


def situacao(raiz: str | Path) -> dict | None:
    """Para o sinal de vida do robô: a falha aberta da cópia, ou nada."""
    d = _ler(Path(raiz))
    if not d.get("codigo") or datetime.now(timezone.utc) - datetime.fromisoformat(d["em"]) > SEM_NOTICIA:
        return None
    return {campo: d[campo] for campo in ("codigo", "desde", "diferentes")}


if __name__ == "__main__":
    fase, pasta, log_rclone = sys.argv[1:4]
    if fase == "inicio":
        inicio(Path(pasta), Path(log_rclone))
    else:
        fim(Path(pasta), Path(log_rclone), os.environ.get("SERVICE_RESULT", ""))  # só "success" é sucesso
