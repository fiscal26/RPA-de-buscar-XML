"""Spec 03: faz a pasta que o escritório vê no Drive ficar igual ao que `selecao.py` decide.

Contrato na seção 6 de docs/engineering/V1.0.0-SPEC03-DESENHO.md. O banco guarda a decisão antes do primeiro efeito; cada
passo pergunta ao Drive como o arquivo está e só então age. Por isso, repetir tudo depois de uma queda, em qualquer
ponto, chega ao mesmo resultado. Só se mexe no que o banco registra como nosso e está como o deixamos."""
from __future__ import annotations

import dataclasses
import glob
import hashlib
import logging
import shutil
import time
from collections.abc import Callable, Collection, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import arquivos
import aviso_pasta
import mei
import pdf_fiscal
import selecao
from armazenamento import (PASTA_CONTEXTOS, arquivo_validado, normalizar_id_contexto, publicar_arquivo,
                           subpasta_existente_validada)
from selecao import Conferencia, Item, Lido, Publicado

log = logging.getLogger("robo")
EMPRESAS, CONSULTA_NFSE, CONSULTA_MONITOR = "Empresas", "Consulta NFS-e", "Consulta Monitor Fiscal"  # as que o robô mantém na do escritório
# em xml_pasta_meses, a NFS-e do mês tem dias próprios (o que fica em Empresas e o de consulta), e a consulta dos monitores também
DIA_NFSE, DIA_CONSULTA, DIA_MONITOR = "02", "03", "04"
INVISIVEL = 600  # segundos até dar por apagado de vez o que o Drive diz ter criado e não mostra
EMITIDAS = ("nfe_saida", "nfce", "mon_emitidas", "mon_nfce")  # serviços em que a empresa é quem vendeu
PRAZO = 120  # segundos de envio por vez: depois disso a vez passa a outro pedido, e este continua na passada seguinte
SEPARADOS = "publicacao"  # em _diagnostico: os bytes de uma mudança decidida e ainda não terminada
DOCUMENTOS, DACTES = "Documentos", "PDF CT-e"  # subpastas da competência: na raiz dela fica só o que a Domínio importa
AVISO = "doc:aviso"
_TODOS = ["nfe_saida", "nfe_entrada", "nfce", "cte_rem", "cte_dest"]


class Pendente(Exception):
    """A pasta não terminou agora. `motivo`: ocupado, sem_pasta, nfse_codigo, original_ausente, destino_ausente ou drive."""

    def __init__(self, motivo: str, detalhe: str = ""):
        super().__init__(detalhe or motivo)
        self.motivo = motivo


def _md5(dados: bytes) -> str:
    return hashlib.md5(dados, usedforsecurity=False).hexdigest()  # o que o Drive informa, sem função de segurança


def chave_de(item: str) -> str:
    """A chave da nota de um item `nota:` ou `evento:`; nos outros, algo que não é chave."""
    return item.split(":")[1]


def avulso(a: dict) -> bool:
    """Um XML só: pode sair da pasta sem levar outra nota."""
    return a["nome"].lower().endswith(".xml")


def _nome_do_solto(item: Item) -> str:
    tipo, _, resto = item.id.partition(":")
    return f"{resto[:32] if tipo == 'xml' else resto.replace(':', '-')}.xml"


def _publicado(a: dict) -> Publicado:
    return Publicado(a["origem"], a["servico"], a["solto"], tuple(Item(**i) for i in a["itens"]))


@dataclass(frozen=True)
class Documento:
    """O que vai para a pasta e não é nota: PDF, planilha ou o aviso. Reconhecido pelo lugar, e o PDF do CT-e pela chave."""
    id: str
    subpasta: str
    nome: str
    servico: str
    caminho: str
    dados: bytes
    texto: str | None = None

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.dados).hexdigest()


def _e_dacte(servico: str, caminho: str) -> bool:
    return servico in _TODOS and caminho.lower().endswith(".pdf")


def _documento(servico: str, caminho: str, dados: bytes) -> Documento:
    nome = PurePosixPath(caminho).name
    if _e_dacte(servico, caminho):
        return Documento(f"doc:dacte:{nome[:-4]}", DACTES, nome, servico, caminho, dados)
    subpasta = "" if servico == "mei" else DOCUMENTOS
    return Documento(f"doc:{subpasta}/{nome}", subpasta, nome, servico, caminho, dados)


def _versao(item: Item, origem: str, caminho: str, servico: str) -> dict:
    """A versão como o banco guarda na conferência, com o original de onde ela sai."""
    return {**item.para_banco(), "versao": item.versao, "origem": origem, "caminho": caminho, "servico": servico}


def _em_conferir(caminho: str) -> bool:
    return f"/{arquivos.PASTA_CONFERIR_XML}/" in caminho


class AindaNao(Exception):
    """A antecipação desistiu, sem mudar nada: o fim da coleta entrega o pedido inteiro."""


class _ZipPreso(Exception):
    """A escolha tiraria do lugar um ZIP que não pode mais ser aberto: fica para quando o mês for pedido de novo."""


class _Mes:
    """A pasta de uma empresa e competência, lida do banco com o escritório reservado. `competencia`: o dia 1º do mês, os dias
    da NFS-e ou 31/12 para a pasta do Dossiê MEI, que é uma por ano. `ie`: na NFS-e, o CNPJ."""

    def __init__(self, publicador: "PublicadorPasta", org: str, reserva: str, ie: str, competencia: str, tarefa: str | None = None):
        self.p, self.org, self.reserva, self.ie, self.competencia, self.tarefa = publicador, org, reserva, ie, competencia, tarefa
        self.pastas_vistas: dict[str, str] = {}
        self.ate = time.monotonic() + PRAZO
        self.no_lugar: dict[str, bool] = {}  # pasta do Drive -> está abaixo da configurada
        self.anual = competencia.endswith("-12-31")
        self.trocas: dict[str, dict] = {}  # arquivo -> o que o monitor tem hoje no lugar do original perdido, até a devolução terminar
        self.carona: set[str] = set()  # arquivos do acervo que o pedido levou sem ter pedido
        self.parar: Callable[[], bool] = lambda: False  # entre um arquivo e outro: o monitor cede a vez a quem pediu
        self.ler()

    @property
    def sem_acervo_do_atf(self) -> bool:
        """O primeiro pedido do mês ainda não levou o que o acervo já tinha. Sem a coluna no banco, vale a versão."""
        return not self.d.get("acervo_atf", self.d["versao"] > 0)

    def rpc(self, funcao: str, **k):
        return self.p.banco.rpc(funcao, p_org=self.org, p_reserva=self.reserva, **k)

    def ler(self) -> None:
        d = self.rpc("xml_pasta_ler", p_ie=self.ie, p_competencia=self.competencia, p_tarefa=self.tarefa)
        if d is None:
            raise Pendente("ocupado")
        if d.get("bloqueio"):
            raise Pendente(d["bloqueio"])
        for a in d["arquivos"]:
            a |= self.trocas.get(a["id"], {})
        self.d = d

    def no_estado(self, *estados: str) -> list[dict]:
        return [a for a in self.d["arquivos"] if a["estado"] in estados]

    def conferencias(self) -> dict[str, Conferencia]:
        return {i: Conferencia.do_banco(c) for i, c in self.d["conferencias"].items()}

    def canceladas(self, lidos: Sequence[tuple[Lido, str]]) -> tuple[set[str], set[str]]:
        """As chaves que o monitor sabe canceladas e cujo XML ainda diz que valem (PO-78-43), e as que têm um XML, na pasta ou chegando,
        que já diz cancelada: estas seguem como sempre. A que veio em duas versões não vai a conferência: cancelada, não há o que escolher."""
        if not (canceladas := self.d.get("canceladas")):
            return set(), set()
        situacoes = [(v.id, v.situacao) for lido, _ in lidos for v in lido.itens.values()] + [(i["id"], i["situacao"]) for a in self.no_estado("publicada") for i in a["itens"]]
        ja_dizem = {chave_de(i) for i, situacao in situacoes if i.startswith("nota:") and situacao in selecao.CANCELADA}
        return {*canceladas} - ja_dizem, ja_dizem


class PublicadorPasta:
    def __init__(self, raiz: str | Path, destino: str, drive, banco):
        """`destino`: a pasta do Drive configurada em servidor/drive.sh. `banco`: quem tem rpc(função, **argumentos)."""
        self.raiz, self.drive, self.banco = Path(raiz).resolve(), drive, banco
        self.destino = destino.split(":", 1)[-1].strip("/")
        self._topo: tuple[set[str], set[str]] | None = None
        self._invisiveis: dict[str, float] = {}

    # ------------------------------------------------------------------------------------------------ entradas
    def entregar(self, tarefa: dict, competencia: str, recebidos: list[tuple[str, str, str]], antecipada: bool = False) -> dict[str, dict]:
        """Publica os arquivos de um pedido, [(serviço, caminho no acervo, md5)], e diz o que houve com cada um:
        {caminho: {"estado", "md5": [o do pedido, o que foi lido]}}. Estado: confirmada; so_na_vps (no todo ou em parte: não
        abriu, tem nota de fora ou versão em conferência); ausente (sumiu do acervo: os outros seguem sem ele). Pendente se não
        terminou: repetir continua de onde parou. O que o escritório apagou volta: ele pediu de novo.
        `antecipada` (P07): só os serviços prontos, com o pedido ainda em coleta. Na dúvida desiste (AindaNao): o fim da coleta entrega tudo."""
        org = normalizar_id_contexto(tarefa["org_id"])
        do_ano = [r for r in recebidos if r[0] == "mei"]
        do_mes = [r for r in recebidos if r[0] != "mei"]
        saida: dict[str, dict] = {}
        with self._reserva(org) as reserva:
            for pasta, lista in ((f"{competencia}-01", do_mes), (f"{competencia[:4]}-12-31", do_ano)):
                if lista:
                    saida |= self._entregar(_Mes(self, org, reserva, tarefa["ie"], pasta, tarefa["id"]), tarefa, lista, antecipada)
        return saida

    def _entregar(self, mes: _Mes, tarefa: dict, recebidos: list[tuple[str, str, str]], antecipada: bool) -> dict[str, dict]:
        self._convergir(mes)
        do_pedido, md5s = {caminho for _, caminho, _ in recebidos}, {caminho: {md5} for _, caminho, md5 in recebidos}
        if mes.sem_acervo_do_atf:  # mesmo que um monitor tenha aberto a pasta antes
            acervo = self._acervo_do_mes(mes, recebidos)
            if antecipada and acervo:  # pode ser de serviço que ainda não terminou. Sem ele, a pasta começaria incompleta
                raise AindaNao("há mais arquivos do mês no servidor")
            mes.carona = {caminho for _, caminho, _ in acervo}
            recebidos = [*acervo, *recebidos]
        fora, sumiram, incompletos, avisos, originais, documentos, copias = set(), set(), set(), {}, [], [], []
        for servico, caminho, md5 in recebidos:
            dados = self._do_acervo(mes.org, caminho, md5=md5)
            if dados is None and caminho not in do_pedido:  # mudou enquanto a pasta era lida: a próxima passada lê de novo
                raise Pendente("ocupado", caminho)
            if _em_conferir(caminho):  # versões que só a coleta viu: vão à conferência, nunca à pasta
                fora.add(caminho)
                if dados is not None:
                    copias.append((servico, caminho, dados))
                continue
            if servico in _TODOS and not _e_dacte(servico, caminho):
                if dados is None:
                    log.warning("O arquivo recebido não está mais no acervo: %s", caminho)
                    sumiram.add(caminho)
                    incompletos.add(servico)
                else:
                    originais.append((servico, caminho, dados))
                continue
            if dados is None:  # refeito depois do pedido: vale o de agora
                dados = self._do_acervo(mes.org, caminho, pelo_nome=True)
            if dados is not None:
                documentos.append(_documento(servico, caminho, dados))
                md5s.get(caminho, set()).add(_md5(dados))
            elif not _e_dacte(servico, caminho):
                log.warning("O documento recebido não está mais no acervo: %s", caminho)
                sumiram.add(caminho)
            else:  # o CT-e foi cancelado ou entrou em conferência, e a coleta retirou o PDF
                fora.add(caminho)
        if antecipada and sumiram:
            raise AindaNao("arquivo mudou")
        lidos, versoes_da_coleta = [], []
        alvo = arquivos.Alvo(tarefa["ie"], tarefa.get("cnpj") or "", _TODOS)
        pertence = self._pertence(mes, alvo, [dados for _, _, dados in (*originais, *copias)])
        for servico, caminho, dados in copias:
            try:
                versoes_da_coleta.append((selecao.ler(dados, PurePosixPath(caminho).name, servico, mes.competencia[:7], pertence), caminho))
            except selecao.Ilegivel:
                log.warning("A cópia para conferência não abre: %s", caminho)
        for servico, caminho, dados in originais:
            nome, do_servico = PurePosixPath(caminho).name, avisos.setdefault(servico, {})
            try:
                lido = selecao.ler(dados, nome, servico, mes.competencia[:7], pertence)
            except selecao.Ilegivel:
                if antecipada:
                    raise AindaNao("arquivo não abre") from None
                do_servico.setdefault("ilegiveis", []).append(nome)
                fora.add(caminho)
                incompletos.add(servico)
                continue
            for tipo in ("de_fora", "nao_fiscais"):
                if getattr(lido, tipo):
                    do_servico.setdefault(tipo, []).append(nome)
                    fora.add(caminho)
            lidos.append((lido, caminho))
        vieram = {i for lido, _ in lidos for i in (*lido.itens, *lido.divergentes)}
        # do que já estava no servidor, só a dúvida sobre nota que o mês tem: a que só veio em pedido cancelado não entra na conta
        versoes_da_coleta = [(copia, c) for copia, c in versoes_da_coleta if c in do_pedido or vieram & {*copia.itens}]
        self._reencontradas(mes, [*lidos, *versoes_da_coleta])
        self._decidir(mes, lidos, tarefa, documentos, avisos, incompletos, versoes_da_coleta)
        self._convergir(mes)
        na_pasta = {(i["id"], a["origem"]) for a in mes.d["arquivos"] for i in a["itens"]}
        versoes = {selecao.do_banco(i) for a in mes.d["arquivos"] for i in a["itens"]}
        # nota que tem conferência, aberta ou decidida: a versão que não está na pasta só existe neste arquivo
        fora |= {caminho for lido, caminho in lidos for i in (*lido.itens.values(), *(v for vs in lido.divergentes.values() for v in vs))
                 if i.id in mes.d["conferencias"] and i not in versoes}
        presas = {i for a in mes.d["avisos"].values() for i in a.get("presas", ())}
        fora |= {caminho for lido, caminho in lidos if presas & {*lido.itens, *lido.divergentes}}
        ids_na_pasta = {i for i, _ in na_pasta}
        fora |= {caminho for lido, caminho in lidos if any(i not in ids_na_pasta and chave_de(i) in mes.d.get("canceladas", {}) for i in lido.itens)}
        fora |= {d.caminho for d in documentos if (d.id, d.sha256) not in na_pasta}
        return {c: {"estado": "ausente" if c in sumiram else "so_na_vps" if c in fora else "confirmada", "md5": sorted(md5s[c])}
                for c in do_pedido}

    def _acervo_do_mes(self, mes: _Mes, recebidos: list[tuple[str, str, str]]) -> list[tuple[str, str, str]]:
        """Os arquivos com os nomes que o robô dá, menos os do pedido e os que só vieram em pedido cancelado."""
        # pela empresa, não pelo arquivo: o pedido pode trazer só cópias de Conferir XML, que fica fora da pasta do mês
        empresa, competencia = self.raiz.joinpath(*PurePosixPath(recebidos[0][1]).parts[:5]), mes.competencia[:7]
        pasta = next((p for p in (empresa / competencia, empresa / f"{competencia[5:]}{competencia[:4]}") if p.is_dir()), None)
        if mes.anual or not pasta:
            return []
        achados: list[tuple[str, Path]] = []
        for servico, nome in arquivos.TIPOS.items():
            if servico in _TODOS:
                achados += [(servico, a) for a in arquivos._originais_do_tipo(pasta, nome, mes.competencia[:7])]
                if servico.startswith("cte"):
                    achados += [(servico, a) for d in arquivos._pastas_do_tipo(pasta, nome) if (d / arquivos.PASTA_PDF).is_dir()
                                for a in arquivos._arquivos_salvos(d / arquivos.PASTA_PDF)]
                for chave in sorted(arquivos.chaves_destacadas(empresa, pasta, nome, competencia)):  # a outra versão da nota só existe aqui
                    copias = empresa / arquivos.PASTA_CONFERIR_XML / pasta.name / chave
                    achados += [(servico, a) for a in sorted(copias.glob("*.xml")) if a.is_file() and not a.is_symlink()]
            elif (pasta / nome).is_dir():
                achados += [(servico, a) for a in arquivos._arquivos_salvos(pasta / nome)
                            if a.name.startswith(f"{nome} {mes.competencia[:7]}")]
        saida, do_pedido = [], {caminho for _, caminho, _ in recebidos}
        for servico, a in achados:
            caminho, md5 = a.relative_to(self.raiz).as_posix(), _md5(a.read_bytes())
            # a versão vista por um pedido cancelado não entra na pasta, mas a dúvida sobre a nota continua
            if caminho not in do_pedido and (_em_conferir(caminho) or f"{caminho}|{md5}" not in mes.d["cancelados"]):
                saida.append((servico, caminho, md5))
        return saida

    def retomar(self) -> None:
        """Termina o que ficou pela metade e refaz as pastas em que a LotiVisse escolheu a versão que vale."""
        for linha in self.banco.pastas_pendentes():
            try:
                with self._reserva(linha["org_id"]) as reserva:
                    mes = _Mes(self, linha["org_id"], reserva, linha["ie"], linha["competencia"])
                    self._convergir(mes)
                    self._aplicar_escolhas(mes)
            except Exception as erro:  # o defeito de uma pasta não para as outras
                log.warning("Pasta %s de %s segue pendente: %s", linha["competencia"][:7], linha["ie"], erro,
                            exc_info=not isinstance(erro, (Pendente, OSError)))

    @contextmanager
    def _reserva(self, org: str):
        reserva = self.banco.rpc("xml_publicador_reservar", p_org=org)
        if not reserva:
            raise Pendente("ocupado")
        try:
            yield reserva
        finally:
            self.banco.rpc("xml_publicador_soltar", p_org=org, p_reserva=reserva)

    # ------------------------------------------------------------------------------------------------ originais
    def _do_acervo(self, org: str, caminho: str, sha256: str = "", md5: str = "", pelo_nome: bool = False) -> bytes | None:
        """Os bytes do arquivo. Se não são os esperados, procura no resto da competência: a pasta do tipo muda de nome."""
        partes = PurePosixPath(caminho).parts
        if len(partes) < 7 or partes[:2] != (PASTA_CONTEXTOS, "portal") or partes[2].split("--")[0] != f"org_{org}":
            raise Pendente("original_ausente", f"Fora da pasta do escritório: {caminho}")

        def e_ele(dados: bytes) -> bool:
            return pelo_nome or (hashlib.sha256(dados).hexdigest() == sha256 if sha256 else _md5(dados) == md5)
        try:
            dados = arquivo_validado(subpasta_existente_validada(self.raiz, *partes[:-1]), partes[-1]).read_bytes()
            if e_ele(dados):
                return dados
        except FileNotFoundError:
            pass
        if (competencia := self.raiz.joinpath(*partes[:6])).is_dir():
            for arquivo in sorted(competencia.rglob(glob.escape(partes[-1]) if pelo_nome else "*")):
                if arquivo.is_file() and not arquivo.is_symlink() and e_ele(dados := arquivo.read_bytes()):
                    return dados
        return None

    def original(self, mes: _Mes, a: dict) -> bytes:
        return self._original(mes, a["caminho"], a["origem"])

    def _original(self, mes: _Mes, caminho: str, sha256: str) -> bytes:
        """Do acervo ou, se ele já não tem, do próprio arquivo publicado."""
        if (dados := self._do_acervo(mes.org, caminho, sha256)) is not None:
            return dados
        for a in mes.no_estado("publicada", "retirar"):
            if a["origem"] == sha256 and not a["solto"]:
                dados = self.drive.baixar(a["drive_id"])
                if dados is not None and hashlib.sha256(dados).hexdigest() == sha256:
                    return dados
        raise Pendente("original_ausente", caminho)

    @staticmethod
    def _pertence(mes: _Mes, alvo: arquivos.Alvo, originais: list[bytes]):
        """Diz se a nota ou o evento é da empresa. O evento segue a nota, que pode estar na pasta ou em outro arquivo do pedido:
        pela chave, só se sabe de quem ele é quando a empresa é a emitente."""
        chaves = {i["id"].split(":")[1] for a in mes.d["arquivos"] for i in a["itens"] if i["id"].startswith("nota:")}
        for dados in originais:
            for _, xml in arquivos.inspecionar_anexo(dados, "")[0]:
                if (info := arquivos.ler_xml(xml)) and not info.evento and arquivos._destinos(info, [alvo]):
                    chaves.add(info.chave)
        return lambda info: (info.chave in chaves or
                             (info.evento and info.modelo != "57" and bool(alvo.cnpj) and info.chave[6:20] == alvo.cnpj))

    @staticmethod
    def _reabrir(mes: _Mes, dados: bytes, caminho: str, servico: str) -> Lido:
        """Arquivo que já passou por aqui, de que se quer um XML certo."""
        return selecao.ler(dados, PurePosixPath(caminho).name, servico, mes.competencia[:7], lambda info: True)

    def _separados(self, mes: _Mes) -> Path:
        return self.raiz / "_diagnostico" / SEPARADOS / mes.org / mes.d["pasta_id"] / mes.competencia

    def _separar(self, mes: _Mes, md5: str, dados: bytes) -> None:
        """Antes da decisão: o acervo pode mudar enquanto a pasta não termina."""
        pasta = self._separados(mes)
        pasta.mkdir(parents=True, exist_ok=True)
        publicar_arquivo(pasta / md5, lambda temporario: temporario.write_bytes(dados))

    def _bytes(self, mes: _Mes, a: dict) -> bytes:
        separado = self._separados(mes) / a["md5"]
        if separado.is_file() and _md5(dados := separado.read_bytes()) == a["md5"]:
            return dados
        if a["texto"] is not None:
            return a["texto"].encode("utf-8-sig")
        dados = self._original(mes, a["caminho"], a["origem"])
        if a["solto"]:
            dados = self._reabrir(mes, dados, a["caminho"], a["servico"]).xml(Item(**a["itens"][0]))
        if _md5(dados) != a["md5"]:
            raise Pendente("original_ausente", a["caminho"])
        return dados

    # ------------------------------------------------------------------------------------------------ decisão
    def _aplicar_escolhas(self, mes: _Mes) -> None:
        for _ in range(3):  # o banco dá por aplicadas todas as que houver: a que chegar no meio do cálculo entra na conta seguinte
            lidos = self._escolhidas(mes)
            try:
                if not lidos or self._tentar(mes, lidos, None):
                    self._convergir(mes)
                    return
            except _ZipPreso as preso:
                for i in preso.args[0]:
                    log.warning("A versão escolhida de %s está à espera: o ZIP em que a nota está não abre mais.", i)
                    mes.rpc("xml_pasta_versao_perdida", p_pasta=mes.d["pasta_id"], p_competencia=mes.competencia, p_item=i,
                            p_versao=mes.d["conferencias"][i]["vale"])
                mes.ler()
        raise Pendente("ocupado")

    def _reencontradas(self, mes: _Mes, lidos: list[tuple[Lido, str]]) -> None:
        """A versão que tinha perdido o original chegou de novo: volta a poder ser escolhida, sem mexer na escolha que houver."""
        perdidas = {(i, v["versao"]) for i, c in mes.d["conferencias"].items() for v in c["versoes"] if v.get("indisponivel")}
        for lido, caminho in lidos:
            for v in (*lido.itens.values(), *(v for vs in lido.divergentes.values() for v in vs)):
                if (v.id, v.versao) in perdidas:
                    perdidas.remove((v.id, v.versao))
                    mes.rpc("xml_pasta_versao_voltou", p_pasta=mes.d["pasta_id"], p_competencia=mes.competencia, p_item=v.id,
                            p_versao=_versao(v, lido.sha256, caminho, lido.servico))
                    mes.ler()

    def _escolhidas(self, mes: _Mes) -> list[tuple[Lido, str]]:
        """Só a nota escolhida, solta: o resto do arquivo já foi tratado quando chegou. A que perdeu o original volta a esperar."""
        na_pasta = {selecao.do_banco(i) for a in mes.no_estado("publicada") for i in a["itens"]}
        lidos, perdidas = [], []
        for i, c in mes.d["conferencias"].items():
            if c["vale"] and not c["aplicada"]:
                v = next(v for v in c["versoes"] if v["versao"] == c["vale"])
                item = selecao.do_banco(v)
                try:
                    if item not in na_pasta:
                        self._original(mes, v["caminho"], v["origem"])
                except Pendente:
                    perdidas.append((i, c["vale"]))
                    continue
                lidos.append((Lido(v["origem"], v["servico"], {i: item}, {}, {}, 1, 0, ()), v["caminho"]))
        for i, versao in perdidas:
            log.warning("O original da versão escolhida de %s não existe mais: a nota volta à conferência.", i)
            mes.rpc("xml_pasta_versao_perdida", p_pasta=mes.d["pasta_id"], p_competencia=mes.competencia, p_item=i, p_versao=versao)
        if perdidas:
            mes.ler()
        return lidos

    def _decidir(self, mes: _Mes, lidos: list[tuple[Lido, str]], tarefa: dict, documentos: Sequence[Documento] = (),
                 avisos: dict | None = None, incompletos: Collection[str] = (), copias: Sequence[tuple[Lido, str]] = ()) -> None:
        """Todos os arquivos do pedido em uma só decisão. Se a pasta mudou no meio do cálculo, calcula de novo."""
        for _ in range(3):
            if self._tentar(mes, lidos, tarefa, documentos, avisos, incompletos, copias):
                return
        raise Pendente("ocupado")

    def _tentar(self, mes: _Mes, lidos: list[tuple[Lido, str]], tarefa: dict | None, documentos: Sequence[Documento] = (),
                avisos: dict | None = None, incompletos: Collection[str] = (), copias: Sequence[tuple[Lido, str]] = ()) -> bool:
        decisao = self.calcular(mes, lidos, documentos, avisos, incompletos, copias, tarefa and tarefa["tentativa_id"])
        if decisao is None:
            return True
        gravou = self._gravar(mes, decisao, tarefa)
        mes.ler()
        if not gravou:
            self._convergir(mes)
        return gravou

    def _gravar(self, mes: _Mes, decisao: dict, tarefa: dict | None) -> bool:
        return mes.rpc("xml_pasta_decidir", p_tarefa=tarefa and tarefa["id"], p_tentativa=tarefa and tarefa["tentativa_id"],
                       p_pasta=mes.d["pasta_id"], p_competencia=mes.competencia, p_versao=mes.d["versao"], **decisao)

    def calcular(self, mes: _Mes, lidos: list[tuple[Lido, str]], documentos: Sequence[Documento] = (), avisos: dict | None = None,
                 incompletos: Collection[str] = (), copias: Sequence[tuple[Lido, str]] = (), tentativa: str | None = None,
                 monitor: bool = False, resolvidas: Collection[str] = (), voltam: Collection[str] = ()) -> dict | None:
        """`resolvidas`: notas do aviso que a pasta já tem na versão nova. `voltam`: no monitor, os arquivos que o escritório apagou e pediu de novo."""
        try:
            return self._calcular(mes, lidos, documentos, avisos or {}, incompletos, copias, tentativa, monitor, resolvidas, voltam)
        except BaseException:  # nada foi decidido: os bytes já separados não servem a ninguém
            shutil.rmtree(self._separados(mes), ignore_errors=True)
            raise

    def _calcular(self, mes: _Mes, lidos: list[tuple[Lido, str]], documentos: Sequence[Documento], avisos: dict,
                  incompletos: Collection[str], copias: Sequence[tuple[Lido, str]], tentativa: str | None, monitor: bool,
                  resolvidas: Collection[str], voltam: Collection[str]) -> dict | None:
        """A decisão no formato do banco. São três: de um pedido (com `tentativa`), em que volta o que o escritório apagou; do `monitor`, em que
        só vai o que é novo; e o recálculo da escolha da LotiVisse. Nulo: nada muda. O recálculo é gravado sempre: é ele que dá as escolhas
        por aplicadas."""
        pedido, recalculo = tentativa is not None, tentativa is None and not monitor
        publicadas = mes.no_estado("publicada")
        trazidos, (canceladas, ja_dizem) = lidos, mes.canceladas(lidos)

        def fora(item: str) -> bool:
            return chave_de(item) in canceladas
        # saem antes de tudo: a conta do resto da pasta não pode esperar por elas
        saem_por = {a["id"]: "cancelada" for a in publicadas if avulso(a) and fora(a["itens"][0]["id"])}
        saem_por |= {a["id"]: "outra_inscricao" for a in publicadas if avulso(a) and a["servico"].startswith("mon_") and a["id"] not in saem_por
                     and chave_de(a["itens"][0]["id"]) in mes.d.get("em_outra", {})}
        lidos, copias = ([(selecao.sem(lido, fora), caminho) for lido, caminho in arqs] for arqs in (lidos, copias))
        atuais = {_publicado(a): a for a in publicadas if a["id"] not in saem_por and not a["itens"][0]["id"].startswith("doc:")}
        docs = {a["itens"][0]["id"]: a for a in publicadas if a["itens"][0]["id"].startswith("doc:")}
        abertas = {i: c for i, c in mes.conferencias().items() if not fora(i)}
        versoes = {(i, v["versao"]): v for i, c in mes.d["conferencias"].items() for v in c["versoes"]}
        publicados, apagados, sem_original = tuple(atuais), {*voltam}, []
        if monitor:  # a nota que espera a LotiVisse não entra por outro caminho
            esperam = {i for i, c in abertas.items() if c.vale is None} - {i.id for p in publicados for i in p.itens}
            lidos = [(selecao.segurar(lido, esperam), caminho) for lido, caminho in lidos]
        if pedido:
            lidos = self._sem_devolver(mes, lidos, publicadas, abertas)
            todos = [lido for lido, _ in lidos]
            vieram = {i for lido in todos for i in lido.itens} | {d.id for d in documentos} | {AVISO}
            # depois de uma conferência é o publicador que gera o PDF do CT-e: pedir a nota de novo é pedir o PDF também
            vieram |= {f"doc:dacte:{i[5:]}" for lido in todos for i in (*lido.itens, *lido.divergentes) if i in abertas}
            apagados = self._apagados(mes, [a for a in publicadas if vieram & {i["id"] for i in a["itens"]}])
            # entregue nesta mesma coleta, antes do fim dela: quem já importou e tirou da pasta não pediu de novo
            apagados -= {a["id"] for a in publicadas if a.get("coleta") == tentativa}
            vistas_na_coleta = [lido for lido, _ in copias]
            em_conferencia = selecao.em_conflito([*todos, *vistas_na_coleta], abertas) | {i for i, c in abertas.items() if c.vale is None}
            volta = {p: self._como_volta(mes, p, a, todos, abertas, em_conferencia) for p, a in atuais.items() if a["id"] in apagados}
            publicados = ()
            for p in atuais:
                if volta.get(p) == "original" and any(fora(i.id) for i in p.itens):  # o ZIP não volta com a cancelada dentro: voltam as outras
                    publicados += tuple(Publicado(p.origem, p.servico, True, (i,)) for i in p.itens if not fora(i.id))
                elif volta.get(p, "original") == "original":
                    publicados += (p,)
            sem_original = [atuais[p]["id"] for p, como in volta.items() if como == "nenhum"]
            for p in (p for p, como in volta.items() if como == "nenhum"):
                for item in (i for i in p.itens if not fora(i.id)):  # a que foi entregue se perdeu: outra só entra no lugar se não for pior nem duvidosa
                    vieram = {v for lido in todos for v in (*filter(None, [lido.itens.get(item.id)]), *lido.divergentes.get(item.id, ()))}
                    if any(selecao.comparar(item, v, abertas.get(item.id)) in ("pior", "divergente") for v in vieram):
                        em_conferencia.add(item.id)
                        vistas = abertas[item.id].vistas if item.id in abertas else ()
                        abertas[item.id] = Conferencia(tuple(dict.fromkeys((*vistas, item))))
                        versoes.setdefault((item.id, item.versao), _versao(item, p.origem, atuais[p]["caminho"], p.servico))
            # o XML montado cede o lugar a um original, mas não a um de dois que divergem entre si
            na_pasta = {i.id for p in publicados for i in p.itens if i.qualidade != selecao.MONTADO}
            lidos = [(selecao.segurar(lido, em_conferencia - na_pasta), caminho) for lido, caminho in lidos]
            pasta = Lido("", "", {i.id: i for p in publicados for i in p.itens}, {}, {}, 0, 0, ())
            divergem = selecao.em_conflito([*todos, *vistas_na_coleta, pasta], abertas)
            lidos += [(presa, caminho) for copia, caminho in copias
                      if (presa := selecao.segurar(copia, divergem)).divergentes]
        fontes = {p.origem: a["caminho"] for p, a in atuais.items()} | {lido.sha256: caminho for lido, caminho in lidos}
        abertos = {} if recalculo else {lido.sha256: lido for lido, _ in lidos}  # no recálculo, cada um só tem a nota escolhida
        conferencias: dict[str, list[dict]] = {}
        presas: dict[str, set[str]] = {}
        for lido, caminho in lidos:
            antes_dele = publicados
            decisao, presos = self._receber(mes, publicados, lido, abertas, fontes, abertos, fora)
            if presos and recalculo:
                raise _ZipPreso(presos)
            if presos:
                presas.setdefault(lido.servico, set()).update(presos)
            publicados = decisao.publicados
            donos = {(item.id, item.versao): p for p in antes_dele for item in p.itens} if decisao.em_conferencia else {}
            for i, vistas in decisao.em_conferencia.items():
                abertas[i] = Conferencia(vistas)
                for v in vistas:
                    if (i, v.versao) not in versoes:
                        dono = donos.get((i, v.versao))
                        versoes[i, v.versao] = (_versao(v, dono.origem, fontes[dono.origem], dono.servico) if dono
                                                else _versao(v, lido.sha256, caminho, lido.servico))
                conferencias[i] = [versoes[i, v.versao] for v in vistas]
        publicados = tuple(p for p in publicados if p in atuais or not (p.solto and fora(p.itens[0].id)))  # a do ZIP que se desfez
        conferencias = {i: self._com_campos(mes, vistas, abertos) for i, vistas in conferencias.items()}

        ausentes = dict(mes.d["ausentes"])
        for servico in () if not pedido else {lido.servico for lido, _ in trazidos if any(i.startswith("nota:") for i in (*lido.itens, *lido.divergentes))} - {*incompletos, *mes.d["ja_refeitos"]}:
            vieram = {i for lido, _ in trazidos if lido.servico == servico for i in (*lido.itens, *lido.divergentes)}
            faltam = {i.id for p in atuais if p.servico == servico for i in p.itens if i.id.startswith("nota:")} - vieram
            ausentes.pop(servico, None)
            if faltam:
                ausentes[servico] = len(faltam)

        avisos = {**mes.d["avisos"], **avisos}
        if monitor:  # um lote não responde pelos anteriores: só resolve as que trouxe
            for lido, _ in lidos:
                presas.setdefault(lido.servico, set()).update({*avisos.get(lido.servico, {}).get("presas", ())} - {*lido.itens})
        avisos |= {servico: {**{k: v for k, v in avisos.get(servico, {}).items() if k != "presas"}, **({"presas": sorted(ids)} if ids else {})}
                   for servico, ids in presas.items()}
        antes, agora = ({i.id: i for p in ps for i in p.itens} for ps in (atuais, publicados))
        for servico, a in avisos.items():  # a que mudou, saiu ou foi cancelada não espera mais versão nenhuma
            if a.get("presas"):
                ficam = [i for i in a["presas"] if agora.get(i) == antes.get(i) and i not in resolvidas and not fora(i)]
                avisos[servico] = {**{k: v for k, v in a.items() if k != "presas"}, **({"presas": ficam} if ficam else {})}
        avisos["monitor"] = self._do_monitor(mes, publicadas, trazidos, publicados, saem_por, canceladas, ja_dizem, antes)
        avisos = {servico: a for servico, a in avisos.items() if a}
        ficam = [atuais[p] for p in publicados if p in atuais and atuais[p]["id"] not in apagados]
        novos = [p for p in publicados if p not in atuais or atuais[p]["id"] in apagados]
        vivos = {i: a for i, a in docs.items() if a["id"] not in apagados}
        docs_novos = self._documentos(mes, vivos, documentos, antes, publicados, abertas, avisos, ausentes,
                                      lambda i: self._gerar_dacte(mes, i, publicados, fontes))
        docs_ficam = [vivos[i] for i, d in docs_novos.items() if i in vivos and (d is None or vivos[i]["origem"] == d.sha256)]
        ids_dos_docs = {a["id"] for a in docs_ficam}
        docs_novos = [d for i, d in docs_novos.items() if d and (i not in docs or docs[i]["id"] not in ids_dos_docs)]
        ficam += docs_ficam
        ids_que_ficam = {a["id"] for a in ficam}
        saem = [a for a in publicadas if a["id"] not in ids_que_ficam]
        # pasta aberta por um monitor: a decisão marca o acervo do ATF como levado, mesmo sem mudar nada
        so_a_marca = pedido and bool(mes.d["versao"]) and mes.competencia.endswith("-01") and mes.sem_acervo_do_atf
        if (not (recalculo or novos or docs_novos or saem or conferencias or so_a_marca)
                and (ausentes, avisos) == (mes.d["ausentes"], mes.d["avisos"])):
            return None
        nomes = {a["nome"].lower() for a in ficam}
        entram = [self._linha(mes, p, fontes[p.origem], abertos, saem, nomes) for p in novos]
        entram += [self._linha_do_documento(mes, d, docs.get(d.id)) for d in docs_novos]
        for linha, id_ in zip(entram, self.drive.novos_ids(len(entram)), strict=True):
            linha["drive_id"] = id_  # o banco usa o do arquivo antigo quando há troca
        trocados = {linha.get("substitui") for linha in entram}
        com_motivo = [{"sai": a["id"], "motivo": motivo} for a in saem if a["id"] not in trocados
                      and (motivo := saem_por.get(a["id"]) or ("cancelada" if any(fora(i["id"]) for i in a["itens"]) else ""))]
        return {"p_arquivos": [{"id": a["id"]} for a in ficam] + com_motivo + entram, "p_conferencias": conferencias, "p_ausentes": ausentes,
                "p_sem_original": sem_original, "p_avisos": avisos}

    @staticmethod
    def _do_monitor(mes: _Mes, publicadas: list[dict], trazidos: list[tuple[Lido, str]], publicados: Sequence[Publicado], saem_por: dict[str, str],
                    canceladas: set[str], ja_dizem: set[str], na_pasta: Mapping[str, Item]) -> dict:
        """O que o aviso do mês guarda do monitor: as canceladas que estiveram na pasta, vieram no pedido ou esperavam a escolha da LotiVisse,
        quais delas a empresa emitiu, as que foram para a pasta de outra inscrição e o primeiro valor da NFC-e que mudou de valor. Se a cancelada saiu ou continua num ZIP se vê na hora
        de escrever o aviso."""
        antes = mes.d["avisos"].get("monitor", {})
        # chave -> serviço em que veio: pelo CNPJ não dá, na transferência entre inscrições ele é o mesmo dos dois lados
        vistas = {chave_de(i): c["versoes"][0]["servico"] for i, c in mes.d["conferencias"].items() if c["vale"] is None}
        vistas |= {chave_de(i): lido.servico for lido, _ in trazidos for i in (*lido.itens, *lido.divergentes)}
        vistas |= {chave_de(i["id"]): a["servico"] for a in publicadas for i in a["itens"]}
        avisadas = {*antes.get("canceladas", ()), *(vistas.keys() & canceladas)} - ja_dizem
        emitidas = {c for c in avisadas if (vistas[c] in EMITIDAS if c in vistas else c in antes.get("emitidas", ()))}
        saem = {chave_de(a["itens"][0]["id"]) for a in publicadas if saem_por.get(a["id"]) == "outra_inscricao"}
        agora = {i.id: i for p in publicados for i in p.itens}
        aqui = {chave_de(i) for i in agora}
        valores = {chave_de(i): v.valor for i, v in na_pasta.items() if v.qualidade == selecao.MONTADO} | antes.get("valor", {})
        valores = {c: v for c, v in valores.items() if c not in canceladas and None not in (v, (novo := agora.get(f"nota:{c}")) and novo.valor) and v != novo.valor}
        outra = {c: nome for c, nome in ({**antes.get("outra", {}), **{c: mes.d["em_outra"][c] for c in saem}}).items() if c not in aqui}
        return {k: v for k, v in {"canceladas": sorted(avisadas), "emitidas": sorted(emitidas), "outra": outra, "valor": valores}.items() if v}

    def _sem_devolver(self, mes: _Mes, lidos: list[tuple[Lido, str]], publicadas: list[dict],
                      abertas: dict[str, Conferencia]) -> list[tuple[Lido, str]]:
        """O acervo que vai de carona não é pedido de novo: a nota que o monitor entregou e o escritório tirou da pasta não volta por ele.
        A versão melhor é novidade, e vai; a que diverge abre a conferência, sem ir para a pasta."""
        de_carona = {i for lido, caminho in lidos if caminho in mes.carona for i in lido.itens}
        linhas = [a for a in publicadas if de_carona & {i["id"] for i in a["itens"]}]
        apagados = self._apagados(mes, linhas) if linhas else set()
        tiradas = {i.id: i for a in linhas if a["id"] in apagados for i in _publicado(a).itens if i.id in de_carona}
        saida = []
        for lido, caminho in lidos:
            if caminho in mes.carona:
                como = {i: selecao.comparar(tiradas[i], v, abertas.get(i)) for i, v in lido.itens.items() if i in tiradas}
                lido = selecao.segurar(lido, {i for i, c in como.items() if c == "divergente"})
                lido = selecao.sem(lido, lambda i, como=como: como.get(i) in ("igual", "pior"))
            saida.append((lido, caminho))
        return saida

    def _receber(self, mes: _Mes, publicados: Sequence[Publicado], lido: Lido, abertas: dict[str, Conferencia],
                 fontes: dict[str, str], abertos: dict[str, Lido], fora: Callable[[str], bool]) -> tuple[selecao.Decisao, set[str]]:
        """`selecao.receber`, sem desfazer ZIP de que não dá para tirar as notas: perdido no servidor e alterado no Drive. A nota igual
        que está em outro arquivo do mês no servidor, inclusive o do pedido, serve. Se faltar alguma, o ZIP fica, e só as que o desfariam esperam: são as devolvidas.
        A que vai sair de qualquer jeito (`fora`) não faz falta."""
        presos: set[str] = set()
        while True:
            decisao = selecao.receber(publicados, lido, abertas)
            inteiros, trocas, faltam = {p.origem: p for p in publicados if not p.solto}, {}, []
            for p in decisao.publicados:
                if not p.solto or p in publicados or p.origem not in inteiros or fora(p.itens[0].id) or self._abre(mes, inteiros[p.origem], fontes, abertos):
                    continue
                item, = p.itens
                outro = next((o for o in self._do_mes(mes, inteiros[p.origem], fontes, abertos) if item.id in o.itens
                              and selecao.comparar(item, o.itens[item.id], abertas.get(item.id)) == "igual"), None)
                if outro:
                    trocas[p] = Publicado(outro.sha256, outro.servico, True, (outro.itens[item.id],))
                else:
                    faltam.append(inteiros[p.origem])
            if not faltam:
                return dataclasses.replace(decisao, publicados=tuple(trocas.get(p, p) for p in decisao.publicados)), presos
            ficam = {i.id for p in decisao.publicados for i in p.itens if p.origem == lido.sha256}
            novos = ficam & {i.id for p in faltam for i in p.itens}
            presos |= novos
            lido = selecao.sem(lido, novos.__contains__)

    def _do_mes(self, mes: _Mes, p: Publicado, fontes: dict[str, str], abertos: dict[str, Lido]) -> Iterator[Lido]:
        """Os outros arquivos do mês no servidor, abertos um a um."""
        pasta = self.raiz.joinpath(*PurePosixPath(fontes[p.origem]).parts[:6])
        for arquivo in sorted(pasta.rglob("*")) if pasta.is_dir() else ():
            if arquivo.suffix.lower() not in (".zip", ".gz", ".xml") or arquivo.is_symlink() or not arquivo.is_file():
                continue
            dados, caminho = arquivo.read_bytes(), arquivo.relative_to(self.raiz).as_posix()
            sha = hashlib.sha256(dados).hexdigest()
            try:
                abertos[sha] = abertos.get(sha) or self._reabrir(mes, dados, caminho, p.servico)
            except selecao.Ilegivel:
                continue
            fontes.setdefault(sha, caminho)
            yield abertos[sha]

    def _abre(self, mes: _Mes, p: Publicado, fontes: dict[str, str], abertos: dict[str, Lido]) -> bool:
        if p.origem not in abertos:
            try:
                abertos[p.origem] = self._reabrir(mes, self._original(mes, fontes[p.origem], p.origem), fontes[p.origem], p.servico)
            except Pendente:
                return False
        return True

    def _com_campos(self, mes: _Mes, versoes: list[dict], abertos: dict[str, Lido]) -> list[dict]:
        """As versões com os campos em que diferem, para quem vai escolher. Só se calcula quando chega versão nova."""
        if all("campos" in v for v in versoes):
            return versoes
        xmls: list[bytes | None] = []
        for v in versoes:
            try:
                lido = abertos.get(v["origem"]) or self._reabrir(mes, self._original(mes, v["caminho"], v["origem"]), v["caminho"], v["servico"])
                xmls.append(lido.xml(selecao.do_banco(v)))
            except (Pendente, selecao.Ilegivel, KeyError) as erro:
                log.warning("Versão em conferência sem o XML para comparar: %s", erro)
                xmls.append(None)
        return [{**v, "campos": campos} for v, campos in zip(versoes, selecao.diferencas(xmls), strict=True)]

    @staticmethod
    def _documentos(mes: _Mes, docs: dict[str, dict], recebidos: Sequence[Documento], antes: dict[str, Item],
                    publicados: Sequence[Publicado], abertas: dict[str, Conferencia], avisos: dict,
                    ausentes: dict, gerar: Callable[[Item], Documento | None]) -> dict[str, Documento | None]:
        """Os documentos com que a pasta fica: os do pedido, os que já estavam (nulo) e o aviso. O PDF do CT-e só fica com a
        nota de que ele foi tirado, autorizada, sem cancelamento e fora de conferência (PO-78-22)."""
        agora = {i.id: i for p in publicados for i in p.itens}
        em_conferencia = {i for i, c in abertas.items() if c.vale is None}
        cancelados = {i.id.split(":")[1] for i in agora.values() if selecao.cancela(i)}

        def tem_dacte(chave: str) -> bool:
            nota = agora.get(f"nota:{chave}")
            return (nota is not None and nota.situacao in selecao.AUTORIZADA and nota.id not in em_conferencia
                    and chave not in cancelados)

        def mesma_nota(chave: str) -> bool:
            return selecao.comparar(antes[f"nota:{chave}"], agora[f"nota:{chave}"]) == "igual"
        ficam: dict[str, Documento | None] = {d.id: d for d in recebidos if not d.id.startswith("doc:dacte:") or tem_dacte(d.id[10:])}
        for i in docs:
            if i not in ficam and i != AVISO and (not i.startswith("doc:dacte:") or tem_dacte(i[10:]) and mesma_nota(i[10:])):
                ficam[i] = None
        for i, nota in agora.items():  # depois de uma conferência, a coleta não sabe qual versão vale: o PDF sai do XML da pasta
            if i in abertas and arquivos.GERAR_PDF and i[25:27] == "57" and tem_dacte(chave := i[5:]):
                id_ = f"doc:dacte:{chave}"
                ficam.pop(id_, None)
                if id_ in docs and mesma_nota(chave):
                    ficam[id_] = None
                elif documento := gerar(nota):
                    ficam[id_] = documento
        sem_pdf = [c for i in agora if i.startswith("nota:") and (c := i[5:])[20:22] == "57" and tem_dacte(c)
                   and f"doc:dacte:{c}" not in ficam] if arquivos.GERAR_PDF else []
        do_monitor = avisos.get("monitor", {})
        canceladas = [{"chave": c, "valor": mes.d.get("canceladas", {}).get(c, {}).get("valor"), "propria": c in do_monitor.get("emitidas", ()),
                       "no_zip": f"nota:{c}" in agora} for c in do_monitor.get("canceladas", ())]
        texto = aviso_pasta.texto(mes.d["nome"], mes.competencia, {i: i in agora for i in em_conferencia}, avisos, ausentes, sem_pdf,
                                  canceladas, do_monitor.get("outra", {}),
                                  {c: (v, agora[f"nota:{c}"].valor) for c, v in do_monitor.get("valor", {}).items()})
        if texto:
            ficam[AVISO] = Documento(AVISO, "", aviso_pasta.NOME, "aviso", "aviso", texto.encode("utf-8-sig"), texto)
        return ficam

    def _gerar_dacte(self, mes: _Mes, nota: Item, publicados: Sequence[Publicado], fontes: dict[str, str]) -> Documento | None:
        """O PDF da versão que está na pasta. Nulo: o XML não está ao alcance ou a biblioteca não o desenha."""
        dono = next(p for p in publicados if nota in p.itens)
        pdf = self._pdf(mes, nota, fontes[dono.origem], dono.origem, dono.servico)
        return _documento(dono.servico, f"{arquivos.PASTA_PDF}/{nota.id[5:]}.pdf", pdf) if pdf else None

    def _pdf(self, mes: _Mes, nota: Item, caminho: str, origem: str, servico: str) -> bytes | None:
        try:
            dados = self._original(mes, caminho, origem)
        except Pendente:
            return None
        return pdf_fiscal.gerar(self._reabrir(mes, dados, caminho, servico).xml(nota), "57")

    def _refazer_pdf(self, mes: _Mes, a: dict) -> bytes | None:
        """O PDF do CT-e que se perdeu entre a decisão e o envio. Gerado de novo, os bytes são outros, e o banco passa a esperar
        estes. Nulo: sem o XML não há PDF, e a decisão seguinte o conta como ausente no aviso."""
        nota = f"nota:{a['itens'][0]['id'][10:]}"
        dono = next((b for b in mes.no_estado("publicada", "criar") if any(i["id"] == nota for i in b["itens"])), None)
        pdf = dono and self._pdf(mes, next(Item(**i) for i in dono["itens"] if i["id"] == nota), dono["caminho"], dono["origem"], dono["servico"])
        novo = {"md5": _md5(pdf), "tamanho": len(pdf), "origem": hashlib.sha256(pdf).hexdigest()} if pdf else {}
        if pdf:  # antes da troca: se a resposta do envio se perder, a passada seguinte manda este mesmo, e não um segundo
            self._separar(mes, novo["md5"], pdf)
        if not mes.rpc("xml_publicacao_pdf_refeito", p_id=a["id"], p_md5_antigo=a["md5"], p_novo=novo or None):
            raise Pendente("ocupado")
        a.update(novo)
        return pdf or None

    def _linha_do_documento(self, mes: _Mes, d: Documento, antigo: dict | None) -> dict:
        md5 = _md5(d.dados)
        self._separar(mes, md5, d.dados)
        return {"subpasta": d.subpasta, "nome": d.nome, "servico": d.servico, "origem": d.sha256, "caminho": d.caminho, "solto": False,
                "md5": md5, "tamanho": len(d.dados), "itens": [Item(d.id, d.sha256).para_banco()], "texto": d.texto,
                **({"substitui": antigo["id"]} if antigo else {})}

    def _como_volta(self, mes: _Mes, p: Publicado, a: dict, lidos: list[Lido], abertas: dict[str, Conferencia],
                    em_conferencia: set[str]) -> str:
        """De onde volta o arquivo que o escritório apagou: do pedido, se o traz por inteiro e sem dúvida; do original; ou de
        nenhum, quando o original não existe mais. Nesse caso volta só o que veio no pedido, e o resto conta como ausente."""
        if all(i.id not in em_conferencia and any(
                i.id in lido.itens and selecao.comparar(i, lido.itens[i.id], abertas.get(i.id)) in ("igual", "melhor") for lido in lidos)
               for i in p.itens):
            return "pedido"
        try:
            self._original(mes, a["caminho"], p.origem)
        except Pendente:
            return "nenhum"
        return "original"

    def _linha(self, mes: _Mes, p: Publicado, caminho: str, abertos: dict[str, Lido], saem: list[dict],
               nomes: set[str]) -> dict:
        """Um arquivo que entra. Reserva o nome em `nomes` e guarda em `abertos` o ZIP de que saem várias notas."""
        if not p.solto:
            dados, nome = self._original(mes, caminho, p.origem), PurePosixPath(caminho).name.replace("-nfce.xml", ".xml")
        else:
            if p.origem not in abertos:
                abertos[p.origem] = self._reabrir(mes, self._original(mes, caminho, p.origem), caminho, p.servico)
            dados, nome = abertos[p.origem].xml(p.itens[0]), _nome_do_solto(p.itens[0])
        ids, extensao = {i.id for i in p.itens}, PurePosixPath(nome).suffix
        # mesma forma e nada a menos: atualiza o próprio arquivo, com o nome que o escritório já conhece
        antigo = next((a for a in saem if PurePosixPath(a["nome"]).suffix == extensao and {i["id"] for i in a["itens"]} <= ids
                       and a["nome"].lower() not in nomes), None)
        if antigo:
            nome = antigo["nome"]
        base, n = nome.removesuffix(extensao), 1
        while nome.lower() in nomes:
            n += 1
            nome = f"{base} ({n}){extensao}"
        nomes.add(nome.lower())
        md5 = _md5(dados)
        self._separar(mes, md5, dados)
        return {"nome": nome, "servico": p.servico, "origem": p.origem, "caminho": caminho, "solto": p.solto, "md5": md5,
                "tamanho": len(dados), "itens": [i.para_banco() for i in p.itens], **({"substitui": antigo["id"]} if antigo else {})}

    def _apagados(self, mes: _Mes, linhas: list[dict]) -> set[str]:
        """Dos arquivos deste pedido, os que o escritório apagou. Movido ou renomeado continua entregue."""
        return {a["id"] for a in self.fora_do_lugar(mes, linhas) if self.sumiu(mes, a)}

    def fora_do_lugar(self, mes: _Mes, linhas: list[dict]) -> list[dict]:
        """Os arquivos que não estão na pasta em que foram postos: apagados, movidos, ou com a pasta inteira apagada. Custa uma listagem."""
        presentes = set()
        for subpasta in {a["subpasta"] for a in linhas}:
            pasta = mes.d["pastas"].get(PurePosixPath(self._caminho(mes), subpasta).as_posix())
            if pasta and not self._sumiu(mes, self.drive.ver(pasta)):
                presentes |= {f["id"] for f in self.drive.listar(pasta)}
        return [a for a in linhas if a["drive_id"] not in presentes]

    def sumiu(self, mes: _Mes, a: dict) -> bool:
        return self._sumiu(mes, self.drive.ver(a["drive_id"]))

    def _sumiu(self, mes: _Mes, visto: dict | None) -> bool:
        """Apagado para o escritório: não existe, está na lixeira ou saiu de baixo da pasta configurada. É o que acontece quando
        quem remove não é o dono: o arquivo, ou uma pasta acima dele, vai para a raiz do dono, fora da lixeira."""
        if visto is None or visto["lixeira"]:
            return True
        return bool(visto["pais"]) and not any(self._no_lugar(mes, pai) for pai in visto["pais"])

    def _no_lugar(self, mes: _Mes, pasta: str) -> bool:
        if pasta not in mes.no_lugar:
            configuradas, raiz_do_dono = self._topo or self._ler_topo()
            if pasta in configuradas or pasta in raiz_do_dono:
                mes.no_lugar[pasta] = pasta in configuradas
            else:  # sem ver a pasta, ou a mãe dela, não se afirma que saiu do lugar
                mes.no_lugar[pasta] = (visto := self.drive.ver(pasta)) is None or not self._sumiu(mes, visto)
        return mes.no_lugar[pasta]

    def conferir_destino(self) -> None:
        """Pendente se a pasta configurada não aparece no Drive: antes disso, nenhum pedido fica preso a ela."""
        self._topo = self._topo or self._ler_topo()

    def _ler_topo(self) -> tuple[set[str], set[str]]:
        """A pasta configurada e a raiz do dono, que com o acesso restrito só aparece como mãe dela."""
        primeira = PurePosixPath(self.destino).parts[0]
        achadas = self.drive.listar("root", primeira, so_pastas=True)
        if not achadas:
            raise Pendente("destino_ausente", f"A pasta {primeira} não aparece no Drive.")
        self._topo = {f["id"] for f in achadas}, {pai for f in achadas for pai in f["pais"]}
        return self._topo

    def _esperar_aparecer(self, id_: str) -> None:
        """O Drive diz que o identificador já foi usado e não mostra o arquivo: criado há pouco, ou apagado de vez. Só o tempo
        separa os dois, e criar outro cedo demais repetiria a nota."""
        if time.monotonic() - self._invisiveis.setdefault(id_, time.monotonic()) < INVISIVEL:
            raise Pendente("drive", "O Drive ainda não mostra o que acabou de criar.")

    # ------------------------------------------------------------------------------------------------ Drive
    def _convergir(self, mes: _Mes) -> None:
        if not mes.no_estado("criar", "retirar"):
            shutil.rmtree(self._separados(mes), ignore_errors=True)
            return
        antigos = {a["id"]: a for a in mes.no_estado("retirar")}

        def ainda_da_tempo():
            if time.monotonic() > mes.ate or mes.parar():
                raise Pendente("ocupado", "A pasta tem muitos arquivos e continua na próxima passada.")
        for a in mes.no_estado("criar"):
            ainda_da_tempo()
            self._colocar(mes, a, antigos.pop(a["substitui"], None))
        for a in antigos.values():
            ainda_da_tempo()
            self._retirar(mes, a)
        mes.ler()
        if not mes.no_estado("criar", "retirar"):
            shutil.rmtree(self._separados(mes), ignore_errors=True)

    def _colocar(self, mes: _Mes, a: dict, antigo: dict | None) -> None:
        pasta, usado = self._pasta(mes, *PurePosixPath(a["subpasta"]).parts), False
        visto = self.drive.ver(a["drive_id"])
        for _ in range(5):
            presente = not self._sumiu(mes, visto)
            if presente:
                self._exigir_md5(visto, a)
            if presente and visto["md5"] == a["md5"]:
                if not mes.rpc("xml_publicacao_confirmar", p_id=a["id"], p_md5=visto["md5"]):
                    raise Pendente("ocupado")
                return
            try:
                dados = self._bytes(mes, a)
            except Pendente:
                if not a["itens"][0]["id"].startswith("doc:dacte:"):
                    raise
                if (dados := self._refazer_pdf(mes, a)) is None:
                    return
            if visto is None and antigo is None and not usado:
                self._autorizar(mes, a)
                visto = self.drive.criar(a["drive_id"], a["nome"], pasta, dados)
                if usado := visto is None:  # uma tentativa anterior chegou lá, ou o arquivo dela já foi apagado de vez
                    visto = self.drive.ver(a["drive_id"])
                    if visto is None:
                        self._esperar_aparecer(a["drive_id"])
            elif presente and antigo and self._como_deixamos(visto, antigo, pasta):
                self._autorizar(mes, a)
                visto = self.drive.atualizar(a["drive_id"], dados)
            else:
                motivo = "apagada" if not presente else "movida" if antigo and visto["md5"] == antigo["md5"] else "alterada"
                novo, = self.drive.novos_ids(1)
                if not mes.rpc("xml_publicacao_separar", p_id=a["id"], p_drive_id=novo, p_motivo=motivo):
                    raise Pendente("ocupado")
                a["drive_id"], antigo, usado, visto = novo, None, False, None
        raise Pendente("drive", f"O Drive não confirmou {a['nome']}.")

    def _retirar(self, mes: _Mes, a: dict) -> None:
        pasta, visto = self._pasta(mes, *PurePosixPath(a["subpasta"]).parts), self.drive.ver(a["drive_id"])
        presente = not self._sumiu(mes, visto)
        if presente:
            self._exigir_md5(visto, a)
        if not presente:
            motivo = "apagada"
        elif self._como_deixamos(visto, a, pasta):
            self._autorizar(mes, a)
            self.drive.lixeira(a["drive_id"])
            motivo = ""
        else:
            motivo = "movida" if visto["md5"] == a["md5"] else "alterada"
        if not mes.rpc("xml_publicacao_retirada", p_id=a["id"], p_motivo=motivo):
            raise Pendente("ocupado")

    @staticmethod
    def _exigir_md5(visto: dict, a: dict) -> None:
        if not visto["md5"]:  # sem ele não se sabe se o arquivo é o nosso; tratar como alterado repetiria a nota
            raise Pendente("drive", f"O Drive ainda não informou o conteúdo de {a['nome']}.")

    @staticmethod
    def _como_deixamos(visto: dict, a: dict, pasta: str) -> bool:
        return visto["md5"] == a["md5"] and visto["nome"] == a["nome"] and pasta in visto["pais"]

    @staticmethod
    def _autorizar(mes: _Mes, a: dict) -> None:
        if not mes.rpc("xml_publicacao_autorizar", p_id=a["id"]):
            raise Pendente("ocupado")

    @staticmethod
    def _caminho(mes: _Mes) -> str:
        pasta = mei.PASTA_DOSSIE if mes.anual else f"{mes.competencia[5:7]}{mes.competencia[:4]}"
        return f"{ {DIA_CONSULTA: CONSULTA_NFSE, DIA_MONITOR: CONSULTA_MONITOR}.get(mes.competencia[8:], EMPRESAS)}/{mes.d['nome']}/{pasta}"

    def _pasta(self, mes: _Mes, *subpasta: str) -> str:
        """Identificador da pasta da competência, ou de uma subpasta dela, criando o que faltar."""
        pai, caminho = self._raiz_do_escritorio(mes), PurePosixPath()
        for nome in (*PurePosixPath(self._caminho(mes)).parts, *subpasta):
            caminho /= nome
            pai = self._garantir(mes, caminho.as_posix(), nome, pai)
        return pai

    def _garantir(self, mes: _Mes, caminho: str, nome: str, pai: str) -> str:
        if caminho in mes.pastas_vistas:
            return mes.pastas_vistas[caminho]
        id_, antigo = mes.d["pastas"].get(caminho), None
        for _ in range(4):
            if id_ is None:  # o identificador vai ao banco antes de a pasta existir: uma queda aqui não cria a segunda
                novo, = self.drive.novos_ids(1)
                id_ = mes.rpc("xml_pasta_drive", p_caminho=caminho, p_novo=novo, p_antigo=antigo)
                if id_ is None:
                    raise Pendente("ocupado")
            visto = self.drive.ver(id_)
            if visto is None and not self.drive.criar_pasta(id_, nome, pai):
                visto = self.drive.ver(id_)  # a tentativa anterior chegou lá, ou a pasta já foi apagada de vez
                if visto is None:
                    self._esperar_aparecer(id_)
                    id_, antigo = None, id_
                    continue
            if visto is None or not self._sumiu(mes, visto):
                mes.pastas_vistas[caminho] = id_
                return id_
            id_, antigo = None, id_  # o escritório apagou a pasta: outra no lugar
        raise Pendente("drive", f"O Drive não confirmou a pasta {caminho}.")

    def _raiz_do_escritorio(self, mes: _Mes) -> str:
        """A pasta que o escritório já recebe compartilhada. Reconhecida pelo identificador, nunca pelo nome dele."""
        if "." in mes.pastas_vistas:
            return mes.pastas_vistas["."]
        id_ = mes.d["pastas"].get(".")
        if id_ is None or self._sumiu(mes, self.drive.ver(id_)):
            pai = "root"
            for nome in (*PurePosixPath(self.destino).parts, PASTA_CONTEXTOS, "portal"):
                achadas = self.drive.listar(pai, nome, so_pastas=True)
                if len(achadas) != 1:
                    raise Pendente("drive", f"Esperada uma pasta {nome} no Drive; há {len(achadas)}.")
                pai = achadas[0]["id"]
            do_escritorio = [f for f in self.drive.listar(pai, so_pastas=True) if f["nome"].split("--")[0] == f"org_{mes.org}"]
            if len(do_escritorio) > 1:
                raise Pendente("drive", "Há mais de uma pasta deste escritório no Drive.")
            if not do_escritorio:  # escritório novo: a pasta nasce aqui, com o nome que tem na VPS
                locais = [p.name for p in (self.raiz / PASTA_CONTEXTOS / "portal").iterdir() if p.name.split("--")[0] == f"org_{mes.org}"]
                return self._garantir(mes, ".", locais[0], pai)
            id_ = mes.rpc("xml_pasta_drive", p_caminho=".", p_novo=do_escritorio[0]["id"], p_antigo=id_)
            if id_ is None:
                raise Pendente("ocupado")
        mes.pastas_vistas["."] = id_
        return id_
