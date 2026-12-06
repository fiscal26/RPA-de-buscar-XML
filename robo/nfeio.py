"""Consulta de NF-e (modelo 55) pela chave na NFE.io, que usa a base nacional do Serpro ("Consulta Irrestrita").

Serve para as notas antigas dos clientes, emitidas antes do autXML: o robô já sabe as chaves (descoberta pela
numeração) e pede só as que estão sem XML. A V3 devolve o nfeProc "exatamente como o Serpro entrega".
Documentação: https://nfe.io/docs/documentacao/consultas/notas-fiscais/consulta-irrestrita/

A Chave de Dados da conta NFE.io vai no cabeçalho Authorization, sem "Bearer". Ela fica na configuração do robô
(ou numa variável de ambiente no teste local), nunca no código nem no chat.
"""
from __future__ import annotations

import re

API = "https://nfe.api.nfe.io"
TEMPO_SERPRO = 180  # segundos que a NFE.io espera o Serpro (padrão da V3)

_MENSAGENS = {
    400: "a NFE.io recusou a chave de acesso (formato inválido); confira os 44 dígitos",
    401: "a NFE.io recusou a Chave de Dados: confira se foi copiada inteira, sem a palavra Bearer",
    403: "a conta da NFE.io não tem permissão para Consulta de NF-e; peça a ativação no painel da NFE.io",
    504: "o Serpro demorou demais para responder à NFE.io; a nota fica para a próxima rodada",
}


class ErroNfeio(Exception):
    def __init__(self, mensagem: str, temporario: bool = False):
        super().__init__(mensagem)
        self.temporario = temporario


class ClienteNfeio:
    def __init__(self, chave_dados: str, http=None, api: str = API):
        if not (chave_dados or "").strip():
            raise ValueError("falta a Chave de Dados da NFE.io")
        if http is None:
            import requests
            http = requests
        self.chave_dados = chave_dados.strip()
        self.http = http
        self.api = api.rstrip("/")

    def xml(self, chave: str) -> bytes | None:
        """O nfeProc da nota, ou None se a base do Serpro não tem a nota (404)."""
        if not re.fullmatch(r"\d{44}", chave or ""):
            raise ValueError("a chave de acesso precisa de 44 dígitos")
        r = self.http.get(f"{self.api}/v3/productinvoices/serpro/{chave}.xml",
                          headers={"Authorization": self.chave_dados, "Accept": "application/xml",
                                   "X-Client-Timeout-Seconds": str(TEMPO_SERPRO)},
                          timeout=TEMPO_SERPRO + 30)
        if r.status_code == 200:
            return r.content
        if r.status_code == 404:
            return None
        if r.status_code in _MENSAGENS:
            raise ErroNfeio(_MENSAGENS[r.status_code], temporario=r.status_code == 504)
        if r.status_code >= 500:
            raise ErroNfeio(f"a NFE.io está fora do ar agora ({r.status_code}); tente de novo em alguns minutos",
                            temporario=True)
        raise ErroNfeio(f"a NFE.io respondeu {r.status_code} sem explicação")


def tem_assinatura(xml: bytes) -> bool:
    """A nota traz a assinatura digital do emitente (ds:Signature dentro da NFe)?"""
    import xml.etree.ElementTree as ET

    try:
        raiz = ET.fromstring(xml)
    except ET.ParseError:
        return False
    return any(el.tag.endswith("}Signature") or el.tag == "Signature" for el in raiz.iter())
