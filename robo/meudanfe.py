"""XML da NF-e (modelo 55) pela chave na API do Meu Danfe (https://meudanfe.com.br/api).

Serve para as notas que a empresa emitiu: o robô já sabe as chaves (descoberta pela numeração) e pede só as que
estão sem XML. O Meu Danfe busca a nota na Receita e a guarda na conta ("Minhas NFs"): cobra R$ 0,03 só na primeira
busca de cada chave; pedir de novo uma nota que já está na conta não é cobrado.

Percurso da API v2 (cabeçalho Api-Key):
- PUT  /v2/fd/add/{chave}     -> {"status": WAITING | SEARCHING | OK | NOT_FOUND | ERROR}; repete até sair de
  WAITING/SEARCHING. Regra do Meu Danfe: a mesma chave no máximo uma vez por segundo, senão a conta é bloqueada.
- GET  /v2/fd/get/xml/{chave} -> {"name", "type", "format", "data"}; data é o XML, remontado pelo Meu Danfe a partir
  da base do Serpro: traz a nota e o protocolo, mas não a assinatura digital do emitente.

A API Key fica na configuração do robô (ou na variável MEUDANFE_API_KEY), nunca no código nem no chat.
"""
from __future__ import annotations

import base64
import binascii
import re
import time
from dataclasses import dataclass

from nfe_svrs_portal import Resultado, xml_valido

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
        self.ultimo_download: dict = {}  # name, type e format do último download (sem o XML), para diagnóstico

    def _pedir(self, metodo: str, caminho: str) -> dict:
        if re.search(r"\s", self.api_key):  # a biblioteca recusaria, com a chave no texto do erro
            raise ErroMeuDanfe("a API Key do Meu Danfe tem espaço ou quebra de linha no meio; corrija no config.json", interromper=True)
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
        dados = self._pedir("get", f"fd/get/xml/{chave}")
        self.ultimo_download = {k: dados.get(k) for k in ("name", "type", "format")}
        return _conteudo(dados)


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


@dataclass
class Uso:
    """O que a rodada gastou no Meu Danfe, para o painel de saldos: XML baixados (R$ 0,03 cada, se a nota era nova
    na conta) e o aviso que vale para todas as notas (créditos, API Key)."""
    baixados: int = 0
    aviso: str | None = None


def baixar(cliente: ClienteMeuDanfe, chave: str, uso: Uso | None = None) -> Resultado:
    """O XML autorizado da chave, ou o motivo de não ter vindo. O Meu Danfe remonta o XML a partir da base do Serpro
    (protocolo antes da nota, sem a assinatura do emitente); a Dra. Marcella decidiu em 06/12/2026 aceitá-lo assim.
    Erros que valem para todas as notas (API Key, créditos) sobem como ErroMeuDanfe para a rodada parar de pedir."""
    try:
        conteudo = cliente.xml(chave)
    except ErroMeuDanfe as e:
        if e.interromper:
            if uso is not None:
                uso.aviso = str(e)
            raise
        return Resultado(problema=str(e))
    if conteudo is None:
        return Resultado(problema="o Meu Danfe não encontrou a nota na Receita")
    problema = xml_valido(conteudo, chave)
    if problema:
        return Resultado(problema=problema.replace("o XML baixado", "o XML do Meu Danfe"))
    if uso is not None:
        uso.baixados += 1
    return Resultado(xml=conteudo)


def chaves_digitadas(textos: list[str]) -> tuple[list[str], list[str]]:
    """Chaves de 44 dígitos digitadas na linha de comando (separadas por vírgula, espaço ou em vários argumentos),
    sem repetir, e o que não pôde ser lido."""
    chaves: list[str] = []
    problemas: list[str] = []
    for parte in re.split(r"[\s,;]+", " ".join(textos)):
        if not parte:
            continue
        if re.search(r"\d[.,]\d+E\+?\d+", parte, re.I):
            problemas.append(f"{parte}: o PowerShell transformou a chave em número; coloque as chaves entre aspas, "
                             'ex.: --chave "chave1,chave2"')
            continue
        digitos = re.sub(r"\D", "", parte)
        if len(digitos) != 44:
            problemas.append(f"{parte}: a chave de acesso precisa de 44 dígitos; no PowerShell, use aspas")
        elif digitos not in chaves:
            chaves.append(digitos)
    return chaves, problemas


def resumo_do_xml(conteudo: bytes) -> dict:
    """O que veio no arquivo (raiz, protocolo, assinatura, tamanho), sem nenhum dado da nota."""
    import xml.etree.ElementTree as ET

    try:
        raiz = ET.fromstring(conteudo)
    except ET.ParseError:
        return {"raiz": "(não é XML)", "protocolo": False, "assinatura": False, "bytes": len(conteudo)}
    nomes = {el.tag.rsplit("}", 1)[-1] for el in raiz.iter() if isinstance(el.tag, str)}
    return {"raiz": raiz.tag.rsplit("}", 1)[-1], "protocolo": "infProt" in nomes, "assinatura": "Signature" in nomes,
            "bytes": len(conteudo)}
