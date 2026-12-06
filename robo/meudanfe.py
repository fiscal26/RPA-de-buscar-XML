"""XML da NF-e (modelo 55) pela chave na API do Meu Danfe (https://meudanfe.com.br/api).

Serve para as notas que a empresa emitiu: o robô já sabe as chaves (descoberta pela numeração) e pede só as que
estão sem XML. O Meu Danfe busca a nota na Receita e a guarda na conta ("Minhas NFs"): cobra R$ 0,03 só na primeira
busca de cada chave; pedir de novo uma nota que já está na conta não é cobrado.

Percurso da API v2 (cabeçalho Api-Key):
- PUT  /v2/fd/add/{chave}     -> {"status": WAITING | SEARCHING | OK | NOT_FOUND | ERROR}; repete até sair de
  WAITING/SEARCHING. Regra do Meu Danfe: a mesma chave no máximo uma vez por segundo, senão a conta é bloqueada.
- GET  /v2/fd/get/xml/{chave} -> {"name", "type", "format", "data"}; data é o XML.

A API Key fica na configuração do robô (ou na variável MEUDANFE_API_KEY), nunca no código nem no chat.
"""
from __future__ import annotations

import base64
import binascii
import re
import time

from nfe_svrs_portal import Resultado, xml_valido
from nfeio import tem_assinatura

API = "https://api.meudanfe.com.br/v2"
INTERVALO_MINIMO = 1.0  # segundos entre dois pedidos da mesma chave (regra do Meu Danfe)
EM_ANDAMENTO = {"WAITING", "SEARCHING"}

_MENSAGENS = {
    400: ("o Meu Danfe recusou a chave de acesso (formato inválido); confira os 44 dígitos", False),
    401: ("o Meu Danfe recusou a API Key: confira se foi copiada inteira em API / Integração, na Área do Cliente", True),
    402: ("acabaram os créditos do Meu Danfe; adicione créditos na Área do Cliente e o robô continua na próxima rodada",
          True),
    403: ("a API Key do Meu Danfe foi substituída; copie a nova em API / Integração e troque na configuração do robô",
          True),
    404: ("o Meu Danfe ainda não liberou o XML desta nota; tente de novo na próxima rodada", False),
}


class ErroMeuDanfe(Exception):
    """`temporario`: vale tentar a mesma nota depois. `interromper`: o erro vale para todas as notas (API Key,
    créditos), então não adianta pedir as outras nesta rodada."""

    def __init__(self, mensagem: str, temporario: bool = False, interromper: bool = False):
        super().__init__(mensagem)
        self.temporario = temporario
        self.interromper = interromper


class ClienteMeuDanfe:
    def __init__(self, api_key: str, http=None, api: str = API, dormir=time.sleep, intervalo: float = 2.0,
                 max_consultas: int = 30, timeout: int = 60):
        if not (api_key or "").strip():
            raise ValueError("falta a API Key do Meu Danfe")
        if http is None:
            import requests
            http = requests.Session()
        self.api_key = api_key.strip()
        self.http = http
        self.api = api.rstrip("/")
        self.dormir = dormir
        self.intervalo = max(INTERVALO_MINIMO, float(intervalo))
        self.max_consultas = max(1, int(max_consultas))
        self.timeout = timeout

    def _pedir(self, metodo: str, caminho: str) -> dict:
        r = getattr(self.http, metodo)(f"{self.api}/{caminho}",
                                       headers={"Api-Key": self.api_key, "Accept": "application/json"},
                                       timeout=self.timeout)
        if r.status_code in _MENSAGENS:
            mensagem, interromper = _MENSAGENS[r.status_code]
            raise ErroMeuDanfe(mensagem, temporario=r.status_code == 404, interromper=interromper)
        if r.status_code == 429:
            raise ErroMeuDanfe("o Meu Danfe pediu para ir mais devagar; o robô continua na próxima rodada",
                               temporario=True, interromper=True)
        if r.status_code >= 500:
            raise ErroMeuDanfe(f"o Meu Danfe está fora do ar agora ({r.status_code}); tente de novo em alguns minutos",
                               temporario=True)
        if r.status_code != 200:
            raise ErroMeuDanfe(f"o Meu Danfe respondeu {r.status_code} sem explicação")
        try:
            dados = r.json()
        except ValueError:
            raise ErroMeuDanfe("o Meu Danfe deu uma resposta inesperada (não é JSON)") from None
        if not isinstance(dados, dict):
            raise ErroMeuDanfe("o Meu Danfe deu uma resposta inesperada")
        return dados

    def xml(self, chave: str) -> bytes | None:
        """O XML da nota, ou None se a Receita não tem a nota (NOT_FOUND)."""
        if not re.fullmatch(r"\d{44}", chave or ""):
            raise ValueError("a chave de acesso precisa de 44 dígitos")
        status = ""
        for consulta in range(1, self.max_consultas + 1):
            status = str(self._pedir("put", f"fd/add/{chave}").get("status") or "")
            if status not in EM_ANDAMENTO:
                break
            if consulta == self.max_consultas:
                raise ErroMeuDanfe(f"o Meu Danfe ainda buscava a nota na Receita depois de {consulta} consultas; "
                                   "ela fica para a próxima rodada", temporario=True)
            self.dormir(self.intervalo)
        if status == "NOT_FOUND":
            return None
        if status == "ERROR":
            raise ErroMeuDanfe("a busca do Meu Danfe na Receita falhou; a nota fica para a próxima rodada",
                               temporario=True)
        if status != "OK":
            raise ErroMeuDanfe(f"o Meu Danfe deu uma resposta inesperada (situação {status or 'vazia'})")
        self.dormir(self.intervalo)
        return _conteudo(self._pedir("get", f"fd/get/xml/{chave}"))


def _conteudo(dados: dict) -> bytes:
    texto = str(dados.get("data") or "").strip()
    if not texto:
        raise ErroMeuDanfe("o Meu Danfe deu uma resposta inesperada (download sem o XML)", temporario=True)
    if texto.startswith("<"):
        return texto.encode("utf-8")
    try:
        return base64.b64decode(texto, validate=True)
    except (binascii.Error, ValueError):
        raise ErroMeuDanfe("o Meu Danfe deu uma resposta inesperada (o download não é um XML)") from None


def baixar(cliente: ClienteMeuDanfe, chave: str) -> Resultado:
    """O XML autorizado e assinado da chave, ou o motivo de não ter vindo. Erros que valem para todas as notas
    (API Key, créditos) sobem como ErroMeuDanfe para a rodada parar de pedir."""
    try:
        conteudo = cliente.xml(chave)
    except ErroMeuDanfe as e:
        if e.interromper:
            raise
        return Resultado(problema=str(e))
    if conteudo is None:
        return Resultado(problema="o Meu Danfe não encontrou a nota na Receita")
    problema = xml_valido(conteudo, chave)
    if not problema and not tem_assinatura(conteudo):
        problema = "o XML do Meu Danfe veio sem a assinatura digital do emitente"
    if problema:
        return Resultado(problema=problema.replace("o XML baixado", "o XML do Meu Danfe"))
    return Resultado(xml=conteudo)
