"""Conexão com o Chrome do usuário (porta de depuração) e captura dos XML/ZIP baixados.

Mesmo método do emissor de CND: Playwright conectado por CDP ao Chrome já aberto pelo
abrir_chrome.bat, sem chromedriver. Cliques e digitação chegam como entrada real do navegador.
"""
from __future__ import annotations

import random
import re
import stat
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from typing import NamedTuple, Optional

EXTENSOES = (".xml", ".zip")
EXTENSOES_DOCUMENTOS = (".pdf", ".zip")


class ChromeIndisponivel(Exception):
    pass


class Chrome:
    """Conexão com o Chrome aberto que fica de pé entre uma empresa e outra, para reaproveitar
    a sessão do ATF do mesmo login. Ao fechar, fecha as abas abertas pelo robô e desconecta:
    o Chrome continua aberto."""

    def __init__(self, porta: int, fechar_abas: bool = True):
        self.porta = porta
        self.fechar_abas = fechar_abas
        self.contexto = None
        self._pw = None
        self._antes: set = set()

    def abrir(self):
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        try:
            browser = self._pw.chromium.connect_over_cdp(f"http://127.0.0.1:{self.porta}")
        except Exception as e:
            self._pw.stop()
            self._pw = None
            raise ChromeIndisponivel(
                f"Não consegui conectar ao Chrome na porta {self.porta}. "
                "Abra o Chrome pelo 'abrir_chrome.bat' e tente de novo."
            ) from e
        self.contexto = browser.contexts[0] if browser.contexts else browser.new_context()
        self._antes = set(self.contexto.pages)
        return self.contexto

    def fechar(self):
        if self.contexto is not None and self.fechar_abas:
            fechar_abas_novas(self.contexto, self._antes)
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
        self.contexto = None
        self._pw = None


@contextmanager
def conectar(porta: int, fechar_abas: bool = True):
    """Entrega o contexto (perfil) do Chrome aberto e desconecta ao sair."""
    chrome = Chrome(porta, fechar_abas)
    try:
        yield chrome.abrir()
    finally:
        chrome.fechar()


def fechar_abas_novas(contexto, antes: set):
    """Fecha as abas que não existiam antes. Se seriam fechadas todas, deixa uma em branco:
    sem abas o Chrome fecha a janela."""
    try:
        abertas = [p for p in contexto.pages if not p.is_closed()]
        novas = [p for p in abertas if p not in antes]
        if novas and len(novas) == len(abertas):
            contexto.new_page()
        for p in novas:
            try:
                p.close()
            except Exception:
                pass
    except Exception:
        pass


def pausa(page, minimo: float, maximo: float):
    """Espera um tempo aleatório, como uma pessoa faria. Mantém os eventos do Playwright rodando."""
    page.wait_for_timeout(random.uniform(minimo, maximo) * 1000)


def eh_xml_ou_zip(dados: bytes) -> bool:
    if not dados:
        return False
    if dados[:4] == b"PK\x03\x04":
        return True
    inicio = dados[:300].lstrip(b"\xef\xbb\xbf \r\n\t")
    return inicio.startswith(b"<?xml") or inicio.startswith(b"<nfeProc") or inicio.startswith(b"<NFe") \
        or inicio.startswith(b"<procEvento")


def eh_pdf(dados: bytes) -> bool:
    return bool(dados) and dados[:1024].lstrip()[:5] == b"%PDF-"


class _VersaoDownload(NamedTuple):
    modificado_ns: int
    tamanho: int
    dispositivo: int
    inode: int
    alterado_ns: int

    @property
    def revisao(self) -> tuple[int, int, int, int]:
        # ctime também muda quando só as permissões mudam. Serve para detectar alterações
        # durante a leitura, mas não para atribuir um download antigo à consulta atual.
        return self.modificado_ns, self.tamanho, self.dispositivo, self.inode


class CapturadorArquivos:
    """Junta tudo o que chegar como XML ou ZIP enquanto estiver ligado:

    - download disparado pela página (evento do Playwright), em qualquer aba;
    - resposta do site com XML/ZIP (quando o ATF mostra o arquivo em vez de baixar);
    - arquivo .xml/.zip novo na pasta Downloads do Chrome (caso você baixe à mão).

    Com documentos=True (faturas, extrato, omissão, certidão) aceita também PDF. O ATF mostra o PDF no
    visualizador do Chrome, de onde o conteúdo nem sempre pode ser lido depois: por isso, enquanto
    ligado, as páginas do ATF que chegam são buscadas pelo próprio robô (rota) e o PDF fica guardado
    antes de ir para a tela.
    """

    def __init__(self, contexto, pasta_downloads: str, log=None, documentos: bool = False):
        self.contexto = contexto
        self.pasta = Path(pasta_downloads)
        self.inicio = time.time()
        self.recebidos: list[tuple[str, bytes]] = []
        self._downloads = []
        self._respostas = []
        self.ultimo_novo = 0.0
        self.log = log or (lambda texto: None)
        self.documentos = documentos
        # Um arquivo já no Downloads pertence ao estado anterior à consulta, mesmo se for recente.
        self._vistos = self._versoes_na_pasta()
        self._interceptados: list[tuple[str, bytes]] = []
        self._com_rota = False

        for page in contexto.pages:
            page.on("download", self._novo_download)
        contexto.on("page", self._nova_aba)
        contexto.on("response", self._nova_resposta)
        if documentos:
            try:
                contexto.route("**/*", self._rota)
                self._com_rota = True
            except Exception as e:
                self.log(f"Sem interceptação das respostas ({e}); fica a captura pelos downloads")

    def _rota(self, route):
        """Páginas (documentos) passam pelo robô: se for PDF/ZIP, o conteúdo é guardado e segue para a tela."""
        req = route.request
        if req.resource_type != "document" or not req.url.startswith("http"):
            route.fallback()
            return
        try:
            resposta = route.fetch()  # segue o redirecionamento (o extrato passa por servicos/EmitirPdf)
        except Exception:
            route.fallback()
            return
        try:
            tipo = resposta.headers.get("content-type", "").lower()
            disp = resposta.headers.get("content-disposition", "").lower()
            if "pdf" in tipo or "zip" in tipo or "octet-stream" in tipo or "attachment" in disp:
                corpo = resposta.body()
                if corpo:
                    nome = re.search(r'filename="?([^";]+)', disp)
                    self._interceptados.append((nome.group(1) if nome else req.url.split("?")[0].rsplit("/", 1)[-1][:80], corpo))
        except Exception:
            pass
        route.fulfill(response=resposta)
    def _nova_aba(self, page):
        page.on("download", self._novo_download)

    def _novo_download(self, download):
        self._downloads.append(download)

    def _nova_resposta(self, resposta):
        try:
            tipo = resposta.headers.get("content-type", "").lower()
            disp = resposta.headers.get("content-disposition", "").lower()
            if "zip" in tipo or "octet-stream" in tipo or "download" in tipo or "attachment" in disp or \
                    ("xml" in tipo and "html" not in tipo) or (self.documentos and "pdf" in tipo):
                self._respostas.append(resposta)
        except Exception:
            pass

    def encerrar(self):
        try:
            self.contexto.remove_listener("page", self._nova_aba)
            self.contexto.remove_listener("response", self._nova_resposta)
            if self._com_rota:
                self.contexto.unroute("**/*", self._rota)
                self._com_rota = False
            for page in self.contexto.pages:
                page.remove_listener("download", self._novo_download)
        except Exception:
            pass

    def _guardar(self, nome: str, dados: Optional[bytes], download: bool = False) -> bool:
        """Download (o usuário/robô pediu o arquivo) é guardado seja qual for o tipo; resposta do site
        só se for XML/ZIP."""
        if not dados:
            if download:
                self.log(f"Download '{nome}' chegou vazio ou não pôde ser lido")
            return False
        if not download and not eh_xml_ou_zip(dados) and not (self.documentos and eh_pdf(dados)):
            return False
        # O download e a resposta podem trazer o mesmo arquivo. Depois de consumido,
        # os mesmos bytes podem ter sido baixados de outra mensagem do ATF.
        if any(dados == recebido for _, recebido in self.recebidos):
            return False
        self.recebidos.append((nome, dados))
        self.log(f"Arquivo recebido: {nome} ({len(dados):,} bytes)".replace(",", "."))
        return True

    def verificar(self) -> int:
        """Recolhe o que chegou desde a última chamada. Devolve quantos arquivos novos."""
        novos = 0
        while self._downloads:
            d = self._downloads.pop(0)
            novos += self._guardar(d.suggested_filename or "download", self._ler_download(d), download=True)
        while self._interceptados:
            nome, dados = self._interceptados.pop(0)
            novos += self._guardar(nome, dados)
        while self._respostas:
            r = self._respostas.pop(0)
            try:
                novos += self._guardar(r.url.rsplit("/", 1)[-1][:80], r.body())
            except Exception:
                continue
        novos += self._verificar_pasta()
        if novos:
            self.ultimo_novo = time.time()
        return novos

    def parado(self, segundos: float) -> bool:
        """Nenhum arquivo novo nos últimos 'segundos' (o download terminou)."""
        return time.time() - self.ultimo_novo > segundos

    @staticmethod
    def _ler_download(download) -> Optional[bytes]:
        try:
            caminho = download.path()
            if caminho:
                return Path(caminho).read_bytes()
        except Exception:
            pass
        try:
            destino = Path(tempfile.gettempdir()) / f"xml_{int(time.time() * 1000)}"
            download.save_as(str(destino))
            dados = destino.read_bytes()
            destino.unlink(missing_ok=True)
            return dados
        except Exception:
            return None

    @staticmethod
    def _versao_arquivo(caminho: Path) -> _VersaoDownload | None:
        try:
            dados = caminho.stat(follow_symlinks=False)
        except OSError:
            return None
        if not stat.S_ISREG(dados.st_mode):
            return None
        return _VersaoDownload(dados.st_mtime_ns, dados.st_size, dados.st_dev, dados.st_ino, dados.st_ctime_ns)

    def _versoes_na_pasta(self) -> dict[Path, _VersaoDownload | None] | None:
        extensoes = EXTENSOES_DOCUMENTOS if self.documentos else EXTENSOES
        try:
            caminhos = list(self.pasta.iterdir())
        except FileNotFoundError:
            return {}
        except OSError:
            return None
        return {caminho: self._versao_arquivo(caminho) for caminho in caminhos if caminho.suffix.lower() in extensoes}

    def _verificar_pasta(self) -> int:
        atuais = self._versoes_na_pasta()
        if atuais is None:
            return 0
        if self._vistos is None:
            # A pasta não pôde ser inventariada no início: sem inventário, cada arquivo é julgado pela data. O que já
            # existia antes da consulta (data anterior ao início) não é atribuído a ela; o que foi criado depois é
            # capturado, em vez de virar "linha de base" e se perder.
            self._vistos = {}
        novos = 0
        for caminho, versao in atuais.items():
            if versao is None:
                continue
            anterior = self._vistos.get(caminho)
            if anterior is not None and versao.revisao == anterior.revisao:
                continue
            if anterior is None and caminho in self._vistos:
                self._vistos[caminho] = versao  # já estava na pasta, mas não pôde ser consultado
                continue
            modificado = versao.modificado_ns / 1_000_000_000
            if anterior is None and modificado < self.inicio - 2:
                self._vistos[caminho] = versao
                continue
            if time.time() - modificado < 1:
                continue  # ainda sendo gravado
            try:
                dados = caminho.read_bytes()
            except OSError:
                continue
            if len(dados) != versao.tamanho or self._versao_arquivo(caminho) != versao:
                continue  # mudou durante a leitura; avaliar a nova versão na próxima rodada
            self._vistos[caminho] = versao
            novos += self._guardar(caminho.name, dados)
        return novos
