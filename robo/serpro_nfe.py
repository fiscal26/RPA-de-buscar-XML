"""API Consulta NF-e do Serpro, direto no gateway do Serpro (sem intermediário).

O escritório contrata na Loja Serpro e recebe um Consumer Key e um Consumer Secret (Área do Cliente, "Gerir Chaves
de Acesso"). Com eles o robô pede um token (válido por cerca de 1 hora) e consulta a NF-e (modelo 55) pela chave.
A resposta é JSON no leiaute da NF-e, com os campos autorizados no contrato; não é o XML assinado.

As credenciais ficam na configuração do robô (ou em variáveis de ambiente no teste local), nunca no código nem no chat.
Os endereços seguem o padrão do gateway do Serpro; se o contrato indicar outro, passe-o em `base`.
"""
from __future__ import annotations

import base64
import re
import time

GATEWAY = "https://gateway.apiserpro.serpro.gov.br"
CAMINHO = "/consulta-nfe-df/api/v1/nfe/"
CAMINHO_DEMONSTRACAO = "/consulta-nfe-df-trial/api/v1/nfe/"
FOLGA_TOKEN = 60  # renova o token um minuto antes de vencer

_MENSAGENS = {
    400: ("o Serpro recusou a chave de acesso; confira os 44 dígitos", False),
    403: ("o contrato do Serpro não libera a Consulta NF-e para estas credenciais; confira na Área do Cliente", False),
    429: ("o Serpro avisou que o limite de consultas foi atingido; o robô tenta de novo mais tarde", True),
}


class ErroSerpro(Exception):
    def __init__(self, mensagem: str, temporario: bool = False):
        super().__init__(mensagem)
        self.temporario = temporario


class ClienteSerpro:
    def __init__(self, consumer_key: str, consumer_secret: str, http=None, agora=time.time,
                 base: str = GATEWAY, demonstracao: bool = False):
        if not (consumer_key or "").strip() or not (consumer_secret or "").strip():
            raise ValueError("faltam o Consumer Key e o Consumer Secret do Serpro")
        if http is None:
            import requests
            http = requests
        self._basic = base64.b64encode(f"{consumer_key.strip()}:{consumer_secret.strip()}".encode()).decode()
        self.http, self.agora, self.base = http, agora, base.rstrip("/")
        self.caminho = CAMINHO_DEMONSTRACAO if demonstracao else CAMINHO
        self._token, self._vence = "", 0.0

    def _novo_token(self) -> str:
        r = self.http.post(f"{self.base}/token", timeout=60, data={"grant_type": "client_credentials"},
                           headers={"Authorization": f"Basic {self._basic}",
                                    "Content-Type": "application/x-www-form-urlencoded"})
        if r.status_code in (400, 401, 403):
            raise ErroSerpro("o Serpro recusou o Consumer Key/Consumer Secret; copie de novo na Área do Cliente")
        if r.status_code != 200:
            raise ErroSerpro(f"o Serpro não entregou o token ({r.status_code}); tente de novo em alguns minutos",
                             temporario=True)
        dados = r.json()
        self._token = dados.get("access_token") or ""
        if not self._token:
            raise ErroSerpro("o Serpro respondeu sem token de acesso", temporario=True)
        self._vence = self.agora() + int(dados.get("expires_in") or 3000) - FOLGA_TOKEN
        return self._token

    def _token_valido(self) -> str:
        return self._token if self._token and self.agora() < self._vence else self._novo_token()

    def nota(self, chave: str) -> dict | None:
        """Os dados da NF-e (JSON), ou None se o Serpro não tem a nota (404)."""
        if not re.fullmatch(r"\d{44}", chave or ""):
            raise ValueError("a chave de acesso precisa de 44 dígitos")
        for tentativa in range(2):
            token = self._token_valido() if tentativa == 0 else self._novo_token()
            r = self.http.get(f"{self.base}{self.caminho}{chave}", timeout=90,
                              headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
            if r.status_code == 401 and tentativa == 0:
                continue  # token vencido antes da hora: pede outro uma vez
            break
        if r.status_code == 200:
            return r.json()
        if r.status_code == 404:
            return None
        if r.status_code in _MENSAGENS:
            texto, temporario = _MENSAGENS[r.status_code]
            raise ErroSerpro(texto, temporario=temporario)
        if r.status_code == 401:
            raise ErroSerpro("o Serpro recusou o token mesmo renovado; confira o contrato da Consulta NF-e")
        if r.status_code >= 500:
            raise ErroSerpro(f"o Serpro está fora do ar agora ({r.status_code}); tente de novo em alguns minutos",
                             temporario=True)
        raise ErroSerpro(f"o Serpro respondeu {r.status_code} sem explicação")


def _procurar(dados, nome: str):
    if isinstance(dados, dict):
        for k, v in dados.items():
            if k == nome:
                return v
            achado = _procurar(v, nome)
            if achado is not None:
                return achado
    elif isinstance(dados, list):
        for v in dados:
            achado = _procurar(v, nome)
            if achado is not None:
                return achado
    return None


def resumir(dados: dict, chave: str) -> dict:
    """O que pode ir para a tela: se a chave confere, a situação, quantos itens e os campos de primeiro nível."""
    ch = str(_procurar(dados, "chNFe") or "")
    ident = str(_procurar(dados, "Id") or "")
    itens = _procurar(dados, "det")
    return {"chave_confere": chave in (ch, ident.removeprefix("NFe")),
            "situacao": str(_procurar(dados, "cStat") or ""),
            "itens": len(itens) if isinstance(itens, list) else (1 if itens else 0),
            "campos": sorted(dados)[:10] if isinstance(dados, dict) else []}
