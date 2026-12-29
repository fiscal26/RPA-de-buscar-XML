"""Spec 03: o mínimo da API do Google Drive para a pasta do escritório, sempre por identificador.

O rclone trabalha por caminho e, em arquivo único, `--immutable` não impede sobrescrever. Aqui o identificador é reservado
antes de criar, e repetir depois de uma queda não cria outro arquivo. Usa a autorização que o rclone já guarda (drive.file,
só o que o próprio robô criou): sem conta nem permissão nova."""
from __future__ import annotations

import io
import json
import random
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import requests

PASTA = "application/vnd.google-apps.folder"
CAMPOS = "id,name,md5Checksum,trashed,parents"
LIMITE_DO_ENVIO = 600  # segundos, com as repetições. Menor que os 15 minutos da reserva do publicador no banco
ESPERAS = (1, 2, 4, 8, 16)  # segundos entre as repetições, quando o Drive pede calma ou não responde
_CALMA = {"rateLimitExceeded", "userRateLimitExceeded"}
# espaço, ou o limite de itens da conta, da pasta ou do drive compartilhado
_SEM_ESPACO = re.compile(r"storageQuotaExceeded|storage quota has been exceeded|(?:FileLimit|ItemCreationLimit|NonRootLimit)Exceeded")
_SEM_AUTORIZACAO = re.compile(r"invalid_grant|empty token found|expired or revoked|Invalid Credentials|authError|insufficient\w*Permissions"
                              r"|invalid_client|unauthorized_client|deleted_client|accessNotConfigured"
                              r"|didn't find section in config file")


def motivo_da_recusa(texto: str) -> str:
    """O que a resposta do Drive, ou o que o rclone escreveu, pede de quem cuida: espaço, renovar o acesso ou só esperar. O texto não sai daqui."""
    if "no space left on device" in texto:  # é o disco do servidor
        return "inesperada"
    return "sem_espaco" if _SEM_ESPACO.search(texto) else "sem_autorizacao" if _SEM_AUTORIZACAO.search(texto) else "drive_fora"


class DriveIndisponivel(OSError):
    """O Drive não respondeu ou recusou o pedido. Nada é presumido: a passada seguinte pergunta de novo."""

    def __init__(self, mensagem: str, codigo: str = "drive_fora"):
        super().__init__(mensagem)
        self.codigo = codigo


class DriveOcupado(DriveIndisponivel):
    """Pediu calma, falhou por dentro ou a rede caiu: vale repetir."""


class _Corpo(io.BytesIO):
    """O limite do requests vale por leitura do soquete; este vale para o envio inteiro."""

    def __init__(self, dados: bytes, prazo: float):
        super().__init__(dados)
        self._prazo = prazo

    def read(self, *a):
        if time.monotonic() > self._prazo:
            raise DriveIndisponivel("O envio passou do limite de tempo.")
        return super().read(*a)


def _rclone(*args: str) -> str:
    try:
        return subprocess.run(["/usr/bin/rclone", *args], check=True, capture_output=True, encoding="utf-8", timeout=30).stdout
    except subprocess.SubprocessError as erro:  # a saída do rclone pode ter a autorização: não vai para o aviso
        raise DriveIndisponivel(f"rclone {args[0]}: {type(erro).__name__}", motivo_da_recusa(str(erro.stderr or ""))) from None


class Drive:
    def __init__(self, remoto: str = "gdrive", base: str = "https://www.googleapis.com"):
        self._remoto, self._base = remoto, base.rstrip("/")
        self._token, self._vence = "", datetime.min.replace(tzinfo=timezone.utc)

    def _autorizacao(self) -> str:
        """O rclone renova e guarda a autorização, a 10 segundos do fim; aqui só se lê a que está valendo."""
        for renovar in (False, True):
            if self._token and self._vence > datetime.now(timezone.utc) + timedelta(seconds=10):
                break
            if renovar:
                _rclone("about", f"{self._remoto}:")
            try:
                guardada = json.loads(json.loads(_rclone("config", "dump"))[self._remoto]["token"])
                self._token, self._vence = guardada["access_token"], datetime.fromisoformat(guardada["expiry"])
            except (KeyError, TypeError, ValueError):
                raise DriveIndisponivel("A autorização do Drive não foi encontrada no rclone.", "sem_autorizacao") from None
        return f"Bearer {self._token}"

    def _pedir(self, metodo: str, url: str, aceita: tuple[int, ...] = (), **kw) -> requests.Response:
        """`aceita`: códigos de erro que têm significado para quem chamou."""
        try:
            r = requests.request(metodo, url, timeout=(10, 60), allow_redirects=False, **kw)
        except requests.RequestException as erro:  # sem encadear: o endereço de envio já autoriza a gravação
            raise DriveOcupado(f"{metodo}: {type(erro).__name__}") from None
        if r.status_code >= 300 and r.status_code not in aceita:
            motivos = self._motivos(r) if r.status_code == 403 else set()
            ocupado = r.status_code == 429 or r.status_code >= 500 or motivos & _CALMA
            raise (DriveOcupado if ocupado else DriveIndisponivel)(f"{metodo}: o Drive respondeu {r.status_code}.", motivo_da_recusa(" ".join(motivos)))
        return r

    @staticmethod
    def _motivos(r: requests.Response) -> set[str]:
        try:
            return {e.get("reason", "") for e in r.json()["error"]["errors"]}
        except (AttributeError, KeyError, TypeError, ValueError):
            return set()

    @staticmethod
    def _insistir(acao, prazo: float = float("inf")):
        """Repete enquanto o Drive estiver ocupado. Todo pedido daqui pode ser repetido: quem cria leva o identificador."""
        for espera in (*ESPERAS, None):
            try:
                return acao()
            except DriveOcupado:
                espera = espera and espera * random.uniform(1, 1.5)
                if espera is None or time.monotonic() + espera > prazo:
                    raise
                time.sleep(espera)

    def _api(self, metodo: str, caminho: str, aceita: tuple[int, ...] = (), **kw) -> requests.Response:
        return self._insistir(lambda: self._autorizado(metodo, caminho, aceita, **kw))

    def _autorizado(self, metodo: str, caminho: str, aceita: tuple[int, ...], headers: dict | None = None, **kw) -> requests.Response:
        for vez in range(2):
            r = self._pedir(metodo, f"{self._base}{caminho}", (*aceita, 401),
                            headers={"Authorization": self._autorizacao(), **(headers or {})}, **kw)
            if r.status_code != 401:
                return r
            self._token = ""  # o rclone pode ter renovado antes da hora: lê de novo, uma vez
        raise DriveIndisponivel(f"{metodo}: o Drive recusou a autorização.", "sem_autorizacao")

    def novos_ids(self, quantos: int) -> list[str]:
        ids: list[str] = []
        while len(ids) < quantos:
            ids += self._api("GET", "/drive/v3/files/generateIds",
                             params={"count": min(quantos - len(ids), 1000), "space": "drive"}).json()["ids"]
        return ids

    def ver(self, id_: str) -> dict | None:
        """{nome, md5, lixeira, pais}. Nulo: não existe, ou o robô não o enxerga."""
        r = self._api("GET", f"/drive/v3/files/{id_}", (404,), params={"fields": CAMPOS})
        return None if r.status_code == 404 else self._visto(r.json())

    @staticmethod
    def _visto(f: dict) -> dict:
        return {"id": f["id"], "nome": f["name"], "md5": f.get("md5Checksum", ""), "lixeira": f.get("trashed", False),
                "pais": f.get("parents", [])}

    def listar(self, pasta: str, nome: str = "", so_pastas: bool = False) -> list[dict]:
        """O que está na pasta, fora da lixeira."""
        def texto(v: str) -> str:
            return "'" + v.replace("\\", "\\\\").replace("'", "\\'") + "'"
        busca = f"{texto(pasta)} in parents and trashed=false" + (f" and name={texto(nome)}" if nome else "")
        busca += f" and mimeType='{PASTA}'" if so_pastas else ""
        achados, pagina = [], ""
        while True:
            r = self._api("GET", "/drive/v3/files", params={"q": busca, "fields": f"nextPageToken,files({CAMPOS})", "pageSize": 1000,
                                                              **({"pageToken": pagina} if pagina else {})}).json()
            achados += map(self._visto, r["files"])
            if not (pagina := r.get("nextPageToken", "")):
                return achados

    def baixar(self, id_: str) -> bytes | None:
        r = self._api("GET", f"/drive/v3/files/{id_}", (404,), params={"alt": "media"})
        return None if r.status_code == 404 else r.content

    def criar_pasta(self, id_: str, nome: str, pai: str) -> bool:
        """Falso: o identificador já foi usado."""
        return self._api("POST", "/drive/v3/files", (409,), json={"id": id_, "name": nome, "parents": [pai], "mimeType": PASTA}).status_code != 409

    def criar(self, id_: str, nome: str, pasta: str, dados: bytes) -> dict | None:
        """O arquivo como ficou, igual a `ver`. Nulo: o identificador já foi usado."""
        return self._enviar("POST", "/upload/drive/v3/files", dados, {"id": id_, "name": nome, "parents": [pasta]})

    def atualizar(self, id_: str, dados: bytes) -> dict | None:
        return self._enviar("PATCH", f"/upload/drive/v3/files/{id_}", dados, {})

    def _enviar(self, metodo: str, caminho: str, dados: bytes, campos: dict) -> dict | None:
        prazo = time.monotonic() + LIMITE_DO_ENVIO
        return self._insistir(lambda: self._enviar_uma_vez(metodo, caminho, dados, campos, prazo), prazo)

    def _enviar_uma_vez(self, metodo: str, caminho: str, dados: bytes, campos: dict, prazo: float) -> dict | None:
        # Em duas etapas: o arquivo só muda no Drive quando o último byte chega
        r = self._autorizado(metodo, caminho, (409,), params={"uploadType": "resumable", "fields": CAMPOS}, json=campos,
                             headers={"X-Upload-Content-Length": str(len(dados))})
        if r.status_code == 409:
            return None
        destino = r.headers.get("Location", "")
        if urlsplit(destino)[:2] != urlsplit(self._base)[:2]:
            raise DriveIndisponivel("O Drive indicou um endereço de envio inesperado.")
        r = self._pedir("PUT", destino, (409,), data=_Corpo(dados, prazo) if dados else b"")
        return None if r.status_code == 409 else self._visto(r.json())

    def lixeira(self, id_: str) -> None:
        self._api("PATCH", f"/drive/v3/files/{id_}", json={"trashed": True})
