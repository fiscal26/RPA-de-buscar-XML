"""Spec 03, etapa 7c: as notas dos monitores na pasta que a Domínio importa, com o mesmo publicador, banco e Drive do ATF.

Não há pedido: a cada passada compara-se o que o monitor salvou com o que o banco diz que já foi tratado, e vai o que falta, em lotes
pequenos e depois de tudo o que o escritório pediu. O que ele apagou não volta (PO-78-29). Nota cancelada sai da pasta (PO-78-43), e o que
não pôde ir fica registrado com o motivo."""
from __future__ import annotations

import logging
import math
import re
import time
from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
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
LOTE = 20          # arquivos enviados por decisão
LEITURA = 500      # arquivos abertos por vez
ESPERA_TABELA = 3 * 86400  # o monitor salva o arquivo antes de registrar a rodada: só depois disso a falta é estranha
CARTA_DE_CORRECAO, CANCELAMENTO = "110110", "110111"
CANCELADAS = "Canceladas"
_EVENTO = re.compile(r"([0-9]{44})-([0-9]{6})-([0-9]{1,2})\.xml")


@dataclass(frozen=True)
class Origem:
    servico: str  # em xml_publicacoes
    pasta: str    # subpasta do mês em que o monitor salva


ORIGENS = {"nfe_recebidas": Origem("mon_recebidas", "NF-e Recebidas")}


class _Basta(Pendente):
    """Acabou o tempo do monitor, ou chegou um pedido: continua na próxima passada."""

    def __init__(self):
        super().__init__("ocupado", "O monitor continua na próxima passada.")


class _Recusada(RuntimeError):
    """O banco não aceitou a decisão, nem depois de reler tudo."""


@dataclass(frozen=True)
class _Salvo:
    """Um arquivo do monitor no servidor."""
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
        self._lidos: dict[Path, tuple[int, int, str, tuple[bool, str] | None]] = {}  # tamanho, data, MD5 e (é da empresa, inscrição)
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
        """Só a falta de tempo para tudo. O defeito de um mês não para os demais."""
        for mes in self.p.banco.rpc("xml_monitor_retirar_meses", p_org=org):
            k, inteiro = (org, mes["competencia"]), True
            if self._sem_retirada.get(k) == mes["carimbo"]:
                continue
            self._continuar()
            for ie in self.p.banco.rpc("xml_monitor_retirar", p_org=org, p_mes=mes["competencia"]):
                self._continuar()
                try:
                    self._retirar(org, reserva, ie, mes["competencia"][:7])
                except Exception as erro:
                    self._continuar()  # se foi o tempo, é ele que se diz
                    inteiro = False
                    self._registrar(f"Retirada de notas em {mes['competencia'][:7]} de {ie}", erro)
            if inteiro:
                self._sem_retirada[k] = mes["carimbo"]
        for linha in self.p.banco.rpc("xml_monitor_meses", p_org=org):
            if linha["origem"] in ORIGENS:
                self._continuar()
                try:
                    self._mes(org, reserva, linha)
                except Exception as erro:
                    self._continuar()
                    self._registrar(f"Monitor {linha['origem']} de {linha['cnpj']} em {linha['competencia'][:7]}", erro)

    def _abrir(self, org: str, reserva: str, ie: str, competencia: str) -> _Mes:
        mes = _Mes(self.p, org, reserva, ie, competencia)
        mes.ate, mes.parar = math.inf, self._acabou
        self.p._convergir(mes)
        return mes

    # ------------------------------------------------------------------------------------------------ o que falta entregar
    def _mes(self, org: str, reserva: str, linha: dict) -> None:
        origem, cnpj, mes = ORIGENS[linha["origem"]], linha["cnpj"], linha["competencia"][:7]
        k, agora = (org, linha["origem"], cnpj, mes), time.monotonic()
        contexto = ContextoArmazenamento("portal", org, linha["origem"], "cnpj", cnpj, "")
        salvos, danfes, disco = self._no_disco(contexto, mes, origem.pasta)
        if (feito := self._feitos.get(k)) and feito[:2] == (linha["carimbo"], disco) and feito[2] > agora:
            return
        d = self.p.banco.rpc("xml_monitor_ler", p_org=org, p_reserva=reserva, p_origem=linha["origem"], p_cnpj=cnpj, p_mes=linha["competencia"])
        if d is None:
            raise Pendente("ocupado")
        parados: dict[str, list[str]] = defaultdict(list)
        esperar = False
        devidos = []
        for item, s in salvos.items():
            chave = chave_de(item)
            nota = d["notas"].get(chave)
            if nota is None:
                if item.startswith("nota:"):
                    esperar = True
                    if time.time() - s.mtime / 1e9 > ESPERA_TABELA:
                        parados["fora_da_tabela"].append(chave)
            elif not nota["presa"] and nota["situacao"] != "cancelada" and d["itens"].get(item) != self._ler(s)[2]:
                devidos.append(s)
        parados["sem_arquivo"] = [c for c, n in d["notas"].items() if not n["presa"] and n["situacao"] != "cancelada"
                                  and f"nota:{c}" not in salvos and f"nota:{c}" not in d["itens"]]
        por_pasta = self._repartir(org, cnpj, devidos, salvos, linha["ies"], parados)
        for ie in sorted({*d["pastas"], *por_pasta} & {*(linha["ies"] or (*d["pastas"], *por_pasta))}):
            pasta = self._abrir(org, reserva, ie, f"{mes}-01")
            esperar |= self._entregar(pasta, linha["origem"], cnpj, por_pasta.get(ie, []), parados)
            self._consulta(pasta, danfes)
        pendencias = {motivo: {"quantidade": len(cs), "exemplos": sorted(cs)[:20]} for motivo, cs in parados.items() if cs}
        if self._pendencias.get(k) != pendencias:
            if not self.p.banco.rpc("xml_monitor_pendencias_gravar", p_org=org, p_reserva=reserva, p_origem=linha["origem"], p_cnpj=cnpj,
                                    p_mes=linha["competencia"], p_pendencias=pendencias):
                raise Pendente("ocupado")
            self._pendencias[k] = pendencias
        self._feitos[k] = (linha["carimbo"], disco, agora + REVER if pendencias or esperar else math.inf)

    def _no_disco(self, contexto: ContextoArmazenamento, mes: str, subpasta: str) -> tuple[dict[str, _Salvo], dict[str, _Salvo], tuple]:
        """As notas e cartas de correção do mês, por item, e os DANFEs, por chave. As pastas mudam de data a cada arquivo gravado nelas: é o
        que diz se vale a pena ler de novo."""
        salvos, danfes, datas = {}, {}, []
        try:
            with abrir_empresa(self.p.raiz, contexto, somente_leitura=True) as empresa:
                if not any((empresa / nome).is_dir() for nome in (mes, f"{mes[5:]}{mes[:4]}")):
                    return {}, {}, ()
                pasta = pasta_da_competencia(empresa, mes) / subpasta
                for lugar in (pasta, pasta / "Eventos"):
                    if not lugar.is_dir():
                        continue
                    datas.append(lugar.stat().st_mtime_ns)
                    for a in lugar.iterdir():
                        if a.is_symlink() or not a.is_file():
                            continue
                        s = a.stat()
                        if lugar == pasta and re.fullmatch(r"[0-9]{44}", a.stem) and a.suffix in (".xml", ".pdf"):
                            (salvos if a.suffix == ".xml" else danfes)[f"nota:{a.stem}"] = _Salvo(f"nota:{a.stem}", a, s.st_size, s.st_mtime_ns)
                        elif lugar != pasta and (e := _EVENTO.fullmatch(a.name)) and e[2] == CARTA_DE_CORRECAO:
                            # o cancelamento vai com a nota para Canceladas; ciência e manifestação não interessam à Domínio
                            item = f"evento:{e[1]}:{e[2]}:{int(e[3])}"
                            salvos[item] = _Salvo(item, a, s.st_size, s.st_mtime_ns)
        except ArmazenamentoOcupado as erro:  # o monitor está gravando agora
            raise Pendente("ocupado") from erro
        except FileNotFoundError:
            return {}, {}, ()
        return dict(sorted(salvos.items())), danfes, tuple(datas)

    def _ler(self, s: _Salvo) -> tuple[int, int, str, tuple[bool, str] | None]:
        """O MD5 e de quem é a nota, guardados enquanto o arquivo não muda."""
        if (visto := self._lidos.get(s.caminho)) and visto[:2] == (s.tamanho, s.mtime):
            return visto
        dados, dono = s.caminho.read_bytes(), None
        if s.item.startswith("nota:") and s.caminho.suffix == ".xml" and (info := arquivos.ler_xml(dados)):
            cnpj = s.caminho.parents[2].name.split("--")[0].removeprefix("cnpj_")
            dono = arquivos._destinos(info, [arquivos.Alvo("", cnpj, ["nfe_entrada"])]) != [], info.ie_dest
        self._lidos[s.caminho] = (s.tamanho, s.mtime, _md5(dados), dono)
        return self._lidos[s.caminho]

    def _repartir(self, org: str, cnpj: str, devidos: list[_Salvo], salvos: dict[str, _Salvo], ies: list[str] | None,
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
        pastas = self.p.banco.rpc("xml_monitor_pastas", p_org=org, p_cnpj=cnpj, p_notas=inscricoes) if inscricoes else {}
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
            na_pasta = {i["id"] for a in mes.no_estado("publicada") for i in a["itens"]}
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
            mes.ler()  # se foi o banco que caiu, falha de novo aqui, e nenhuma nota leva a culpa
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
            decisao = None if so_anotar else self.p.calcular(mes, [(lido, caminho) for lido, caminho, _ in lote], monitor=True)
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

    # ------------------------------------------------------------------------------------------------ canceladas e consulta
    def _retirar(self, org: str, reserva: str, ie: str, competencia: str) -> None:
        """Tira a cancelada e a que é de outra inscrição, atualiza o aviso e leva o XML da cancelada para Canceladas."""
        mes = self._abrir(org, reserva, ie, f"{competencia}-01")
        for _ in range(3):
            if self._gravar(mes, self.p.calcular(mes, [], monitor=True), []):
                self._consulta(mes, {})
                return
        raise _Recusada("o banco recusou a retirada")

    def _consulta(self, mes: _Mes, danfes: dict[str, _Salvo]) -> None:
        """Consulta Monitor Fiscal/<pasta>/<mês>: o DANFE das notas do monitor que estão na pasta e, em Canceladas, o XML das que o aviso cita."""
        do_monitor = mes.d["avisos"].get("monitor", {})
        canceladas, outra = {*do_monitor.get("canceladas", ())}, {*do_monitor.get("outra", ())}
        na_pasta = {i["id"] for a in mes.no_estado("publicada") for i in a["itens"]}
        danfes = {i: s for i, s in danfes.items() if i in na_pasta and chave_de(i) not in canceladas}
        if not (danfes or canceladas or outra):
            return
        consulta = self._abrir(mes.org, mes.reserva, mes.ie, f"{mes.competencia[:7]}-{DIA_MONITOR}")
        atuais = {a["itens"][0]["id"]: a for a in consulta.no_estado("publicada")}
        sem_xml = {*consulta.d["avisos"].get("monitor", {}).get("sem_xml", ())} & canceladas
        faltam = {c for c in canceladas - sem_xml if f"doc:{CANCELADAS}/{c}.xml" not in atuais}
        entram = [(f"doc:{s.caminho.name}", s) for s in danfes.values()
                  if atuais.get(f"doc:{s.caminho.name}", {}).get("md5") != self._ler(s)[2]]
        achados = self._procurar(mes, faltam) if faltam else {}
        sem_xml |= {c for c in faltam if f"{c}.xml" not in {d.nome for d in achados.get(c, ())}}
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

    def _procurar(self, mes: _Mes, chaves: set[str]) -> dict[str, list[Documento]]:
        """O XML, o evento de cancelamento e o DANFE das canceladas: do monitor de qualquer empresa do escritório ou, se nenhum tem, do que o
        ATF mandou para esta."""
        saida: dict[str, list[Documento]] = defaultdict(list)

        def achou(chave: str, nome: str, a: Path, dados: bytes) -> None:
            if nome not in {d.nome for d in saida[chave]}:
                saida[chave].append(Documento(f"doc:{CANCELADAS}/{nome}", CANCELADAS, nome, "mon_consulta", a.relative_to(self.p.raiz).as_posix(), dados))
        for origem in ORIGENS:
            for a in self._do_mes(mes, origem):
                chave = a.name[:44]
                if chave in chaves and (a.name in (f"{chave}.xml", f"{chave}.pdf") or (e := _EVENTO.fullmatch(a.name)) and e[2] == CANCELAMENTO):
                    achou(chave, a.name, a, a.read_bytes())
        if faltam := {c for c in chaves if f"{c}.xml" not in {d.nome for d in saida[c]}}:
            for a in self._do_mes(mes, "sefaz_pb", f"ie_{mes.ie}"):
                if a.suffix.lower() not in (".zip", ".gz", ".xml"):
                    continue
                try:
                    lido = selecao.ler(a.read_bytes(), a.name, "", mes.competencia[:7], lambda info: True)
                except selecao.Ilegivel:
                    continue
                for i in lido.itens:
                    if chave_de(i) in faltam and (i.startswith("nota:") or i.split(":")[2:3] == [CANCELAMENTO]):
                        achou(chave_de(i), f"{'-'.join(i.split(':')[1:])}.xml", a, lido.xmls[i])
        return saida

    def _do_mes(self, mes: _Mes, origem: str, empresa: str = "") -> Iterator[Path]:
        """Os arquivos do mês salvos por uma origem, em todas as empresas do escritório ou só em uma."""
        portal = self.p.raiz / PASTA_CONTEXTOS / "portal"
        nomes = {mes.competencia[:7], f"{mes.competencia[5:7]}{mes.competencia[:4]}"}
        for org in sorted(p for p in portal.iterdir() if p.name.split("--")[0] == f"org_{mes.org}"):
            for pasta in sorted((org / origem).iterdir()) if (org / origem).is_dir() else ():
                if not empresa or pasta.name.split("--")[0] == empresa:
                    for a in sorted(x for nome in nomes for x in (pasta / nome).rglob("*")):
                        if a.is_file() and not a.is_symlink():
                            yield a
