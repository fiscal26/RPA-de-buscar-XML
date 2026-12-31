"""Spec 03, etapa 7b: a NFS-e na pasta nova do escritório, com o mesmo publicador, banco e Drive do ATF.

O que vale é a lista do mês no servidor (entrega_nfse.py), lida na hora de decidir e com a pasta da empresa travada. O pedido só
diz quais meses. Assim o pedido que esperou não desfaz o que um mais novo já corrigiu."""
from __future__ import annotations

import logging
from pathlib import Path, PurePosixPath

import entrega_nfse
import nfse
from armazenamento import (ArmazenamentoOcupado, ContextoArmazenamento, abrir_empresa, area_do_contexto, md5_do_arquivo,
                           pasta_da_competencia)
from publicador_pasta import DIA_CONSULTA, DIA_NFSE, Documento, Pendente, PublicadorPasta, _Mes

log = logging.getLogger("robo")
SERVICO = "nfse_mes"  # em xml_entregas: a lista do mês, que responde por todos os serviços do pedido
LUGARES = {DIA_NFSE: entrega_nfse.MES, DIA_CONSULTA: entrega_nfse.CONSULTA}


def arquivos_do_pedido(raiz: str | Path, listas: dict[str, Path]) -> dict[str, str]:
    """As listas dos meses como o registro da entrega as recebe: {caminho a partir da raiz: md5}."""
    return {lista.relative_to(Path(raiz).resolve()).as_posix(): md5_do_arquivo(lista) for lista in listas.values()}


def competencia_do_caminho(caminho: str) -> str:
    """AAAA-MM da pasta do mês (MMAAAA ou AAAA-MM) em que está a lista."""
    mes = PurePosixPath(caminho).parts[-3]
    return mes if "-" in mes else f"{mes[2:]}-{mes[:2]}"


class MesComDefeito(Pendente):
    """Estes meses têm arquivo que não é mais o que a coleta deixou. Os outros do pedido já foram."""

    def __init__(self, meses: list[str]):
        super().__init__("original_ausente")
        self.meses = meses


class EntregaNfse:
    def __init__(self, publicador: PublicadorPasta, contexto: ContextoArmazenamento, tarefa: dict):
        self.p, self.contexto, self.tarefa = publicador, contexto, tarefa

    def entregar(self, caminhos: list[str], *, consulta: bool) -> dict[str, dict]:
        """Deixa a pasta como as listas dizem. Sem `consulta`, só a parte que a Domínio importa. Devolve o que o banco precisa para
        encerrar o pedido: {caminho: {"estado", "md5"}}. A lista não vai para a pasta: a cópia do servidor é a única."""
        # antes do disco: o que a tarefa espera agora já está nele. O que for registrado depois faz o pedido repetir.
        esperados = self.p.banco.rpc("xml_entrega_esperados", p_tarefa=self.tarefa["id"], p_tentativa=self.tarefa["tentativa_id"])
        lidas: dict[str, set[str]] = {caminho: set() for caminho in caminhos}
        ausentes, defeitos = set(), {}
        with self.p._reserva(self.contexto.contexto_id) as reserva:
            for dia in (DIA_NFSE, DIA_CONSULTA) if consulta else (DIA_NFSE,):
                for caminho in caminhos:
                    competencia = competencia_do_caminho(caminho)
                    mes = _Mes(self.p, self.contexto.contexto_id, reserva, self.contexto.documento, f"{competencia}-{dia}", self.tarefa["id"])
                    try:
                        md5 = self._entregar(mes, dia)
                    except Pendente as erro:
                        if erro.motivo != "original_ausente":
                            raise
                        defeitos[competencia] = erro  # só este mês espera: os outros não dependem dele
                        continue
                    if md5 is None:
                        ausentes.add(caminho)
                    else:
                        lidas[caminho].add(md5)
        if consulta and not defeitos:
            for caminho in caminhos:
                if caminho not in ausentes:
                    if len(lidas[caminho]) > 1:  # uma coleta mudou o mês entre as duas partes
                        raise Pendente("ocupado")
                    self._chegou(competencia_do_caminho(caminho), *lidas[caminho])
        if defeitos and consulta:
            log.warning("NFS-e: %s", "; ".join(f"{m}: {erro}" for m, erro in sorted(defeitos.items())))
            raise MesComDefeito(sorted(defeitos))
        return {c: {"estado": "ausente" if c in ausentes else "so_na_vps", "md5": sorted({*esperados.get(c, ()), *lidas[c]})} for c in caminhos}

    def _empresa(self):
        """Só o tempo de ler ou de gravar: durante o envio ao Drive, a coleta da empresa pode começar."""
        return abrir_empresa(self.p.raiz, self.contexto, somente_leitura=True)

    def _cache(self) -> nfse.Cache:
        c = self.contexto
        return nfse.Cache(area_do_contexto(self.p.raiz, "_cache", c.tipo_contexto, c.contexto_id, c.documento))

    def pela_antiga(self) -> None:
        try:
            with self._empresa():
                entrega_nfse.pela_antiga(self._cache())
        except ArmazenamentoOcupado as erro:
            raise Pendente("ocupado") from erro

    def _chegou(self, competencia: str, md5: str) -> None:
        try:
            with self._empresa() as empresa:
                cache = self._cache()
                entrega_nfse.entregue(cache, competencia, pasta_da_competencia(empresa, competencia), md5, self.tarefa["id"])
        except ArmazenamentoOcupado as erro:
            raise Pendente("ocupado") from erro

    def _entregar(self, mes: _Mes, dia: str) -> str | None:
        """O MD5 da lista com que a pasta ficou. Nulo: o mês não tem mais lista no servidor."""
        self.p._convergir(mes)
        for _ in range(3):
            # o que o escritório apagou só volta no mês que ele pediu (PO-78-29): perguntado ao Drive antes de travar a empresa
            pedido = mes.competencia[:7] == str(self.tarefa["data_inicio"])[:7]
            apagados = self.p._apagados(mes, mes.no_estado("publicada")) if pedido else set()
            try:
                with self._empresa() as empresa:
                    pasta = pasta_da_competencia(empresa, mes.competencia[:7])
                    arquivos, md5 = entrega_nfse.ler_lista(pasta)
                    decisao = self._decidir(mes, pasta, arquivos, LUGARES[dia], apagados)
                    if decisao is not None:
                        entrega_nfse.chegando(self._cache(), mes.competencia[:7])
            except FileNotFoundError:
                return None
            except ArmazenamentoOcupado as erro:
                raise Pendente("ocupado") from erro
            if decisao is None:
                return md5
            for linha, id_ in zip(novos := [a for a in decisao["p_arquivos"] if "itens" in a], self.p.drive.novos_ids(len(novos)), strict=True):
                linha["drive_id"] = id_
            gravou = self.p._gravar(mes, decisao, self.tarefa)
            mes.ler()
            self.p._convergir(mes)
            if gravou:
                return md5
        raise Pendente("ocupado")

    def _decidir(self, mes: _Mes, pasta: Path, arquivos: dict[str, dict], lugar: str, apagados: set[str]) -> dict | None:
        """A pasta como deve ficar. Fica tudo o que está nela, menos o que a lista manda sair."""
        atuais = {a["itens"][0]["id"]: a for a in mes.no_estado("publicada")}
        entram: dict[str, dict] = {}
        continuam, saem = dict(atuais), {}
        do_mes = mes.competencia[:7] == str(self.tarefa["data_inicio"])[:7]
        canceladas = {PurePosixPath(nome).name for nome, a in arquivos.items() if a.get("subpasta") == entrega_nfse.CANCELADAS}
        for nome, a in arquivos.items():
            relativo = PurePosixPath(nome)
            if a["lugar"] == entrega_nfse.SAI:
                saem[f"doc:{nome}"] = a["motivo"]
                continue
            if a["lugar"] != lugar:
                continue
            id_ = f"doc:{PurePosixPath(a['subpasta'], relativo.name)}"
            antigo = atuais.get(id_)
            if (self.tarefa["id"] not in a.get("pedidos", (self.tarefa["id"],)) and antigo is None and f"doc:{nome}" not in atuais
                    and not (do_mes and nfse.servicos_do_arquivo(nome) <= set(self.tarefa["tipos"]))):
                continue  # só veio num pedido que não é este nem pediu a mesma coisa: se ele foi cancelado, o escritório não a quis
            if id_ in entram or antigo and antigo["md5"] == a["md5"] and antigo["id"] not in apagados:
                continue  # já está lá; ou é a cancelada que a empresa emitiu para ela mesma, que vem das duas pastas do servidor
            if not (local := pasta / nome).is_file() or md5_do_arquivo(local) != a["md5"]:
                raise Pendente("original_ausente", nome)
            documento = Documento(id_, a["subpasta"], relativo.name, "nfse", local.relative_to(self.p.raiz).as_posix(), local.read_bytes())
            entram[id_] = self.p._linha_do_documento(mes, documento, antigo)
            continuam.pop(id_, None)
        retiradas = []
        for id_, a in list(continuam.items()):
            motivo = saem.get(id_) or ("cancelada" if a["subpasta"] != entrega_nfse.CANCELADAS and a["nome"] in canceladas else "")
            if motivo:
                retiradas.append({"sai": a["id"], "motivo": motivo})
                del continuam[id_]
        if not entram and not retiradas or not atuais and entram.keys() == {f"doc:{nfse.AVISO_NA_PASTA_NOVA}"}:
            return None  # nada muda, ou só haveria um aviso numa pasta sem arquivos
        return {"p_arquivos": [{"id": a["id"]} for a in continuam.values()] + retiradas + [*entram.values()]}
