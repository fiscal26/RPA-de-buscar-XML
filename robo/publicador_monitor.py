"""Spec 03, etapa 7c: as notas dos monitores na pasta que a Domínio importa, com o mesmo publicador, banco e Drive do ATF.

Não há pedido: a cada passada compara-se o que o monitor salvou com o que o banco diz que já foi tratado, e vai o que falta, em lotes
pequenos e depois de tudo o que o escritório pediu. O que ele apagou só volta se ele pedir o mês (PO-78-29 e 45). Nota cancelada sai da pasta (PO-78-43), e o que
não pôde ir fica registrado com o motivo."""
from __future__ import annotations

import logging
import math
import re
import time
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from itertools import batched
from pathlib import Path

import arquivos
import selecao
from armazenamento import PASTA_CONTEXTOS, ArmazenamentoOcupado, ContextoArmazenamento, abrir_empresa, pasta_da_competencia
from publicador_pasta import DIA_MONITOR, Documento, Pendente, PublicadorPasta, _md5, _Mes, avulso, chave_de
from selecao import Lido

log = logging.getLogger("robo")
PASSADA = 60       # segundos por passada, com o envio: o pedido do escritório vem antes
CADA = 300         # segundos até olhar de novo o escritório em que não havia nada a fazer
REVER = 3600       # o mês com algo parado é conferido de novo mesmo sem novidade
LOTE = 50          # arquivos por decisão. Cada uma relê a pasta inteira duas vezes, e o envio pode parar entre um arquivo e outro
LEITURA = 500      # arquivos abertos por vez
ESPERA_TABELA = 3 * 86400  # o monitor salva o arquivo antes de registrar a rodada: só depois disso a falta é estranha
CARTA_DE_CORRECAO, CANCELAMENTOS = "110110", ("110111", "110112")  # 110112: NFC-e trocada por outra
CANCELADAS = "Canceladas"
_EVENTO = re.compile(r"([0-9]{44})-([0-9]{6})-([0-9]{1,2})\.xml")


@dataclass(frozen=True)
class Origem:
    servico: str  # em xml_publicacoes
    pasta: str    # subpasta do mês em que o monitor salva
    tipo: str     # o do ATF: diz se a empresa tem de ser a destinatária ou a emitente
    fim: str = ".xml"  # como o nome do XML termina no servidor. Na pasta da Domínio, é sempre <chave>.xml


ORIGENS = {"nfe_recebidas": Origem("mon_recebidas", "NF-e Recebidas", "nfe_entrada"), "nfe_emitidas": Origem("mon_emitidas", "NF-e Emitidas", "nfe_saida"),
           "nfce_monitor": Origem("mon_nfce", "NFC-e Emitidas", "nfce", "-nfce.xml")}  # o PDF da NFC-e fica só no portal (PO-78-51)


class _Basta(Pendente):
    """Acabou o tempo do monitor, ou chegou um pedido: continua na próxima passada."""

    def __init__(self):
        super().__init__("ocupado", "O monitor continua na próxima passada.")


def _na_pasta(mes: _Mes) -> set[str]:
    return {i["id"] for a in mes.no_estado("publicada") for i in a["itens"]}


class _Recusada(RuntimeError):
    """O banco não aceitou a decisão, nem depois de reler tudo."""


@dataclass(frozen=True)
class _Salvo:
    """Um arquivo do monitor no servidor, para a empresa de `cnpj`."""
    origem: str
    cnpj: str
    item: str
    caminho: Path
    tamanho: int
    mtime: int


class EntregaMonitor:
    def __init__(self, publicador: PublicadorPasta):
        self.p, self._ate = publicador, 0.0
        self.ha_pedido: Callable[[], bool] = lambda: False
        self._ver_em: dict[str, float] = {}                    # escritório -> quando olhar de novo
        self._feitos: dict[tuple, tuple[str, tuple, float]] = {}  # mês -> (carimbo do banco, do disco, conferir de novo em)
        self._sem_retirada: dict[tuple[str, str], str] = {}    # (escritório, mês) -> carimbo em que não havia nota a retirar
        self._pendencias: dict[tuple, dict] = {}
        self._lidos: dict[tuple[str, Path], tuple[int, int, str, tuple[bool, str] | None]] = {}  # tamanho, data, MD5 e (é da empresa, inscrição)
        self._recusados: dict[tuple[str, str], tuple[int, float]] = {}  # (escritório, item) -> (falhas, tentar em)

    # ------------------------------------------------------------------------------------------------ passada
    def passada(self, escritorios: Iterable[str]) -> None:
        self._ate = time.monotonic() + PASSADA
        for org in sorted(escritorios, key=lambda o: self._ver_em.get(o, 0.0)):
            if self._ver_em.get(org, 0.0) > time.monotonic() or self._acabou():
                return
            espera = CADA
            try:
                with self.p._reserva(org) as reserva:
                    self._escritorio(org, reserva)
            except _Basta:
                espera = 0  # continua na próxima passada, depois dos outros
            except Exception as erro:
                self._registrar(f"Monitor do escritório {org}", erro)
            self._ver_em[org] = time.monotonic() + espera

    def _acabou(self) -> bool:
        return time.monotonic() > self._ate or self.ha_pedido()

    def _continuar(self) -> None:
        if self._acabou():
            raise _Basta

    @staticmethod
    def _registrar(onde: str, erro: Exception) -> None:
        log.warning("%s segue pendente: %s", onde, erro, exc_info=not isinstance(erro, (Pendente, OSError)))

    def _escritorio(self, org: str, reserva: str) -> None:
        """Só a falta de tempo para tudo. O defeito de um mês, ou o da busca do que sai, não para os demais. Cancelada não entra: o banco recusa."""
        try:
            meses = self.p.banco.rpc("xml_monitor_retirar_meses", p_org=org)
        except Exception as erro:
            meses = []
            self._registrar(f"Retirada de notas do escritório {org}", erro)
        for mes in meses:
            if self._sem_retirada.get((org, mes["competencia"])) != mes["carimbo"]:
                self._continuar()
                try:
                    falharam = self._retirar_do_mes(org, reserva, mes["competencia"])
                except Exception as erro:
                    self._continuar()  # se foi o tempo, é ele que se diz
                    self._registrar(f"Retirada de notas em {mes['competencia'][:7]}", erro)
                    falharam = [""]
                self._dizer((org, "retirada", "", mes["competencia"][:7]), reserva, mes["competencia"], {"falhou": falharam}, fim=True)
                if not falharam:
                    self._sem_retirada[org, mes["competencia"]] = mes["carimbo"]
        for linha in self.p.banco.rpc("xml_monitor_meses", p_org=org):
            if linha["origem"] in ORIGENS:
                self._continuar()
                try:
                    self._mes(org, reserva, linha)
                except Exception as erro:
                    self._continuar()
                    self._registrar(f"Monitor {linha['origem']} de {linha['cnpj']} em {linha['competencia'][:7]}", erro)
                    if not (isinstance(erro, Pendente) and erro.motivo == "ocupado"):
                        self._dizer((org, linha["origem"], linha["cnpj"], linha["competencia"][:7]), reserva, linha["competencia"], {"falhou": [""]}, fim=False)
                        if (pedido := linha.get("pedido")) and pedido["vencido"]:
                            self._fechar(org, reserva, pedido, {}, True)

    def _retirar_do_mes(self, org: str, reserva: str, competencia: str) -> list[str]:
        """As pastas em que não deu: a cancelada continua à vista da Domínio, e a LotiVisse precisa saber."""
        falharam = []
        for ie in self.p.banco.rpc("xml_monitor_retirar", p_org=org, p_mes=competencia):
            self._continuar()
            try:
                self._retirar(org, reserva, ie, competencia[:7])
            except Exception as erro:
                self._continuar()
                falharam.append(ie)
                self._registrar(f"Retirada de notas em {competencia[:7]} de {ie}", erro)
        return falharam

    def _abrir(self, org: str, reserva: str, ie: str, competencia: str) -> _Mes:
        mes = _Mes(self.p, org, reserva, ie, competencia)
        mes.ate, mes.parar = math.inf, self._acabou
        self.p._convergir(mes)
        return mes

    # ------------------------------------------------------------------------------------------------ o que falta entregar
    def _mes(self, org: str, reserva: str, linha: dict) -> None:
        cnpj, mes = linha["cnpj"], linha["competencia"][:7]
        k, agora = (org, linha["origem"], cnpj, mes), time.monotonic()
        contexto = ContextoArmazenamento("portal", org, linha["origem"], "cnpj", cnpj, "")
        salvos, danfes, disco = self._no_disco(contexto, mes)
        if (feito := self._feitos.get(k)) and feito[:2] == (linha["carimbo"], disco) and feito[2] > agora:
            return
        d = self.p.banco.rpc("xml_monitor_ler", p_org=org, p_reserva=reserva, p_origem=linha["origem"], p_cnpj=cnpj, p_mes=linha["competencia"])
        if d is None:
            raise Pendente("ocupado")
        parados: dict[str, list[str]] = defaultdict(list)
        esperar = False
        valem = {c for c, n in d["notas"].items() if not n["presa"] and n["situacao"] != "cancelada"}
        if de_fora := {c for c in valem if f"nota:{c}" not in salvos}:
            sem_arquivo = {c for c in de_fora if f"nota:{c}" not in d["itens"]}
            for s in self._de_outra_empresa(org, linha["origem"], cnpj, mes, de_fora):
                if s.caminho.suffix == ".pdf":  # também o da nota já entregue: o envio pode ter parado entre ela e o DANFE
                    danfes.setdefault(s.item, s)
                elif chave_de(s.item) in sem_arquivo:
                    salvos.setdefault(s.item, s)
            parados["sem_arquivo"] = [c for c in sem_arquivo if f"nota:{c}" not in salvos and d["notas"][c]["salva"]]
        for chave, nota in d["notas"].items():
            if nota["motivo"]:
                parados[nota["motivo"]].append(chave)
        devidos, avulsas = [], []  # avulsas: as cartas de correção da nota que só o ATF trouxe
        for item, s in salvos.items():
            chave = chave_de(item)
            nota = d["notas"].get(chave)
            if nota and nota["situacao"] == "cancelada" or d["itens"].get(item) == self._ler(s)[2]:
                continue
            if chave in valem:
                (devidos if f"nota:{chave}" in salvos else avulsas).append(s)
            elif item.startswith("evento:"):
                if chave[6:20] != cnpj:  # a da nota que ela emitiu é do monitor das emitidas
                    avulsas.append(s)
            elif nota is None:
                esperar = True
                if time.time() - s.mtime / 1e9 > ESPERA_TABELA:
                    parados["fora_da_tabela"].append(chave)
        por_pasta = self._repartir(org, linha["origem"], cnpj, devidos, salvos, linha["ies"], parados)
        self._dizer(k, reserva, linha["competencia"], parados, fim=False)  # a carga de um mês grande leva horas
        falhou, pedido = None, linha.get("pedido")
        for ie in sorted({*d["pastas"], *por_pasta} & {*(linha["ies"] or (*d["pastas"], *por_pasta))}):
            pasta = None
            try:
                pasta = self._abrir(org, reserva, ie, f"{mes}-01")
                na_pasta = _na_pasta(pasta)
                cartas = [s for s in avulsas if f"nota:{chave_de(s.item)}" in na_pasta]
                avulsas = [s for s in avulsas if s not in cartas]
                esperar |= self._entregar(pasta, linha["origem"], cnpj, [*por_pasta.get(ie, []), *cartas], parados)
                self._consulta(pasta, danfes)
                if pedido:
                    self._devolver(pasta, linha, d, salvos)
            except Exception as erro:
                self._continuar()
                if isinstance(erro, Pendente) and erro.motivo == "ocupado":
                    raise
                self._registrar(f"Monitor {linha['origem']} de {cnpj} em {mes}, pasta de {ie}", erro)
                entraram = _na_pasta(pasta) if pasta else set()
                parados["falhou"] += [chave_de(s.item) for s in por_pasta.get(ie, []) if s.item not in entraram] or [""]
                falhou = erro
        self._dizer(k, reserva, linha["competencia"], parados, fim=True)
        if pedido and (not falhou or pedido["vencido"]):  # a falha costuma passar: o pedido espera um dia por ela
            self._fechar(org, reserva, pedido, parados, bool(falhou))
        if not falhou:
            self._feitos[k] = (linha["carimbo"], disco, agora + REVER if self._pendencias[k] or esperar or avulsas else math.inf)

    def _dizer(self, k: tuple[str, str, str, str], reserva: str, competencia: str, parados: dict[str, list[str]], fim: bool) -> None:
        """Grava o que não foi e por quê. Antes do fim, só acrescenta: o que ainda não se conferiu continua dito."""
        pendencias = {motivo: {"quantidade": len(cs), "exemplos": sorted(filter(None, cs))[:20]} for motivo, cs in parados.items() if cs}
        ditas = self._pendencias.get(k)
        if not fim:
            pendencias = {**(ditas or {}), **pendencias}
        if ditas == pendencias or not (fim or pendencias):
            return
        if not self.p.banco.rpc("xml_monitor_pendencias_gravar", p_org=k[0], p_reserva=reserva, p_origem=k[1], p_cnpj=k[2], p_mes=competencia,
                                p_pendencias=pendencias, p_fim=fim):
            raise Pendente("ocupado")
        if fim or ditas is not None:  # sem ter lido o que o banco já dizia, só o fim diz tudo
            self._pendencias[k] = pendencias

    def _pastas(self, org: str, origem: str, mes: str) -> Iterator[Path]:
        """A pasta do mês de um monitor, em cada empresa do escritório."""
        for lugar in self._escritorio_no_disco(org, origem):
            for empresa in sorted(lugar.iterdir()):
                for nome in (mes, f"{mes[5:]}{mes[:4]}"):
                    if (pasta := empresa / nome / ORIGENS[origem].pasta).is_dir():
                        yield pasta

    def _escritorio_no_disco(self, org: str, origem: str) -> list[Path]:
        portal = self.p.raiz / PASTA_CONTEXTOS / "portal"
        return [p / origem for p in sorted(portal.iterdir()) if p.name.split("--")[0] == f"org_{org}" and (p / origem).is_dir()]

    def _de_outra_empresa(self, org: str, origem: str, cnpj: str, mes: str, chaves: set[str]) -> Iterator[_Salvo]:
        """O XML e o DANFE que outra empresa do escritório baixou (a transportadora, a autorizada): quem comprou pode só ter visto o resumo."""
        for pasta in self._pastas(org, origem, mes):
            for a in (pasta / f"{chave}{tipo}" for chave in chaves for tipo in (ORIGENS[origem].fim, ".pdf")):
                if a.is_file() and not a.is_symlink():
                    s = a.stat()
                    yield _Salvo(origem, cnpj, f"nota:{a.name[:44]}", a, s.st_size, s.st_mtime_ns)

    def _no_disco(self, contexto: ContextoArmazenamento, mes: str) -> tuple[dict[str, _Salvo], dict[str, _Salvo], tuple]:
        """As notas e cartas de correção do mês, por item, e os DANFEs, por chave. As pastas mudam de data a cada arquivo gravado nelas: é o
        que diz se vale a pena ler de novo."""
        salvos, danfes, datas = {}, {}, []
        origem = ORIGENS[contexto.origem]
        try:
            with abrir_empresa(self.p.raiz, contexto, somente_leitura=True) as empresa:
                if not any((empresa / nome).is_dir() for nome in (mes, f"{mes[5:]}{mes[:4]}")):
                    return {}, {}, ()
                pasta = pasta_da_competencia(empresa, mes) / origem.pasta
                for lugar in (pasta, pasta / "Eventos"):
                    if not lugar.is_dir():
                        continue
                    datas.append(lugar.stat().st_mtime_ns)
                    for a in lugar.iterdir():
                        if a.is_symlink() or not a.is_file():
                            continue
                        s = a.stat()
                        if lugar == pasta and re.fullmatch(r"[0-9]{44}", a.name[:44]) and a.name[44:] in (origem.fim, ".pdf"):
                            item = f"nota:{a.name[:44]}"
                            (salvos if a.suffix == ".xml" else danfes)[item] = _Salvo(contexto.origem, contexto.documento, item, a, s.st_size, s.st_mtime_ns)
                        elif lugar != pasta and (e := _EVENTO.fullmatch(a.name)) and e[2] == CARTA_DE_CORRECAO:
                            # o cancelamento vai com a nota para Canceladas; ciência e manifestação não interessam à Domínio
                            item = f"evento:{e[1]}:{e[2]}:{int(e[3])}"
                            salvos[item] = _Salvo(contexto.origem, contexto.documento, item, a, s.st_size, s.st_mtime_ns)
        except ArmazenamentoOcupado as erro:  # o monitor está gravando agora
            raise Pendente("ocupado") from erro
        except FileNotFoundError:
            return {}, {}, ()
        return dict(sorted(salvos.items())), danfes, tuple(datas)

    def _ler(self, s: _Salvo) -> tuple[int, int, str, tuple[bool, str] | None]:
        """O MD5 e de quem é a nota, guardados enquanto o arquivo não muda."""
        k = s.cnpj, s.caminho  # o caminho já diz a origem
        if (visto := self._lidos.get(k)) and visto[:2] == (s.tamanho, s.mtime):
            return visto
        dados, dono = s.caminho.read_bytes(), None
        if s.item.startswith("nota:") and s.caminho.suffix == ".xml" and (info := arquivos.ler_xml(dados)):
            tipo = ORIGENS[s.origem].tipo
            dono = arquivos._destinos(info, [arquivos.Alvo("", s.cnpj, [tipo])]) != [], info.ie_dest if tipo == "nfe_entrada" else info.ie_emit
        self._lidos[k] = (s.tamanho, s.mtime, _md5(dados), dono)
        return self._lidos[k]

    def _repartir(self, org: str, origem: str, cnpj: str, devidos: list[_Salvo], salvos: dict[str, _Salvo], ies: list[str] | None,
                  parados: dict[str, list[str]]) -> dict[str, list[_Salvo]]:
        """Inscrição -> o que vai à pasta dela. O evento segue a nota, e sem ela não vai."""
        inscricoes: dict[str, str] = {}
        for chave in dict.fromkeys(chave_de(s.item) for s in devidos):
            if not (nota := salvos.get(f"nota:{chave}")):
                continue
            if (dono := self._ler(nota)[3]) is None:
                parados["nao_abre"].append(chave)
            elif dono[0]:  # senão a empresa só transportou, ou foi autorizada a baixar o XML
                inscricoes[chave] = dono[1]
        pastas = self.p.banco.rpc("xml_monitor_pastas", p_org=org, p_cnpj=cnpj, p_notas=inscricoes, p_emitente=origem != "nfe_recebidas") if inscricoes else {}
        saida: dict[str, list[_Salvo]] = defaultdict(list)
        for s in devidos:
            chave = chave_de(s.item)
            if chave not in pastas:
                continue
            ie, motivo = pastas[chave]["ie"], pastas[chave]["motivo"]
            if ies and ie not in ies:
                continue  # o mês só foi pedido para a outra inscrição
            if motivo:
                if s.item.startswith("nota:"):
                    parados[motivo].append(chave)
            elif self._recusados.get((org, s.item), (0, 0.0))[1] > time.monotonic():
                parados["recusada"].append(chave)
            else:
                saida[ie].append(s)
        return saida

    # ------------------------------------------------------------------------------------------------ entrega
    def _entregar(self, mes: _Mes, origem: str, cnpj: str, devidos: list[_Salvo], parados: dict[str, list[str]]) -> bool:
        """Verdadeiro: ficou carta de correção à espera da nota. As cartas vão depois das notas: só com a nota na pasta."""
        orfaos = False
        notas = [s for s in devidos if s.item.startswith("nota:")]
        cartas = [s for s in devidos if s.item.startswith("evento:")]
        for parte in (*batched(notas, LEITURA), *batched(cartas, LEITURA)):
            self._continuar()
            na_pasta = _na_pasta(mes)
            if sem_nota := {s for s in parte if s.item.startswith("evento:") and f"nota:{chave_de(s.item)}" not in na_pasta}:
                parte, orfaos = [s for s in parte if s not in sem_nota], True
            lidos: list[tuple[Lido, str, str]] = []
            for s in parte:
                try:
                    dados = s.caminho.read_bytes()
                    lido = selecao.ler(dados, s.caminho.name, ORIGENS[origem].servico, mes.competencia[:7], lambda info: True)
                except FileNotFoundError:
                    continue  # mudou de lugar enquanto se lia: a pasta muda de data, e a próxima passada vê
                except selecao.Ilegivel:
                    lido = None
                if lido is None or {*lido.itens} != {s.item}:
                    parados["nao_abre"].append(chave_de(s.item))
                    continue
                lidos.append((lido, s.caminho.relative_to(self.p.raiz).as_posix(), _md5(dados)))
            ja_estao, vao = self._separar(mes, lidos)
            if ja_estao:
                self._sem_o_que_recusam(mes, origem, cnpj, ja_estao, parados, so_anotar=True)
            for lote in batched(vao, LOTE):
                self._continuar()
                self._sem_o_que_recusam(mes, origem, cnpj, lote, parados)
        return orfaos

    def _separar(self, mes: _Mes, lidos: list[tuple[Lido, str, str]]) -> tuple[list, list]:
        """O que a pasta já tem, igual ou melhor, só se anota. A versão melhor de nota que foi num ZIP que o escritório já apagou também: ele
        a importou, e desfazer o ZIP devolveria as outras (PO-78-29)."""
        na_pasta = {i["id"]: (a, selecao.do_banco(i)) for a in mes.no_estado("publicada") for i in a["itens"]}
        abertas = mes.conferencias()
        como = {}
        for lido, _, _ in lidos:
            (i, novo), = lido.itens.items()
            relacao = selecao.comparar(na_pasta[i][1], novo, abertas.get(i)) if i in na_pasta else "novo"
            como[i] = "igual" if relacao == "divergente" and i in abertas and novo in abertas[i].vistas else relacao
        zips = {a["id"]: a for i, r in como.items() if r == "melhor" and not avulso(a := na_pasta[i][0])}
        apagados = self.p._apagados(mes, list(zips.values())) if zips else set()
        ja_estao, vao = [], []
        for x in lidos:
            i, = x[0].itens
            fica = como[i] in ("igual", "pior") or como[i] == "melhor" and na_pasta[i][0]["id"] in apagados
            (ja_estao if fica else vao).append(x)
        return ja_estao, vao

    def _sem_o_que_recusam(self, mes: _Mes, origem: str, cnpj: str, lote: Sequence[tuple[Lido, str, str]], parados: dict[str, list[str]],
                           so_anotar: bool = False) -> None:
        """Um item ruim não barra os outros: o lote recusado é dividido até sobrar ele, que espera cada vez mais."""
        try:
            presas = self._decidir(mes, origem, cnpj, lote, so_anotar)
        except (Pendente, OSError):
            raise
        except Exception as erro:
            # se foi o banco que caiu, falha de novo aqui, e nenhuma nota leva a culpa. Nem se a rota fechou no meio do lote
            mes.ler()
            if self.p.banco.rpc("xml_monitor_ler", p_org=mes.org, p_reserva=mes.reserva, p_origem=origem, p_cnpj=cnpj, p_mes=mes.competencia) is None:
                raise Pendente("ocupado", "A rota do monitor foi pausada.") from erro
            if len(lote) > 1:
                for metade in (lote[:len(lote) // 2], lote[len(lote) // 2:]):
                    self._continuar()
                    self._sem_o_que_recusam(mes, origem, cnpj, metade, parados, so_anotar)
                return
            item, = lote[0][0].itens
            falhas = self._recusados.get((mes.org, item), (0, 0.0))[0] + 1
            self._recusados[mes.org, item] = falhas, time.monotonic() + min(86400, REVER * 2 ** min(falhas - 1, 5))
            parados["recusada"].append(chave_de(item))
            log.warning("A nota do monitor %s não entrou na pasta de %s: %s", item, mes.ie, erro, exc_info=not isinstance(erro, _Recusada))
            return
        parados["zip_perdido"] += [chave_de(i) for i in presas]
        for lido, _, _ in lote:
            for i in lido.itens:
                self._recusados.pop((mes.org, i), None)

    def _decidir(self, mes: _Mes, origem: str, cnpj: str, lote: Sequence[tuple[Lido, str, str]], so_anotar: bool = False) -> set[str]:
        """Põe o lote na pasta e anota o que foi tratado, na mesma decisão. Devolve as que esperam porque o ZIP em que estão não abre mais."""
        servico, md5s = ORIGENS[origem].servico, {i: md5 for lido, _, md5 in lote for i in lido.itens}
        for _ in range(3):
            if so_anotar:  # a pasta já tem: só se decide de novo se o aviso ainda diz que falta
                no_aviso = md5s.keys() & {i for a in mes.d["avisos"].values() for i in a.get("presas", ())}
                decisao = self.p.calcular(mes, [], monitor=True, resolvidas=no_aviso) if no_aviso else None
            else:
                decisao = self.p.calcular(mes, [(lido, caminho) for lido, caminho, _ in lote], monitor=True)
            avisos = decisao["p_avisos"] if decisao else mes.d["avisos"]
            presas = set() if so_anotar else {*avisos.get(servico, {}).get("presas", ())} & {*md5s}
            ficam = {a["id"] for a in decisao["p_arquivos"] if "id" in a} if decisao else set()
            na_pasta = {i["id"] for a in mes.no_estado("publicada") if not decisao or a["id"] in ficam for i in a["itens"]}
            na_pasta |= {i["id"] for a in (decisao["p_arquivos"] if decisao else ()) for i in a.get("itens", ())}
            itens = [{"origem": origem, "cnpj": cnpj, "item": i, "md5": md5, "destino": "pasta" if i in na_pasta else "conferencia"}
                     for i, md5 in md5s.items() if i not in presas]
            if self._gravar(mes, decisao, itens):
                return presas
        raise _Recusada("o banco recusou a decisão")

    def _gravar(self, mes: _Mes, decisao: dict | None, itens: list[dict]) -> bool:
        if decisao is None and not itens:
            return True
        gravou = mes.rpc("xml_pasta_decidir_monitor", p_pasta=mes.d["pasta_id"], p_competencia=mes.competencia, p_versao=mes.d["versao"],
                         p_itens=itens, **(decisao or {"p_arquivos": None}))
        if decisao is not None or not gravou:
            mes.ler()
            self.p._convergir(mes)
        return gravou

    # ------------------------------------------------------------------------------------------------ "Entregar este mês" (PO-78-45)
    def _fechar(self, org: str, reserva: str, pedido: dict, parados: dict[str, list[str]], incompleto: bool) -> None:
        """`incompleto`: o prazo acabou com falha. O que não se conferiu não tem número: a tela diz para pedir de novo."""
        if not self.p.banco.rpc("xml_monitor_pedido_fechar", p_org=org, p_reserva=reserva, p_pedido=pedido["id"], 
                                p_pendentes=len({c for cs in parados.values() for c in cs if c}), p_incompleto=incompleto):
            raise Pendente("ocupado")

    def _devolver(self, mes: _Mes, linha: dict, d: dict, salvos: dict[str, _Salvo]) -> None:
        """Traz de volta o que o escritório apagou do que este monitor entregou no mês, com o DANFE e o que está em Canceladas. Só o que foi publicado antes
        do pedido: o que chegou depois, ele pode já ter importado e tirado. O que veio do ATF só se conta, porque volta com pedido do ATF."""
        pedido, servico = linha["pedido"], ORIGENS[linha["origem"]].servico
        feito, em = {"vistos": {}, "no_atf": 0, "nao_voltaram": 0} | pedido["andamento"], datetime.fromisoformat(pedido["em"])
        for lugar in (mes, self._abrir(mes.org, mes.reserva, mes.ie, f"{mes.competencia[:7]}-{DIA_MONITOR}")):
            onde = f"{mes.ie}:{lugar.competencia}"

            def desta(a: dict, lugar: _Mes = lugar) -> int:
                """Quantas notas do arquivo são deste monitor."""
                chaves = {re.sub(r".*?([0-9]{44}).*", r"\1", i["id"]) for i in a["itens"]}
                if a["texto"] is None and not a["servico"].startswith("mon_"):  # a cancelada não volta para a pasta nem com a coleta
                    chaves -= {*lugar.d.get("canceladas", ())} | {chave_de(i["id"]) for i in a["itens"] if i["situacao"] in selecao.CANCELADA}
                return len(chaves) if a["servico"] == servico else 1 if a["texto"] is not None and lugar is mes else len(chaves & d["notas"].keys())
            linhas = [a for a in lugar.no_estado("publicada") if a["ordem"] > feito["vistos"].get(onde, 0) and datetime.fromisoformat(a["publicada_em"]) < em and desta(a)]
            for lote in batched(self.p.fora_do_lugar(lugar, linhas) if linhas else (), LOTE):
                self._continuar()
                apagados = [a for a in lote if self.p.sumiu(lugar, a)]
                do_atf = [a for a in apagados if a["texto"] is None and not a["servico"].startswith("mon_")]
                feito["no_atf"] += sum(map(desta, do_atf))
                feito["nao_voltaram"] += self._voltar(lugar, [a for a in apagados if a not in do_atf], linha, d, salvos)
                if lugar.trocas:  # terminada a devolução, vale só o que o banco diz
                    lugar.trocas = {}
                    lugar.ler()
                feito["vistos"][onde] = lote[-1]["ordem"]
                if not lugar.rpc("xml_monitor_pedido_andar", p_pedido=pedido["id"], p_andamento=feito):
                    raise Pendente("ocupado")

    def _voltar(self, mes: _Mes, apagados: Sequence[dict], linha: dict, d: dict, salvos: dict[str, _Salvo]) -> int:
        """Quantos não voltaram. Como na entrega, um arquivo ruim não barra os outros."""
        tem = [a for a in apagados if a["texto"] is not None or self._com_original(mes, a, salvos)]
        if not tem:
            return len(apagados)
        ids, itens = {a["id"] for a in tem}, []
        try:
            for _ in range(3):
                if mes.competencia.endswith("-01"):
                    decisao = self._sem_barrar(lambda: self.p.calcular(mes, [], monitor=True, voltam=ids))
                    itens = [{"origem": linha["origem"], "cnpj": linha["cnpj"], "item": i["id"], "md5": d["itens"].get(i["id"], x["md5"]), "destino": "pasta"}
                             for x in decisao["p_arquivos"] if x.get("servico") == ORIGENS[linha["origem"]].servico for i in x["itens"]]
                else:
                    decisao = self._sem_barrar(lambda: self._da_consulta(mes, [Documento(a["itens"][0]["id"], a["subpasta"], a["nome"], a["servico"], a["caminho"],
                                                                self.p.original(mes, a)) for a in tem], {}, mes.d["avisos"]))
                if self._gravar(mes, decisao, itens):
                    return len(apagados) - len(tem)
            raise _Recusada("o banco recusou a devolução")
        except (Pendente, OSError):
            raise
        except Exception as erro:
            mes.ler()  # se foi o banco que caiu, falha de novo aqui
            if len(tem) == 1:
                log.warning("O arquivo %s não voltou para a pasta de %s: %s", tem[0]["nome"], mes.ie, erro, exc_info=not isinstance(erro, _Recusada))
                return len(apagados)
            faltam = len(apagados) - len(tem)
            for metade in (tem[:len(tem) // 2], tem[len(tem) // 2:]):
                self._continuar()
                faltam += self._voltar(mes, metade, linha, d, salvos)
            return faltam

    @staticmethod
    def _sem_barrar(decidir: Callable[[], dict | None]) -> dict | None:
        """O arquivo cujo original some enquanto se decide é um arquivo ruim como os outros: só ele fica."""
        try:
            return decidir()
        except Pendente as erro:
            if erro.motivo == "original_ausente":
                raise _Recusada(str(erro)) from erro
            raise

    def _com_original(self, mes: _Mes, a: dict, salvos: dict[str, _Salvo]) -> bool:
        """O arquivo que foi à pasta ainda existe, no servidor ou na lixeira do Drive. Senão, serve o que o monitor tem hoje da mesma nota."""
        try:
            return bool(self.p.original(mes, a))
        except Pendente:
            if not (s := salvos.get(a["itens"][0]["id"])):
                return False
        caminho = s.caminho.relative_to(self.p.raiz).as_posix()
        try:
            lido = selecao.ler(dados := s.caminho.read_bytes(), s.caminho.name, a["servico"], mes.competencia[:7], lambda info: True)
        except (selecao.Ilegivel, FileNotFoundError):
            return False
        if {*lido.itens} != {s.item} or selecao.comparar(selecao.do_banco(a["itens"][0]), lido.itens[s.item], None) not in ("igual", "melhor"):
            return False
        mes.trocas[a["id"]] = {"origem": lido.sha256, "caminho": caminho, "md5": _md5(dados), "itens": [lido.itens[s.item].para_banco()]}
        a |= mes.trocas[a["id"]]  # a decisão parte daqui, também depois de reler o mês
        return True

    # ------------------------------------------------------------------------------------------------ canceladas e consulta
    def _retirar(self, org: str, reserva: str, ie: str, competencia: str) -> None:
        """Tira a cancelada e a que é de outra inscrição, atualiza o aviso e leva o XML da cancelada para Canceladas."""
        mes = self._abrir(org, reserva, ie, f"{competencia}-01")
        for _ in range(3):
            if self._gravar(mes, self.p.calcular(mes, [], monitor=True), []):
                self._consulta(mes, {})
                return
        raise _Recusada("o banco recusou a retirada")

    def _que_saiu(self, mes: _Mes, chave: str) -> Documento | None:
        """A cópia que saiu da pasta, lida da lixeira do Drive: pode ser a única, se o servidor já não tem o arquivo."""
        copia = mes.d["canceladas"].get(chave, {}).get("copia")
        if not copia or (dados := self.p.drive.baixar(copia["drive_id"])) is None or _md5(dados) != copia["md5"]:
            return None
        return Documento(f"doc:{CANCELADAS}/{chave}.xml", CANCELADAS, f"{chave}.xml", "mon_consulta", copia["caminho"], dados)

    def _consulta(self, mes: _Mes, danfes: dict[str, _Salvo]) -> None:
        """Consulta Monitor Fiscal/<pasta>/<mês>: o DANFE das notas do monitor que estão na pasta e, em Canceladas, o XML das que o aviso cita."""
        do_monitor = mes.d["avisos"].get("monitor", {})
        canceladas, outra = {*do_monitor.get("canceladas", ())}, {*do_monitor.get("outra", ())}
        na_pasta = _na_pasta(mes)
        danfes = {i: s for i, s in danfes.items() if i in na_pasta and chave_de(i) not in canceladas}
        if not (danfes or canceladas or outra):
            return
        consulta = self._abrir(mes.org, mes.reserva, mes.ie, f"{mes.competencia[:7]}-{DIA_MONITOR}")
        atuais = {a["itens"][0]["id"]: a for a in consulta.no_estado("publicada")}
        # no monitor se procura sempre: o cancelamento, e até o XML, podem chegar depois. No ATF, uma vez só, porque é preciso abrir os ZIPs
        sem_xml = {*consulta.d["avisos"].get("monitor", {}).get("sem_xml", ())}
        faltam = {c for c in canceladas if f"doc:{CANCELADAS}/{c}.xml" not in atuais}
        entram = [(f"doc:{s.caminho.name}", s) for s in danfes.values()
                  if atuais.get(f"doc:{s.caminho.name}", {}).get("md5") != self._ler(s)[2]]
        achados = self._procurar(mes, canceladas, faltam - sem_xml) if canceladas else {}
        sem_achar, falha = {c for c in faltam if f"{c}.xml" not in {d.nome for d in achados[c]}}, None
        for c in sorted(sem_achar - sem_xml):
            try:
                if copia := self._que_saiu(mes, c):
                    achados[c].append(copia)
                    sem_achar.remove(c)
            except OSError as erro:  # o Drive não entregou agora: as outras seguem, e esta é tentada de novo
                falha = erro
                sem_achar.remove(c)
        sem_xml = sem_achar
        entram = [d for c in sorted(achados) for d in achados[c] if d.id not in atuais] + entram
        saem = {}
        for id_, a in atuais.items():
            chave = a["nome"].partition(".")[0]
            if a["subpasta"] != CANCELADAS and (motivo := "cancelada" if chave in canceladas else "outra_inscricao" if chave in outra else ""):
                saem[id_] = motivo
        novos = {"monitor": {"sem_xml": sorted(sem_xml)}} if sem_xml else {}
        lotes: list[tuple] = [*batched(entram, LOTE)] or ([()] if saem or novos != consulta.d["avisos"] else [])
        for lote in lotes:
            self._continuar()
            for _ in range(3):
                if self._gravar(consulta, self._da_consulta(consulta, lote, saem, novos), []):
                    break
            else:
                raise _Recusada("o banco recusou a consulta")
        if falha:
            raise falha

    def _da_consulta(self, consulta: _Mes, lote: Sequence, saem: dict[str, str], avisos: dict) -> dict:
        atuais = {a["itens"][0]["id"]: a for a in consulta.no_estado("publicada")}
        documentos = [x if isinstance(x, Documento) else Documento(x[0], "", x[1].caminho.name, "mon_consulta",
                                                                  x[1].caminho.relative_to(self.p.raiz).as_posix(), x[1].caminho.read_bytes()) for x in lote]
        entram = [self.p._linha_do_documento(consulta, d, atuais.get(d.id)) for d in documentos]
        for linha, id_ in zip(entram, self.p.drive.novos_ids(len(entram)), strict=True):
            linha["drive_id"] = id_
        novos = {d.id for d in documentos}
        return {"p_arquivos": [{"sai": a["id"], "motivo": saem[i]} if i in saem else {"id": a["id"]} for i, a in atuais.items() if i not in novos] + entram,
                "p_avisos": avisos}

    def _procurar(self, mes: _Mes, chaves: set[str], no_atf: set[str]) -> dict[str, list[Documento]]:
        """O XML, o evento de cancelamento e o DANFE das canceladas: do monitor de qualquer empresa do escritório ou, para as de `no_atf` que
        nenhum tem, do que o ATF mandou para esta."""
        saida: dict[str, list[Documento]] = defaultdict(list)

        def achou(chave: str, nome: str, a: Path, dados: bytes) -> None:
            if nome not in {d.nome for d in saida[chave]}:
                saida[chave].append(Documento(f"doc:{CANCELADAS}/{nome}", CANCELADAS, nome, "mon_consulta", a.relative_to(self.p.raiz).as_posix(), dados))
        for origem in ORIGENS:
            for pasta in self._pastas(mes.org, origem, mes.competencia[:7]):
                eventos = (pasta / "Eventos").iterdir() if (pasta / "Eventos").is_dir() else ()
                for a in (*(pasta / f"{c}{tipo}" for c in sorted(chaves) for tipo in (ORIGENS[origem].fim, ".pdf")),
                          *sorted(a for a in eventos if (e := _EVENTO.fullmatch(a.name)) and e[1] in chaves and e[2] in CANCELAMENTOS)):
                    if a.is_file() and not a.is_symlink():
                        achou(a.name[:44], a.name.replace("-nfce.xml", ".xml"), a, a.read_bytes())
        if faltam := {c for c in no_atf if f"{c}.xml" not in {d.nome for d in saida[c]}}:
            for a in self._do_atf(mes):
                try:
                    lido = selecao.ler(a.read_bytes(), a.name, "", mes.competencia[:7], lambda info: True)
                except selecao.Ilegivel:
                    continue
                for i, dados in (*lido.xmls.items(), *((i, x) for (i, _), x in lido.xmls_divergentes.items())):  # de duas versões, a primeira
                    if chave_de(i) in faltam and (i.startswith("nota:") or i.split(":")[2] in CANCELAMENTOS):
                        achou(chave_de(i), f"{'-'.join(i.split(':')[1:])}.xml", a, dados)
        return saida

    def _do_atf(self, mes: _Mes) -> Iterator[Path]:
        """Os arquivos de XML que o ATF mandou no mês para a inscrição."""
        for lugar in self._escritorio_no_disco(mes.org, "sefaz_pb"):
            for empresa in sorted(p for p in lugar.iterdir() if p.name.split("--")[0] == f"ie_{mes.ie}"):
                for nome in (mes.competencia[:7], f"{mes.competencia[5:7]}{mes.competencia[:4]}"):
                    yield from (a for a in sorted((empresa / nome).rglob("*")) if a.suffix.lower() in (".zip", ".gz", ".xml") and a.is_file() and not a.is_symlink())
