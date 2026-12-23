"""Spec 03: o mínimo da API do Google Drive para a pasta do escritório, sempre por identificador.

O rclone trabalha por caminho e, em arquivo único, `--immutable` não impede sobrescrever. Aqui o identificador é reservado
antes de criar, e repetir depois de uma queda não cria outro arquivo. Usa a autorização que o rclone já guarda (drive.file,
só o que o próprio robô criou): sem conta nem permissão nova."""
from __future__ import annotations

import io
import json
import subprocess
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

import requests

PASTA = "application/vnd.google-apps.folder"
CAMPOS = "id,name,md5Checksum,trashed,parents"
LIMITE_DO_ENVIO = 600  # segundos. Menor que os 15 minutos da reserva do publicador no banco


class DriveIndisponivel(OSError):
    """O Drive não respondeu ou recusou o pedido. Nada é presumido: a passada seguinte pergunta de novo."""


class _Corpo(io.BytesIO):
    """O limite do requests vale por leitura do soquete; este vale para o envio inteiro."""

    def __init__(self, dados: bytes):
        super().__init__(dados)
        self._fim = time.monotonic() + LIMITE_DO_ENVIO

    def read(self, *a):
        if time.monotonic() > self._fim:
            raise DriveIndisponivel("O envio passou do limite de tempo.")
        return super().read(*a)


def _rclone(*args: str) -> str:
    try:
        return subprocess.run(["/usr/bin/rclone", *args], check=True, capture_output=True, encoding="utf-8", timeout=60).stdout
    except subprocess.SubprocessError as erro:  # a saída do rclone pode ter a autorização: não vai para o aviso
        raise DriveIndisponivel(f"rclone {args[0]}: {type(erro).__name__}") from None


class Drive:
    def __init__(self, remoto: str = "gdrive", base: str = "https://www.googleapis.com"):
        self._remoto, self._base = remoto, base.rstrip("/")
        self._token, self._vence = "", datetime.min.replace(tzinfo=timezone.utc)

    def _autorizacao(self) -> str:
        """O rclone renova e guarda a autorização; aqui só se lê a que está valendo."""
        for renovar in (False, True):
            if self._token and self._vence > datetime.now(timezone.utc) + timedelta(minutes=2):
                break
            if renovar:
                _rclone("about", f"{self._remoto}:")
            try:
                guardada = json.loads(json.loads(_rclone("config", "dump"))[self._remoto]["token"])
                self._token, self._vence = guardada["access_token"], datetime.fromisoformat(guardada["expiry"])
            except (KeyError, TypeError, ValueError):
                raise DriveIndisponivel("A autorização do Drive não foi encontrada no rclone.") from None
        return f"Bearer {self._token}"

    def _pedir(self, metodo: str, url: str, aceita: tuple[int, ...] = (), **kw) -> requests.Response:
        """`aceita`: códigos de erro que têm significado para quem chamou."""
        try:
            r = requests.request(metodo, url, timeout=(10, 120), allow_redirects=False, **kw)
        except requests.RequestException as erro:
            raise DriveIndisponivel(f"{metodo}: {type(erro).__name__}") from erro
        if r.status_code >= 300 and r.status_code not in aceita:
            raise DriveIndisponivel(f"{metodo}: o Drive respondeu {r.status_code}.")
        return r

    def _api(self, metodo: str, caminho: str, aceita: tuple[int, ...] = (), **kw) -> requests.Response:
        cabecalhos = {"Authorization": self._autorizacao(), **kw.pop("headers", {})}
        return self._pedir(metodo, f"{self._base}{caminho}", aceita, headers=cabecalhos, **kw)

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

    def criar(self, id_: str, nome: str, pasta: str, dados: bytes) -> bool:
        """Falso: o identificador já foi usado."""
        return self._enviar("POST", "/upload/drive/v3/files", dados, {"id": id_, "name": nome, "parents": [pasta]})

    def atualizar(self, id_: str, dados: bytes) -> None:
        self._enviar("PATCH", f"/upload/drive/v3/files/{id_}", dados, {})

    def _enviar(self, metodo: str, caminho: str, dados: bytes, campos: dict) -> bool:
        # Em duas etapas: o arquivo só muda no Drive quando o último byte chega
        r = self._api(metodo, caminho, (409,), params={"uploadType": "resumable"}, json=campos,
                      headers={"X-Upload-Content-Length": str(len(dados))})
        if r.status_code == 409:
            return False
        destino = r.headers.get("Location", "")
        if urlsplit(destino)[:2] != urlsplit(self._base)[:2]:
            raise DriveIndisponivel("O Drive indicou um endereço de envio inesperado.")
        return self._pedir("PUT", destino, (409,), data=_Corpo(dados) if dados else b"").status_code != 409

    def lixeira(self, id_: str) -> None:
        self._api("PATCH", f"/drive/v3/files/{id_}", json={"trashed": True})
