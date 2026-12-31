"""Robô de XML da SEFAZ-PB (portal LotiVisse XML).

Roda no seu PC (com o Chrome aberto pelo abrir_chrome.bat), pega os agendamentos feitos no
portal, entra no ATF com o login do contador, pesquisa as notas de cada empresa pela inscrição
estadual e salva os XML em pastas.destino:
    <destino>/Arquivos por empresa v2/<portal|local>/<contexto>/sefaz_pb/<ie>/
Documentos e competências pertencem à identidade validada do escritório/empresa.
Veja ATF.md para formatos mensais, histórico MEI, reserva da caixa e recuperação.

O ATF não entrega o XML na hora: a consulta (Tipo de Exibição XML) gera uma mensagem com o anexo em
"Minhas Mensagens". Por isso o robô trabalha em rodadas de um login: envia as consultas de todas as
empresas, recolhe as mensagens e distribui cada XML pela IE de dentro dele.
Se o ATF recusar um login, o robô não tenta de novo com a mesma senha (evita bloquear o acesso do
contador por tentativas repetidas).

Uso:
    python robo_xml.py                     liga o robô do portal (deixe a janela aberta)
    python robo_xml.py --gerar-chaves      cria as chaves das senhas (uma vez só; veja o README)
    python robo_xml.py --modelo PASTA      copia a planilha modelo para a pasta
    python robo_xml.py --local empresas.xlsx [--competencia 09/2026 | --competencia 01/2026-09/2026] [--mei-ano]
    python robo_xml.py --gravar faturas    grava os passos que você faz no Chrome (para ajustar o robô)
                                           roda direto da planilha, sem o portal (para testar)
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import logging
import os
import re
import signal
import socket
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse
from urllib.parse import urlsplit
from uuid import uuid4

from armazenamento import (ArmazenamentoOcupado, ContextoArmazenamento,
                           IdentidadeArmazenamentoInvalida, PASTA_CONTEXTOS, abrir_empresa,
                           area_do_contexto, arquivo_validado, liberar_caixa_atf, pasta_da_competencia,
                           publicar_arquivo, reservar_caixa_atf, validar_espaco_atf)


import requests

import arquivos
import mei
import config
import cripto
import entrega_drive
import planilha
import publicador_nfse
import selecao
from atf_pb import (MENSAGEM_INDICA_ANEXO, MENSAGEM_SEM_NOTAS, RespostaATF, SERVICOS, TIPO_TELA, MensagensIndisponiveis, AtfPB, ConsultaATF, Diagnostico, Emissao, Envio, EtapaNaoConcluida, Recolha,
                    SenhaInvalida, SessaoExpirada, SiteForaDoAr)
from navegador import Chrome, ChromeIndisponivel

VERSAO = "0.5-atf-contexto"
FALHA_NO_RETORNO = "O ATF não devolveu os XML. Tente agendar novamente mais tarde."
PRAZO_SUSPENSOS = (5, 10)  # conexão e leitura: a lista de suspensos vale 3 min e é refeita a cada 30 s
AVISO_PARADA_SEGUNDOS = 10 * 60  # entre as chamadas do e-mail de entrega parada
SEM_CONFIRMACAO = ("Arquivos salvos. A cópia automática os leva ao Drive, em geral em cerca de 10 minutos, mas este pedido não acompanha a chegada. "
                   "Não precisa pedir de novo.")
SALDOS_SEGUNDOS = 30 * 60  # leitura do saldo das APIs pagas (2Captcha) para o painel do administrador

ERROS_ARMAZENAMENTO = (IdentidadeArmazenamentoInvalida, ArmazenamentoOcupado, OSError)

log = logging.getLogger("robo")


@dataclass
class Resultado:
    status: str                      # concluido | sem_notas | senha_invalida | certificado | erro | fora_do_ar
    mensagem: str
    qtd_xml: int = 0
    detalhes: dict = field(default_factory=dict)
    pasta: str = ""
    pendente: bool = False           # falta XML: o robô lê a caixa mais uma vez no final da execução
    entrega: dict[str, dict[str, str]] = field(default_factory=dict)
    gravados: dict[str, dict[str, str]] = field(default_factory=dict)  # tudo o que o pedido guardou, até de serviço com erro
    prontos: set[str] = field(default_factory=set)  # serviços com os XML completos: podem ir à pasta antes do fim do pedido (P07)
    caixa_ocupada: bool = False      # nada foi consultado: no portal, a tarefa volta à fila
    nfse_refeitos: dict = field(default_factory=dict)  # meses de NFS-e já avisados, quando o portal aceitar o resultado
    nfse_entregas: dict = field(default_factory=dict)  # com a pasta nova: mês (AAAA-MM) -> lista do que ele entrega


CAIXA_OCUPADA = "A caixa ATF está ocupada para este login. A consulta não foi enviada."


@dataclass
class Pendencia:
    """Rodada cujas mensagens não chegaram nas leituras da caixa: fica para o final da execução."""
    trabalhos: list
    senha: str
    envios: dict
    emissoes: dict
    consultas: dict[str, set[ConsultaATF]]
    desde: datetime
    relevante: object
    alvos: list
    recolha: Recolha
    marcador_caixa: Path | None = None
    anteriores: frozenset[str] = frozenset()
    envio_incerto: bool = False


@dataclass
class Trabalho:
    """Uma empresa a processar (vinda do portal ou da planilha local)."""
    ie: str
    nome: str
    login: str
    senha: str
    tipos: list[str]
    inicio: date
    fim: date
    cnpj: str = ""
    codigo: str = ""
    contexto: ContextoArmazenamento = field(kw_only=True)
    execucao_id: str = field(default_factory=lambda: str(uuid4()))
    renovar_reserva: Callable[[], bool] | None = field(default=None, kw_only=True, repr=False)
    motivo_da_perda: Callable[[], str | None] | None = field(default=None, kw_only=True, repr=False)
    conferencias_decididas: Callable[[], dict] | None = field(default=None, kw_only=True, repr=False)  # item -> escolha da LotiVisse
    reserva_perdida: bool = field(default=False, init=False)
    parada_decidida: bool = field(default=False, init=False)  # escritório suspenso ou pedido cancelado
    suspenso: bool = field(default=False, init=False)  # parada pela suspensão: o que já terminou ainda é entregue (PO-78-38)
    parcial: dict[str, dict] = field(default_factory=dict, init=False)  # serviço -> situação, à espera da releitura da caixa
    gravados: dict[str, dict[str, str]] = field(default_factory=dict, init=False)  # serviço -> {caminho na raiz: md5}

    def __post_init__(self):
        self.tipos = arquivos.expandir_tipos(self.tipos)  # "cte" = CT-e Remetente + CT-e Destinatario

    def confirmar_reserva(self) -> bool:
        if self.renovar_reserva is not None and not self.reserva_perdida:
            if not self.renovar_reserva():
                self.perder_reserva()
        return not self.reserva_perdida

    def perder_reserva(self):
        """Guarda na hora se alguém decidiu parar: depois, uma reativação faria parecer tentativa vencida."""
        if self.reserva_perdida:
            return
        self.reserva_perdida = True
        self.saber_motivo()

    def saber_motivo(self):
        try:
            motivo = self.motivo_da_perda() if self.motivo_da_perda is not None else None
        except Exception as e:  # sem saber o motivo, a caixa ATF fica para conferência
            log.warning("   motivo da parada não obtido: %s", type(e).__name__)
            return
        self.suspenso = motivo in ("escritorio_inativo", "suspensa")  # "suspensa": o escritório já foi liberado
        self.parada_decidida = self.suspenso or motivo == "cancelada"

    @property
    def rotulo(self) -> str:
        return f"{self.nome} (IE {planilha.formatar_ie(self.ie)})"

    @property
    def escopo(self):
        return self.contexto.tipo_contexto, self.contexto.contexto_id


def destino_da_tarefa(cfg: dict, tarefa: dict) -> str:
    """Pasta dos arquivos de uma tarefa do portal: a do escritório dela, quando o robô separa por escritório."""
    pastas = cfg["pastas"]
    escritorio = tarefa.get("org_nome") or ""
    if pastas.get("por_escritorio") and not escritorio:
        log.warning("O portal não informou o escritório da tarefa (falta aplicar uma migração no Supabase); "
                    "os arquivos vão para a pasta principal.")
    return arquivos.destino_do_escritorio(pastas["destino"], escritorio, bool(pastas.get("por_escritorio")))


def contexto_portal(tarefa: dict, origem: str, tipo: str) -> ContextoArmazenamento:
    return ContextoArmazenamento("portal", tarefa.get("org_id"), origem, tipo, tarefa.get(tipo),
                                tarefa.get("nome") or "", tarefa.get("codigo") or "", tarefa.get("org_nome") or "")


def referencia_pasta(destino: str, pasta: Path) -> str:
    return pasta.relative_to(Path(destino).resolve()).as_posix()


class Executor:
    """Mantém o Chrome e a sessão do ATF abertos e processa rodadas: um login, várias empresas.

    1. envia todas as consultas da rodada (cada empresa × cada XML marcado; Tipo de Exibição XML);
    2. acompanha Minhas Mensagens até o ATF entregar as respostas e baixa os anexos;
    3. distribui cada XML pela IE/CNPJ de dentro dele e salva nas pastas das empresas."""

    def __init__(self, cfg: dict, segundos_assistido: int | None = None):
        self.cfg = cfg
        self.confirmar_entrega_drive = False
        self.segundos_assistido = segundos_assistido
        self.chrome: Chrome | None = None
        self.atf: AtfPB | None = None
        self.sessao_por_contexto = None
        self.recusados: set[tuple[str, str]] = set()  # (login, impressão da senha) recusados nesta execução
        self.pendencias: list[Pendencia] = []  # rodadas à espera de mensagens (lidas de novo no final)
        # avisado a cada tarefa (empresa x serviço) que muda: (trabalho, tipo, situação, mensagem)
        self.ao_progresso = None
        # Dossiê MEI salvo: (trabalho, resumo com o "historico" do ano) vai para o painel
        self.ao_mei = None

    def _progresso(self, t, tipo: str, situacao: str, mensagem: str = ""):
        if self.ao_progresso is not None:
            try:
                self.ao_progresso(t, tipo, situacao, mensagem)
            except Exception as e:  # o andamento é só informação: nunca para a rodada
                log.debug("andamento não enviado: %s", e)

    def _conferir_em_html(self, envios: dict, por_ie: dict, com_sessao, solicitar):
        """Consulta em XML sem resposta a tempo, ou com um "Nenhum registro" que chegou atrasado (pode ser de outra
        consulta): refaz em HTML, que responde na hora. 0 registro = sem movimento; havendo notas, espera o XML
        (e pede de novo se o ATF não confirmou o envio para a caixa de mensagens)."""
        atf = self.atf
        for chave, envio in list(envios.items()):
            ie, tipo = chave
            t = por_ie.get(ie)
            if t is None or not t.confirmar_reserva():
                continue
            nome = arquivos.TIPOS.get(tipo, tipo)
            if envio.duvidoso:
                self._progresso(t, tipo, "andamento", "conferindo no ATF (consulta em HTML)")
                if t.reserva_perdida:
                    continue
                n = com_sessao(atf.conferir_html, tipo, ie, t.inicio, t.fim, nome)
            elif envio.ok and envio.notas_html and envio.atrasada and not envio.confirmada:
                n = envio.notas_html  # o HTML já mostrou notas, mas o XML recebeu um "Nenhum registro": pede de novo
            else:
                continue
            if n is None:
                log.info("   %s IE %s: não deu para conferir em HTML; fica como o ATF respondeu", nome, ie)
            elif n == 0:
                envio.sem_notas = True
                envio.notas_html = 0
            else:
                envio.sem_notas = False
                envio.notas_html = n
                if not envio.confirmada and t.confirmar_reserva():
                    log.info("   %s IE %s: %d nota(s) no HTML; pedindo o XML de novo", nome, ie, n)
                    novo = solicitar(tipo, ie, t.inicio, t.fim, nome, notas_html=n)
                    atf.esperar_respostas_atrasadas(0)  # o HTML já respondeu: um alerta atrasado não vale mais
                    if novo.ok:
                        novo.sem_notas = False
                        novo.hora = min(h for h in (envio.hora, novo.hora) if h) if (envio.hora or novo.hora) else None
                        envio = envios[chave] = novo
            if not envio.ok:
                self._progresso(t, tipo, "erro", envio.resposta or "consulta não aceita")
            elif envio.sem_notas and (envio.notas_html == 0 or not envio.atrasada):
                self._progresso(t, tipo, "sem_movimento", "sem notas no período (conferido em HTML)" if n == 0
                                else "sem notas no período")
            else:
                self._progresso(t, tipo, "aguardando", "consulta enviada; o ATF entrega em Minhas Mensagens")

    @staticmethod
    def _impressao(login: str, senha: str) -> tuple[str, str]:
        return login.lower(), hashlib.sha256(senha.encode()).hexdigest()

    def _garantir_chrome(self, diag: Diagnostico):
        if self.atf is not None and not self.atf.page.is_closed():
            if self.atf.diag.pasta_base != diag.pasta_base:
                self.atf._pasta_passos, self.atf._passo = None, 0
            self.atf.diag = diag
            return
        self.fechar()
        self.chrome = Chrome(self.cfg["chrome"]["porta"], self.cfg["chrome"]["fechar_abas"])
        contexto = self.chrome.abrir()  # ChromeIndisponivel sobe para quem chamou
        self.atf = AtfPB(contexto, self.cfg, self._aviso, diag, self.segundos_assistido)

    def _aviso(self, msg: str):
        log.info("   %s", msg)
        if self.atf:
            self.atf.diag.log(msg)

    def executar_rodada(self, trabalhos: list[Trabalho]) -> list[Resultado]:
        """Todos os trabalhos com o MESMO login. Devolve um resultado por trabalho, na mesma ordem."""
        if not trabalhos:
            return []
        t0 = trabalhos[0]
        if (any(t.escopo != t0.escopo or (t.login, t.senha, t.inicio, t.fim) !=
                (t0.login, t0.senha, t0.inicio, t0.fim) for t in trabalhos)
                or len({t.ie for t in trabalhos}) != len(trabalhos)):
            return [Resultado("erro", "A rodada deve ter um único contexto, acesso e competência, sem IEs duplicadas.")
                    for _ in trabalhos]
        falhas, validos = {}, []
        for i, t in enumerate(trabalhos):
            if (t.contexto.origem, t.contexto.tipo_documento, t.contexto.documento) != (
                "sefaz_pb", "ie", t.ie
            ):
                falhas[i] = Resultado("erro", "Identidade SEFAZ-PB incompatível com a tarefa.")
            else:
                try:
                    if not t.confirmar_reserva():
                        falhas[i] = Resultado("erro", "Reserva da tarefa ATF encerrada.")
                        continue
                    with self._pasta_empresa(t) as pasta:
                        if arquivos.GERAR_PDF and any(tipo in TIPO_TELA for tipo in t.tipos):
                            validar_espaco_atf(pasta)
                        # Recusa competências ambíguas antes de enviar consultas ou publicar documentos.
                        if any(tipo != "mei" for tipo in t.tipos):
                            pasta_da_competencia(pasta, f"{t.inicio:%Y-%m}")
                    validos.append(t)
                except ERROS_ARMAZENAMENTO as erro:
                    falhas[i] = Resultado("erro", str(erro))
        resultados = iter(self._com_gravados(validos, self._executar_rodada(validos)) if validos else [])
        return [falhas[i] if i in falhas else next(resultados) for i in range(len(trabalhos))]

    @staticmethod
    def _com_gravados(trabalhos: list[Trabalho], resultados: list[Resultado]) -> list[Resultado]:
        """Quem perdeu a reserva não entrega: o pedido foi cancelado, ou outra tentativa coleta de novo. A exceção é o
        escritório suspenso, resolvida no fim (_finalizar)."""
        return [replace(r, gravados={} if t.reserva_perdida else t.gravados) for t, r in zip(trabalhos, resultados, strict=True)]

    def _entrar(self, t: Trabalho):
        sessao = (t.escopo, self._impressao(t.login, t.senha))
        if self.sessao_por_contexto != sessao and self.atf.login_atual:
            self.atf.sair(silencioso=True)
        self.sessao_por_contexto = sessao
        if not self.atf.sessao_valida(t.login):
            self.atf.entrar(t.login, t.senha)

    def _rodada(self, trabalhos: list[Trabalho]) -> list[Resultado]:
        t0 = trabalhos[0]
        marcador = None
        envios_xml: list[Envio] = []
        try:
            if any(tipo in TIPO_TELA for t in trabalhos for tipo in t.tipos):
                # O login identifica a caixa real. Trocar de organização não cria outra caixa postal.
                try:
                    marcador = reservar_caixa_atf(self.cfg["pastas"]["destino"], t0.login, t0.execucao_id)
                except ArmazenamentoOcupado as erro:
                    log.warning("Consulta ATF não enviada: %s", erro)
                    motivo = CAIXA_OCUPADA
                    detalhe = {"situacao": "erro", "motivo": "caixa_ocupada", "mensagem": "Caixa ATF ocupada: consulta não enviada."}
                    return [Resultado("erro", motivo, detalhes={tipo: detalhe for tipo in t.tipos},
                                      caixa_ocupada=True) for t in trabalhos]
            resultados, liberar = self._rodada_com_caixa(trabalhos, marcador, envios_xml)
        except BaseException:
            # Inclui a interrupção do robô antes do primeiro envio.
            if marcador and not any(envio.pode_gerar_mensagem for envio in envios_xml):
                liberar_caixa_atf(marcador, t0.execucao_id)
            raise
        if marcador and liberar:
            liberar_caixa_atf(marcador, t0.execucao_id)
        return resultados

    def _rodada_com_caixa(self, trabalhos: list[Trabalho], marcador: Path | None,
                         envios_xml: list[Envio]) -> tuple[list[Resultado], bool]:
        atf = self.atf
        t0 = trabalhos[0]
        self._entrar(t0)
        if any(tipo in ("cartao", "mei") for t in trabalhos for tipo in t.tipos):
            atf.limpar_cache_dossie()
        anteriores = frozenset(m["id"] for m in atf.listar_mensagens()) if marcador else frozenset()

        def com_sessao(funcao, *args, **kw):
            for tentativa in (1, 2):
                try:
                    return funcao(*args, **kw)
                except SessaoExpirada:
                    log.info("   sessão do ATF expirou; entrando de novo")
                    atf.login_atual = ""
                    self._entrar(t0)
                    if tentativa == 2:
                        raise EtapaNaoConcluida("a sessão do ATF expirou duas vezes")

        def solicitar(tipo, ie, inicio, fim, nome, *, notas_html):
            def registrar(envio):
                envio.notas_html = notas_html
                envios_xml.append(envio)

            return com_sessao(atf.solicitar, tipo, ie, inicio, fim, nome, registrar_envio=registrar)

        # 1) envia as consultas de XML (uma por empresa e tipo; Emitente OU Destinatário)
        html_antes = atf.atf.get("conferir_em_html", True)
        envios: dict[tuple[str, str], object] = {}
        for t in trabalhos:
            log.info("%s — %s", t.rotulo, ", ".join(arquivos.TIPOS.get(x, x) for x in t.tipos))
            for tipo in t.tipos:
                if tipo in TIPO_TELA and not t.confirmar_reserva():
                    break
                if tipo in TIPO_TELA and atf.bloqueada(t.ie):  # o login não tem acesso: pula o resto da empresa
                    envios[(t.ie, tipo)] = Envio(ie=t.ie, tipo=tipo, ok=False, resposta=sem_permissao(atf.bloqueada(t.ie)))
                    self._progresso(t, tipo, "erro", envios[(t.ie, tipo)].resposta)
                    continue
                if tipo in TIPO_TELA:
                    nome = arquivos.TIPOS.get(tipo, tipo)
                    self._progresso(t, tipo, "andamento", "consultando no ATF")
                    if t.reserva_perdida:
                        break
                    # primeiro em HTML (responde na hora): sem notas, nem pede o XML
                    n = com_sessao(atf.conferir_html, tipo, t.ie, t.inicio, t.fim, nome) if html_antes else None
                    if atf.bloqueada(t.ie):  # a consulta em HTML já mostrou que o login não tem acesso
                        envios[(t.ie, tipo)] = Envio(ie=t.ie, tipo=tipo, ok=False, resposta=sem_permissao(atf.bloqueada(t.ie)))
                        self._progresso(t, tipo, "erro", envios[(t.ie, tipo)].resposta)
                        continue
                    if n == 0:
                        envios[(t.ie, tipo)] = Envio(ie=t.ie, tipo=tipo, sem_notas=True, notas_html=0,
                                                     resposta="Nenhum registro (consulta em HTML)")
                        self._progresso(t, tipo, "sem_movimento", "sem notas no período (consulta em HTML)")
                        continue
                    if not t.confirmar_reserva():
                        break
                    envio = envios[(t.ie, tipo)] = solicitar(tipo, t.ie, t.inicio, t.fim, nome, notas_html=n)
                    if atf.bloqueada(t.ie):
                        envio.ok, envio.resposta = False, sem_permissao(atf.bloqueada(t.ie))
                    if not envio.ok:
                        self._progresso(t, tipo, "erro", envio.resposta or "consulta não aceita")
                    elif envio.sem_notas and not envio.notas_html and not envio.atrasada:
                        self._progresso(t, tipo, "sem_movimento", "sem notas no período")
                    else:
                        self._progresso(t, tipo, "aguardando", "consulta enviada; o ATF entrega em Minhas Mensagens")

        # 1b) enquanto o ATF prepara os XML: faturas, extrato, omissão e certidão (o PDF vem na hora)
        emissoes: dict[tuple[str, str], object] = {}
        for t in trabalhos:
            for tipo in t.tipos:
                if tipo in SERVICOS and not t.confirmar_reserva():
                    break
                if tipo in SERVICOS and atf.bloqueada(t.ie):
                    e = emissoes[(t.ie, tipo)] = Emissao(ie=t.ie, tipo=tipo, ok=False, resposta=sem_permissao(atf.bloqueada(t.ie)))
                    self._progresso(t, tipo, **situacao_emissao(e))
                    continue
                if tipo in SERVICOS:
                    nome = arquivos.TIPOS.get(tipo, tipo)
                    extra = {}
                    if tipo == "mei":  # meses do ano que ainda faltam (cliente que chega sem acompanhamento)
                        try:
                            extra["periodos_extra"] = tuple(self._periodos_mei(t))
                        except ERROS_ARMAZENAMENTO as erro:
                            emissoes[t.ie, tipo] = Emissao(t.ie, tipo, ok=False, resposta=str(erro))
                            self._progresso(t, tipo, "erro", str(erro))
                            continue
                    self._progresso(t, tipo, "andamento", "fazendo no ATF")
                    if t.reserva_perdida:
                        break
                    e = emissoes[(t.ie, tipo)] = com_sessao(atf.emitir, tipo, t.ie, t.inicio, t.fim, nome, **extra)
                    if not t.confirmar_reserva():
                        self._guardar_para_conferencia(t, e.arquivos)
                        break
                    if e.arquivos:
                        self._salvar_documentos(t, tipo, e.arquivos)
                    if tipo == "mei" and e.dados:
                        self._salvar_mei(t, e)
                    self._progresso(t, tipo, **situacao_emissao(e))

        # 2) recolhe as respostas em Minhas Mensagens. Antes, a última consulta ainda pode receber o "Nenhum registro
        # satisfaz a pesquisa" atrasado: sem notas o ATF não manda mensagem, e o robô ficaria esperando por ela.
        atf.esperar_respostas_atrasadas(atf.atf["segundos_resposta"])
        por_ie = {t.ie: t for t in trabalhos}
        for envio in envios.values():  # o HTML mostrou notas: um "Nenhum registro" atrasado não vale
            if envio.notas_html and envio.sem_notas:
                envio.sem_notas = False
                envio.atrasada = True
                log.info("   %s IE %s: alerta de ausência ignorado (o HTML mostrou %d nota(s))", envio.tipo, envio.ie,
                         envio.notas_html)
        if html_antes:
            self._conferir_em_html(envios, por_ie, com_sessao, solicitar)
        for (ie, tipo), envio in envios.items():
            if envio.sem_notas and envio.atrasada and envio.notas_html != 0:
                envio.sem_notas = False  # um alerta tardio sem confirmação em HTML pode ser de outra consulta
            if envio.ok and envio.sem_notas and ie in por_ie:
                self._progresso(por_ie[ie], tipo, "sem_movimento", "sem notas no período")
        em_caixa = {chave: envio for chave, envio in envios.items() if envio.ok and not envio.sem_notas}
        aguardados = {id(envio) for envio in em_caixa.values()}
        # Uma consulta reenviada ou inconclusiva ainda pode produzir mensagens fora da contagem.
        envio_incerto = any(envio.pode_gerar_mensagem and id(envio) not in aguardados for envio in envios_xml)
        consultas: dict[str, set[ConsultaATF]] = {}
        for ie, tipo in em_caixa:
            codigo = atf.atf["telas"][TIPO_TELA[tipo][0]]["funcao"]
            consultas.setdefault(codigo, set()).add((ie, tipo))
        alvos = [arquivos.Alvo(t.ie, t.cnpj, t.tipos) for t in trabalhos]
        periodo = (f"{t0.inicio:%d/%m/%Y}", f"{t0.fim:%d/%m/%Y}")
        intervalo = (t0.inicio.isoformat(), t0.fim.isoformat())

        def relevante(codigo: str, anexos: list, texto: str,
                      recebida_em: datetime | None) -> tuple[RespostaATF, set[ConsultaATF]]:
            # Uma mensagem pode informar o período ou a IE, mas nem sempre informa ambos.
            m = re.search(r"(?:per[ií]odo\s+solicitado|data\s+emiss[aã]o):?\s*(\d{2}/\d{2}/\d{4})\s*[aà]\s*(\d{2}/\d{2}/\d{4})",
                          texto, re.I)
            if m and (m.group(1), m.group(2)) != periodo:
                return RespostaATF.OUTRA_CONSULTA, set()
            papel = r"emitente|destinat[aá]rio|remetente"
            documento = re.search(
                rf"\b(?:(?:inscri[cç][aã]o\s+estadual|IE)\s*(?:({papel})\s*)?:\s*|({papel})\s+)([0-9][0-9.\-]*)",
                texto, re.I,
            )
            candidatas = {
                chave for chave in consultas[codigo]
                if not recebida_em or not em_caixa[chave].hora
                or recebida_em >= em_caixa[chave].hora - timedelta(seconds=5)
            }
            if documento:
                inscricao = re.sub(r"[^0-9]", "", documento[3])
                papel_informado = (documento[1] or documento[2] or "").lower().replace("á", "a")
                candidatas = {(ie, tipo) for ie, tipo in candidatas if ie == inscricao and (
                    not papel_informado or TIPO_TELA[tipo][1].lower().replace("á", "a") == papel_informado
                )}
            if not candidatas:
                return RespostaATF.OUTRA_CONSULTA, set()
            if not anexos:
                if MENSAGEM_SEM_NOTAS.search(texto) and not MENSAGEM_INDICA_ANEXO.search(texto):
                    if documento and len(candidatas) == 1 and not any(em_caixa[c].notas_html for c in candidatas):
                        return RespostaATF.SEM_DADOS, candidatas
                    return RespostaATF.AUSENCIA_AMBIGUA, candidatas
                return RespostaATF.CONFERENCIA, candidatas
            xmls, datas, meses = [], [], set()
            for nome, dados in anexos:
                lidos, incompleto = arquivos.inspecionar_anexo(dados, nome)
                notas = [arquivos.ler_xml(xml) for _, xml in lidos]
                if incompleto or not notas or None in notas:
                    return RespostaATF.CONFERENCIA, candidatas
                datas.extend(nota.emissao for nota in notas if not nota.evento)
                meses.update(f"20{nota.chave[2:4]}-{nota.chave[4:6]}" for nota in notas)
                xmls.extend(lidos)
            if datas and any(not intervalo[0] <= data <= intervalo[1] for data in datas):
                if all(not intervalo[0] <= data <= intervalo[1] for data in datas):
                    return RespostaATF.OUTRA_CONSULTA, set()
                return RespostaATF.CONFERENCIA, candidatas
            if not datas and not any(intervalo[0][:7] <= mes <= intervalo[1][:7] for mes in meses):
                return RespostaATF.OUTRA_CONSULTA, set()  # só cancelamento, de nota de outro mês
            alvos_mensagem = [arquivos.Alvo(ie, por_ie[ie].cnpj, [tipo]) for ie, tipo in candidatas]
            # a mensagem que diz a inscrição é da empresa, mesmo que traga só o evento
            identificados, _ = arquivos.distribuir(xmls, alvos_mensagem, da_empresa=bool(documento))
            chaves = set(identificados)
            if not datas:
                return RespostaATF.SO_EVENTOS, chaves
            return (RespostaATF.DOCUMENTOS if chaves else RespostaATF.OUTRA_CONSULTA), chaves
        # as respostas chegam depois do clique em Consultar (hora do próprio ATF)
        horas = [e.hora for e in envios.values() if e.hora]
        desde = min(horas) if horas else datetime.now() - timedelta(minutes=1)
        recolha = Recolha()
        if consultas:
            try:
                recolha = atf.recolher(consultas, desde, self.cfg["atf"]["minutos_espera_mensagens"], relevante,
                                      leituras=self.cfg["atf"]["leituras_mensagens"], anteriores=anteriores,
                                      recolha=recolha)
            except MensagensIndisponiveis as e:
                if e.recolha is not None:
                    self._salvar_recolha(trabalhos, alvos, e.recolha)
                raise
            except SessaoExpirada as erro:
                parcial = getattr(erro, "recolha", None)
                if parcial is not None:
                    self._salvar_recolha(trabalhos, alvos, parcial, salvar_empresas=False)
                raise EtapaNaoConcluida("A sessão expirou durante a leitura. A caixa foi mantida para conferência.") from erro

        # 3) distribui os XML pelo conteúdo e salva
        por_destino = self._salvar_recolha(trabalhos, alvos, recolha, salvar_empresas=False)
        faltam = recolha.pendentes(consultas)
        resultados = [self._resultado(t, envios, por_destino, recolha, faltam, emissoes, final=False)
                      for t in trabalhos]
        if faltam:
            log.info("   Minhas Mensagens: faltam %s depois de %d leitura(s); volta às mensagens no final",
                     sorted(faltam), self.cfg["atf"]["leituras_mensagens"])
            recolha.ignorados.clear()
            recolha.conferencia.clear()
            self.pendencias.append(Pendencia(trabalhos, t0.senha, envios, emissoes, consultas, desde,
                                             relevante, alvos, recolha, marcador, anteriores, envio_incerto))
            return resultados, False
        return resultados, self._caixa_pode_ser_liberada(trabalhos, envios, recolha, faltam, envio_incerto)

    def repescar(self, ler: bool = True) -> tuple[list[tuple[list, list[Resultado]]], bool]:
        """Relê os códigos de consultas pendentes com as evidências já registradas na rodada."""
        pendencias, self.pendencias = self.pendencias, []
        saida, tudo = [], True
        parou = not ler
        for p in pendencias:
            t0 = p.trabalhos[0]
            faltam = p.recolha.pendentes(p.consultas)
            # Os resultados de empresas já concluídas não são publicados nem regravados na releitura.
            ies_pendentes = {ie for ie, _ in faltam}
            ies_pendentes.update(ie for (ie, _), anexos in p.recolha.respostas.items() if not anexos)
            trabalhos = [t for t in p.trabalhos if t.ie in ies_pendentes]
            eventos_antes, _ = self._eventos_por_consulta(p.recolha)
            respostas_antes = {consulta: list(anexos) for consulta, anexos in p.recolha.respostas.items()}
            if faltam and not parou:
                log.info("Última leitura de Minhas Mensagens para o login %s (faltam %s)", t0.login, sorted(faltam))
                try:
                    self._garantir_chrome(self._diagnostico(t0))
                    t0.senha = t0.senha or p.senha
                    self._entrar(t0)
                    self.atf.recolher(p.consultas, p.desde, self.cfg["atf"]["minutos_espera_mensagens"],
                                     p.relevante, leituras=1, anteriores=p.anteriores, recolha=p.recolha)
                except MensagensIndisponiveis:
                    parou = True
                except (SenhaInvalida, SiteForaDoAr, EtapaNaoConcluida, SessaoExpirada, ChromeIndisponivel) as e:
                    log.info("   não consegui ler as mensagens de novo: %s", e)
                except Exception:
                    log.exception("   falha inesperada na última leitura das mensagens")
            try:
                por_destino = self._salvar_recolha(p.trabalhos, p.alvos, p.recolha, salvar_empresas=False)
                eventos, _ = self._eventos_por_consulta(p.recolha)
                for t in p.trabalhos:  # a empresa que já terminou não é refeita: o cancelamento que só veio agora fica para conferência
                    tardios = []
                    for consulta, anexos in eventos.items():
                        if consulta[0] == t.ie and t.ie not in ies_pendentes:
                            tinha = self._xmls([*respostas_antes.get(consulta, []), *eventos_antes.get(consulta, [])])
                            tardios += [anexo for anexo in anexos if not self._xmls([anexo]) <= tinha]
                    if tardios:
                        log.warning("   ATENÇÃO: %s já tinha terminado quando chegou cancelamento ou carta de correção de nota dela. "
                                    "Peça a competência de novo e confira %s", t.nome, self._area(t, "_nao_identificados"))
                        self._guardar_para_conferencia(t, tardios)
                faltam = p.recolha.pendentes(p.consultas)
                tudo = tudo and not faltam
                rs = [self._resultado(t, p.envios, por_destino, p.recolha, faltam, p.emissoes) for t in trabalhos]
                if p.marcador_caixa and self._caixa_pode_ser_liberada(
                    p.trabalhos, p.envios, p.recolha, faltam, p.envio_incerto
                ):
                    liberar_caixa_atf(p.marcador_caixa, t0.execucao_id)
            except ERROS_ARMAZENAMENTO as erro:
                tudo = False
                rs = [Resultado("erro", str(erro)) for _ in trabalhos]
            saida.append((trabalhos, self._com_gravados(trabalhos, rs)))
            p.senha = ""
            for trabalho in p.trabalhos:
                trabalho.senha = ""
        return saida, tudo


    @staticmethod
    def _caixa_pode_ser_liberada(trabalhos, envios, recolha, faltam, envio_incerto) -> bool:
        if envio_incerto or faltam or recolha.incertas:
            return False
        ies_enviadas = {envio.ie for envio in envios.values() if envio.pode_gerar_mensagem}
        # Uma tentativa vencida com documentos baixados ainda exige conferência. Quando alguém suspendeu o escritório
        # ou cancelou, e tudo o que foi pedido já chegou, nada mais virá: presa, a caixa bloquearia o login de vez.
        return not any(t.reserva_perdida and not t.parada_decidida and t.ie in ies_enviadas for t in trabalhos)

    @staticmethod
    def _xmls(anexos) -> set[bytes]:
        return {xml for nome, dados in anexos for _, xml in arquivos.inspecionar_anexo(dados, nome)[0]}

    @staticmethod
    def _eventos_por_consulta(recolha: Recolha):
        """O cancelamento que veio sozinho segue a nota de mesma chave, em qualquer consulta da rodada. Sem a nota, fica com a
        consulta que a mensagem identifica. Os arquivos com algum que não é de ninguém voltam à parte, para conferência."""
        def ler(anexo):
            nome, dados = anexo
            return [(n, xml, arquivos.ler_xml(xml)) for n, xml in arquivos.inspecionar_anexo(dados, nome)[0]]
        notas = {consulta: {info.chave for anexo in anexos for _, _, info in ler(anexo) if info and not info.evento}
                 for consulta, anexos in recolha.respostas.items()} if recolha.eventos else {}
        eventos, soltos = {}, []
        for dona, anexos in recolha.eventos.items():
            if dona:
                eventos.setdefault(dona, []).extend(anexos)
            for anexo in anexos:
                for nome, xml, info in ler(anexo):
                    das_notas = [consulta for consulta, chaves in notas.items() if info.chave in chaves and consulta != dona]
                    for consulta in das_notas:
                        eventos.setdefault(consulta, []).append((nome, xml))
                    if not das_notas and not dona and anexo not in soltos:
                        soltos.append(anexo)
        return eventos, soltos

    def _salvar_recolha(self, trabalhos: list[Trabalho], alvos, recolha: Recolha, salvar_empresas: bool = True):
        """Salva os anexos de cada consulta e guarda os demais para conferência."""
        t0 = trabalhos[0]
        por_destino = {}
        sem_empresa = list(recolha.ignorados)
        brutos = list(recolha.conferencia)
        alvos_por_ie = {alvo.ie: alvo for alvo in alvos}
        eventos, soltos = self._eventos_por_consulta(recolha)
        brutos.extend(soltos)
        for chave in recolha.respostas.keys() | eventos.keys():
            # o cancelamento que veio em outra mensagem conta junto com as notas da consulta
            anexos = [*recolha.respostas.get(chave, []), *eventos.get(chave, [])]
            if anexos:
                ie, tipo = chave
                alvo = arquivos.Alvo(ie, alvos_por_ie[ie].cnpj, [tipo])
                por_empresa, sobras, conferir = arquivos.distribuir_por_empresa(anexos, [alvo])
                por_destino[chave] = por_empresa.get(chave, [])
                brutos.extend(sobras)
                brutos.extend(conferir)
        if brutos:
            pasta = self._area(t0, "_nao_identificados")
            brutos = list(dict.fromkeys(brutos))
            for caminho, (nome, dados) in zip(arquivos.salvar_nao_identificados(brutos, pasta), brutos):
                log.warning("   ATENÇÃO: o arquivo baixado '%s' (%s, %d bytes) ficou para conferência em %s",
                            nome, arquivos.tipo_de_arquivo(dados), len(dados), caminho)
        if sem_empresa:
            pasta = self._area(t0, "_sem_empresa")
            n = len(arquivos.salvar_nao_identificados(sem_empresa, pasta))
            log.info("   %d arquivo(s) de empresas fora desta rodada salvos em %s", n,
                     pasta)
        if salvar_empresas:
            for t in trabalhos:
                for tipo in t.tipos:
                    baixados = por_destino.get((t.ie, tipo))
                    if baixados:
                        if t.confirmar_reserva():
                            self._salvar_originais(t, tipo, baixados)
                        else:
                            self._guardar_para_conferencia(t, baixados)
        return por_destino

    def _resultado(self, t: Trabalho, envios, por_destino, recolha: Recolha, faltam: set[ConsultaATF],
                   emissoes: dict | None = None,
                   final: bool = True) -> Resultado:
        if not t.confirmar_reserva():
            for tipo in t.tipos:
                if por_destino.get((t.ie, tipo)):
                    self._guardar_para_conferencia(t, por_destino[(t.ie, tipo)])
            return Resultado("erro", "Reserva ATF encerrada. Confira os anexos e a caixa da rodada.")
        detalhes: dict = {}
        conferencias_xml: dict = {}
        entrega: dict[str, dict[str, str]] = {}
        sem_notas, faltando, falhas, partes = [], [], [], []
        exige_conferencia, so_pdf = False, set()
        total_notas = 0
        for tipo in t.tipos:
            nome = arquivos.TIPOS.get(tipo, tipo)
            if tipo in SERVICOS:
                e = (emissoes or {}).get((t.ie, tipo))
                if e is None:
                    continue
                n = len(e.arquivos)
                detalhes[tipo] = {"arquivos": n, "repetidos": 0, "notas": 0, "valor": 0.0, "sem_notas": e.sem_dados}
                if e.dados.get("resumo"):  # Dossiê MEI
                    r = e.dados["resumo"]
                    pendente = r.get("planilha_pendente", False)
                    detalhes[tipo].update(arquivos=0 if pendente else 1, saidas=r["saidas"], entradas=r["entradas"], cartao=r["cartao"],
                                          sem_movimento=r["sem_movimento"], limite_ano=r["limite"], meses=r["meses"],
                                          notas_acumulado=r["notas_acumulado"], notas_percentual=r["notas_percentual"],
                                          cartao_acumulado=r["cartao_acumulado"], cartao_percentual=r["cartao_percentual"])
                    reais = arquivos.reais
                    partes.append(f"{nome}: " + ("sem movimento no mês" if r["sem_movimento"] else
                                                 f"notas: saídas {reais(r['saidas'] or 0)}, entradas {reais(r['entradas'] or 0)}; "
                                                 f"cartão {reais(r['cartao'] or 0)}")
                                  + f". No ano ({r['meses'][0][5:]} a {r['meses'][-1][5:]}): notas {reais(r['notas_acumulado'])}"
                                  f" ({r['notas_percentual']}% do limite de {reais(r['limite'])}); cartão "
                                  f"{reais(r['cartao_acumulado'])} ({r['cartao_percentual']}%)"
                                  + (f"; {e.resposta}" if e.resposta else ""))
                    detalhes[tipo].update(situacao="sem_movimento" if r["sem_movimento"] else "concluido",
                                          mensagem=partes[-1][len(nome) + 2:])
                    if pendente:
                        detalhes[tipo].update(situacao="erro", mensagem=mei.PLANILHA_PENDENTE)
                        falhas.append(f"{nome}: {mei.PLANILHA_PENDENTE}")
                    log.info("   %s %s: %s", t.nome, nome, partes[-1])
                    continue
                detalhes[tipo].update(situacao_emissao(e))
                if n:
                    partes.append(f"{nome}: {n} arquivo(s)")
                    log.info("   %s %s: %d arquivo(s)", t.nome, nome, n)
                elif e.sem_dados:
                    partes.append(f"{nome}: {e.resposta or 'nada a emitir'}")
                    log.info("   %s %s: %s", t.nome, nome, e.resposta or "nada a emitir")
                else:
                    falhas.append(f"{nome}: {e.resposta or 'o ATF não devolveu o arquivo'}")
                continue
            chave = (t.ie, tipo)
            envio = envios.get(chave)
            if envio is None:
                continue
            resposta = recolha.respostas.get(chave)
            baixados = por_destino.get(chave, []) if resposta else []
            # Só o cancelamento chegou: fica logo na pasta da empresa, para valer quando a nota vier. O pedido continua sem as notas.
            so_eventos = por_destino.get(chave, []) if not resposta else []
            incerta = chave in recolha.incertas
            # Na releitura ainda pode chegar um XML que contradiga uma ausência da caixa.
            sem = envio.ok and (envio.sem_notas or (resposta == [] and (final or not faltam)))
            versoes = recolha.versoes_a_conferir.get(chave, [])
            try:
                if so_eventos:
                    try:
                        self._salvar_originais(t, tipo, so_eventos)
                    except entrega_drive.PublicacaoOcupada:
                        if final:  # antes disso, a releitura tenta de novo
                            raise
                r = self._salvar_originais(t, tipo, baixados, versoes_a_conferir=versoes) if baixados or versoes or sem else None
            except entrega_drive.PublicacaoOcupada as erro:
                # B9-11: a trava da publicação ocupada (C4) é desta empresa e deste tipo; os XMLs dela já foram
                # gravados antes da reorganização. As outras empresas e tipos da rodada seguem. A trava da empresa
                # (abrir_empresa) continua interrompendo a rodada: nesse caso nada foi gravado (C10-P3-R2).
                log.warning("   %s %s: %s", t.nome, nome, erro)
                detalhes[tipo] = {"arquivos": 0, "repetidos": 0, "notas": 0, "valor": 0.0, "sem_notas": False,
                                  "situacao": "erro", "mensagem": str(erro)}
                falhas.append(f"{nome}: {erro}")
                continue
            conferencia_xml = r.get("conferencia_xml") if r else None
            ausencia_inconsistente = chave in recolha.ausencias_ambiguas
            detalhes[tipo] = {"arquivos": r["novos"] if r else 0, "repetidos": r["repetidos"] if r else 0,
                              "notas": r["notas"] if r else 0, "valor": r["valor"] if r else 0.0, "sem_notas": bool(sem)}
            if r:
                detalhes[tipo].update(situacao="concluido", mensagem=f"{r['notas']} nota(s), {arquivos.reais(r['valor'])}")
            elif not envio.ok:
                detalhes[tipo].update(situacao="erro", mensagem=envio.resposta or "consulta não aceita")
            elif sem:
                detalhes[tipo].update(situacao="sem_movimento", mensagem="sem notas no período")
            elif not final:
                detalhes[tipo].update(situacao="aguardando", mensagem="aguardando o ATF; o robô lê as mensagens de novo no final")
            else:
                aviso = ("o ATF entregou só cancelamento ou carta de correção, sem as notas; o arquivo ficou guardado" if so_eventos
                         else "o ATF não entregou em Minhas Mensagens")
                if ausencia_inconsistente:
                    aviso = ("A caixa informou ausência, mas o HTML mostrou notas. Confira a divergência."
                             if envio.notas_html else "A caixa informou ausência sem identificar a consulta. Confira.")
                detalhes[tipo].update(situacao="erro", mensagem=aviso)
                if ausencia_inconsistente:
                    falhas.append(f"{nome}: {aviso}")
            if r and r.get("ilegiveis"):  # os válidos contam; o original ilegível fica para conferência
                aviso = (f"{len(r['ilegiveis'])} arquivo(s) da competência ilegível(is) ({', '.join(r['ilegiveis'])}), "
                         "preservado(s) na pasta. O total considera só os arquivos legíveis. Confira.")
                detalhes[tipo].update(situacao="erro", mensagem=f"{r['notas']} nota(s), {arquivos.reais(r['valor'])}; {aviso}",
                                      ilegiveis=list(r["ilegiveis"]))
                falhas.append(f"{nome}: {aviso}")
                exige_conferencia = True
            if r:
                detalhes[tipo]["competencia"] = f"{t.inicio:%Y-%m}"  # o sino confere a execução mais recente de cada competência
            if r and (r.get("pdf_pendente") or r.get("pdf_refeitos")):  # o danificado que só saiu está entre os pendentes
                # Se houver divergência, a pendência dos PDFs restantes sai junto com o aviso de conferência.
                pendente, refeitos = list(r.get("pdf_pendente") or []), list(r.get("pdf_refeitos") or [])
                detalhes[tipo]["pdf"] = {"pendentes": len(pendente), "chaves": pendente[:20], "refeitos": refeitos[:10]}
                if pendente and not conferencia_xml:
                    aviso = (f"PDF de {len(pendente)} nota(s) ainda não foi gerado; os XML estão completos. "
                             f"{arquivos.ONDE_VER_PDF}")
                    falhas.append(f"{nome}: {aviso}")
                    log.warning("   %s %s: %s", t.nome, nome, aviso)
                    if self.confirmar_entrega_drive:
                        detalhes[tipo].update(situacao="erro", mensagem=aviso)
                        exige_conferencia = True
                        if not (r["ilegiveis"] or incerta):
                            so_pdf.add(tipo)  # o XML está completo e não espera o PDF
                if r.get("pdf_retirados"):
                    partes.append(f"{nome}: {len(r['pdf_retirados'])} PDF(s) danificado(s) retirado(s) da pasta até o robô conseguir refazer")
                if refeitos:
                    partes.append(f"{nome}: {len(refeitos)} PDF(s) danificado(s) refeito(s); veja o {arquivos.AVISO_DO_SISTEMA}")
                    log.warning("   %s %s: PDF danificado refeito: %s", t.nome, nome, "; ".join(refeitos[:10]))
            if r:
                total_notas += r["notas"]
                if conferencia_xml and chave in faltam and not final:
                    faltando.append(nome)
                if not conferencia_xml:
                    partes.append(f"{nome}: {r['notas']} nota(s), {arquivos.reais(r['valor'])}")
                log.info("   %s %s: %d arquivo(s) novo(s), %d nota(s), %s — %s", t.nome, nome, r["novos"], r["notas"],
                         arquivos.reais(r["valor"]), r["pasta"])
            elif not envio.ok:
                falhas.append(f"{nome}: {envio.resposta or 'consulta não aceita'}")
            elif sem:
                sem_notas.append(nome)
                log.info("   %s %s: sem notas", t.nome, nome)
            else:
                faltando.append(nome)
            if incerta and not conferencia_xml:
                aviso = "Resposta do ATF ilegível ou sem confirmação de ausência de dados. Confira os anexos."
                detalhes[tipo].update(situacao="erro", mensagem=aviso, sem_notas=False)
                falhas.append(f"{nome}: {aviso}")
                exige_conferencia = True
            if conferencia_xml:
                conferencias_xml[tipo] = conferencia_xml
                quantas = conferencia_xml["quantidade"]
                subtotal = f"Subtotal parcial de {arquivos.reais(r['valor'])} em {r['notas']} nota(s) sem divergência"
                aviso = f"XMLs divergentes em {quantas} chave(s). {subtotal}. As chaves divergentes ficaram fora da apuração."
                if conferencia_xml["copias_destacadas"] and conferencia_xml["aviso_gravado"]:
                    aviso += f" {arquivos.ONDE_CONFERIR}"
                else:
                    aviso += " Não foi possível gravar todos os arquivos de conferência. Fale com a LotiVisse antes de importar."
                if conferencia_xml.get("pdf_incompleto"):
                    aviso += " O PDF das notas sem divergência ainda está incompleto."
                if conferencia_xml.get("pdfs_danificados_retirados"):
                    aviso += " PDFs danificados anteriores foram retirados da pasta ativa."
                if r["ilegiveis"]:
                    aviso += " " + detalhes[tipo]["mensagem"]
                detalhes[tipo].update(situacao="erro", mensagem=aviso, sem_notas=False)
                falhas.append(f"{nome}: {aviso}")
                exige_conferencia = True
            if self.confirmar_entrega_drive and baixados and r and detalhes[tipo]["situacao"] == "concluido":
                try:
                    entrega[tipo], selecao = self._arquivos_entrega(t, tipo, baixados, r)
                    detalhes[tipo]["importacao_xml"] = selecao
                except (IdentidadeArmazenamentoInvalida, OSError, ValueError) as erro:
                    log.warning("Não foi possível identificar a entrega de %s: %s", nome, erro)
                    aviso = "A coleta terminou, mas não foi possível conferir os arquivos locais para a entrega no Drive."
                    detalhes[tipo].update(situacao="erro", mensagem=aviso)
                    falhas.append(f"{nome}: {aviso}")
                    exige_conferencia = True

        destino = self.cfg["pastas"]["destino"]
        with self._pasta_empresa(t) as resolvida:
            pasta = referencia_pasta(destino, resolvida)
        if sem_notas:
            partes.append("sem notas em " + ", ".join(sem_notas))
        if faltando and not final:
            partes.append(f"{', '.join(faltando)}: aguardando o ATF (o robô lê as mensagens de novo no final)")
        elif faltando:
            partes.append(f"o ATF não entregou {', '.join(faltando)} em Minhas Mensagens "
                          f"({self.cfg['atf']['leituras_mensagens']} leituras e mais uma no final)")
        if falhas:
            partes.append("; ".join(falhas))
        msg = "; ".join(partes).removesuffix(".") + "."
        if exige_conferencia or (faltando and final):
            status = "erro"
        elif any(d["arquivos"] or d["repetidos"] for d in detalhes.values()):
            status = "concluido"
        elif faltando or falhas:
            status = "erro"
        else:
            status = "sem_notas"
        if self.atf is not None and self.atf.bloqueada(t.ie):  # repetir sozinho não resolve: alguém precisa dar o acesso
            for detalhe in detalhes.values():
                if detalhe.get("situacao") == "erro":
                    detalhe["motivo"] = "sem_acesso"
        if conferencias_xml:
            detalhes["conferencia_xml"] = {"competencia": f"{t.inicio:%Y-%m}", "servicos": conferencias_xml}
        return Resultado(status, msg[:1].upper() + msg[1:], total_notas, detalhes, pasta,
                         pendente=bool(faltando) and not final, entrega=entrega,
                         prontos=so_pdf | {tipo for tipo, d in detalhes.items() if d.get("situacao") == "concluido"})

    @property
    def login_aberto(self) -> str:
        return self.atf.login_atual if self.atf else ""

    def encerrar_sessao_ociosa(self):
        if self.atf and self.atf.login_atual and not self.atf.sessao_valida(self.atf.login_atual):
            self.atf.sair(silencioso=True)

    def fechar(self):
        if self.atf is not None:
            try:
                self.atf.sair(silencioso=True)
            except Exception:
                pass
        if self.chrome is not None:
            self.chrome.fechar()
        self.atf = None
        self.chrome = None
        self.sessao_por_contexto = None


    def _pasta_empresa(self, t: Trabalho):
        return abrir_empresa(self.cfg["pastas"]["destino"], t.contexto, gera_danfe_atf=arquivos.GERAR_PDF)


    def _area(self, t: Trabalho, area: str) -> Path:
        return area_do_contexto(self.cfg["pastas"]["destino"], area, *t.escopo, t.execucao_id)

    def _guardar_para_conferencia(self, t: Trabalho, baixados):
        if baixados:
            arquivos.salvar_nao_identificados(baixados, self._area(t, "_nao_identificados"))


    def _diagnostico(self, t: Trabalho) -> Diagnostico:
        return Diagnostico(self._area(t, "_diagnostico"), t.login)


    def _executar_rodada(self, trabalhos: list[Trabalho]) -> list[Resultado]:
        login, senha = trabalhos[0].login, trabalhos[0].senha
        if self._impressao(login, senha) in self.recusados:
            return [Resultado("senha_invalida", f"O ATF já recusou o login {login} nesta rodada; não tentei de novo "
                                                "para não bloquear o acesso. Atualize a senha e agende de novo.")] * len(trabalhos)
        try:
            self._garantir_chrome(self._diagnostico(trabalhos[0]))
            return self._rodada(trabalhos)
        except SenhaInvalida as e:
            self.recusados.add(self._impressao(login, senha))
            return [Resultado("senha_invalida", f"Login {login} recusado pelo ATF: {e}")] * len(trabalhos)
        except SiteForaDoAr as e:
            return [Resultado("fora_do_ar", f"ATF fora do ar: {e} Agende de novo mais tarde.")] * len(trabalhos)
        except EtapaNaoConcluida as e:
            log.info("   motivo: %s", e)
            mensagem = str(e)
            return [Resultado("erro", mensagem)] * len(trabalhos)
        except (ChromeIndisponivel, MensagensIndisponiveis, ContratoPortalIndisponivel):
            raise
        except ERROS_ARMAZENAMENTO as erro:
            log.warning("Falha no armazenamento por contexto: %s", erro)
            return [Resultado("erro", str(erro)) for _ in trabalhos]
        except Exception:
            log.exception("   falha inesperada")
            self.fechar()  # conexão com o Chrome pode ter caído: recomeça na próxima
            return [Resultado("erro", FALHA_NO_RETORNO)] * len(trabalhos)


    def _periodos_mei(self, t: Trabalho):
        destino = self.cfg["pastas"]["destino"]
        refazer = self.cfg["mei"]["refazer_ano"]
        return mei.periodos(destino, t.contexto, t.inicio, refazer)


    def _salvar_mei(self, t: Trabalho, emissao: Emissao):
        destino = self.cfg["pastas"]["destino"]
        dados = emissao.dados
        try:
            resumo = mei.salvar(destino, t.contexto, f"{t.inicio:%Y-%m}", dados, consultado_em=agora())
        except (ValueError, TypeError, OSError, ArmazenamentoOcupado) as erro:
            emissao.ok, emissao.resposta = False, str(erro)
            return
        dados["resumo"] = resumo
        if not resumo["planilha_pendente"]:
            self._anotar_gravados(t, "mei", [Path(resumo["pasta"]) / f"Faturamento MEI {t.inicio.year:04d}.xlsx"])
        if self.ao_mei is not None:
            try:
                self.ao_mei(t, resumo)
            except ContratoPortalIndisponivel:
                raise
            except Exception as erro:  # O histórico salvo pode ser reenviado depois.
                log.warning("   faturamento MEI não enviado ao portal: %s", erro)


    def _salvar_originais(self, t: Trabalho, tipo: str, baixados, *, versoes_a_conferir=()):
        with self._pasta_empresa(t) as pasta:
            r = arquivos.salvar_originais(baixados, pasta, arquivos.Alvo(t.ie, t.cnpj, [tipo]), tipo,
                                          f"{t.inicio:%Y-%m}", versoes_a_conferir=versoes_a_conferir,
                                          periodo=(t.inicio, t.fim), trava_publicacao=self._trava_publicacao,
                                          ja_decididas=lambda divergencias: self._ja_decididas(t, divergencias))
        if r:
            pdfs = [Path(r["pasta"]) / arquivos.PASTA_PDF / nome for nome in r["pdfs_cte_entrega"]]
            self._anotar_gravados(t, tipo, [*r["guardados"], *r["a_conferir"], *(p for p in pdfs if p.is_file())])
        return r

    @staticmethod
    def _ja_decididas(t: Trabalho, divergencias: dict) -> dict:
        """Sem resposta do banco, a nota continua divergente: melhor avisar de novo do que contar a versão errada."""
        try:
            escolhas = t.conferencias_decididas() if t.conferencias_decididas else {}
        except Exception as erro:
            log.warning("   escolhas da conferência não consultadas: %s", type(erro).__name__)
            return {}
        return {chave: vale for chave, versoes in divergencias.items() if (c := escolhas.get(f"nota:{chave}"))
                and (vale := selecao.vigente(versoes, selecao.Conferencia.do_banco(c)))}

    def _salvar_documentos(self, t: Trabalho, tipo: str, baixados) -> None:
        with self._pasta_empresa(t) as pasta:
            r = arquivos.salvar_documentos(baixados, pasta, tipo, f"{t.inicio:%Y-%m}")
        self._anotar_gravados(t, tipo, r["guardados"])

    def _anotar_gravados(self, t: Trabalho, tipo: str, caminhos) -> None:
        """O mesmo serviço grava mais de uma vez na rodada. A pasta dos PDFs muda de nome com o total: caminho antigo sai."""
        raiz = Path(self.cfg["pastas"]["destino"]).resolve()
        antes = {c: md5 for c, md5 in t.gravados.get(tipo, {}).items() if (raiz / c).is_file()}
        t.gravados[tipo] = antes | {Path(c).relative_to(raiz).as_posix(): entrega_drive.assinatura(Path(c)) for c in caminhos}

    def _trava_publicacao(self):
        """01-D (C4): a trava da publicação no Drive (timer e entrega por tarefa), com a espera do timer (flock -w 60)."""
        return entrega_drive.trava_publicacao(self.cfg["pastas"]["destino"])

    def _arquivos_entrega(self, t: Trabalho, tipo: str, baixados, resultado: dict) -> tuple[dict, dict]:
        raiz = Path(self.cfg["pastas"]["destino"]).resolve()
        esperados = {hashlib.md5(dados, usedforsecurity=False).hexdigest() for _, dados in baixados}
        arquivos_entrega = {}
        selecionados = {}
        importaveis = resultado["importaveis"]
        alvo = arquivos.Alvo(t.ie, t.cnpj, [tipo])
        inicio, fim = t.inicio.isoformat(), t.fim.isoformat()
        with self._pasta_empresa(t) as empresa:
            competencia = f"{t.inicio:%Y-%m}"
            mes = pasta_da_competencia(empresa, competencia)
            nome = arquivos.TIPOS[tipo]
            for original in arquivos._originais_do_tipo(mes, nome, competencia):
                dados = original.read_bytes()
                assinatura = hashlib.md5(dados, usedforsecurity=False).hexdigest()
                xmls, incompleto = arquivos.inspecionar_anexo(dados, original.name)
                if incompleto:
                    continue
                selecionaveis = {}
                for _, xml in xmls:
                    info = arquivos.ler_xml(xml)
                    if info is None or info.evento:
                        continue
                    if (not arquivos._destinos(info, [alvo]) or
                            info.emissao and not inicio <= info.emissao <= fim):
                        break
                    if info.chave in importaveis and info.chave not in selecionados:
                        sha256 = hashlib.sha256(xml).hexdigest()
                        if importaveis[info.chave] == sha256:
                            selecionaveis[info.chave] = {"arquivo": original.name, "sha256": sha256}
                else:
                    if selecionaveis or assinatura in esperados:
                        arquivos_entrega[original.relative_to(raiz).as_posix()] = assinatura
                        selecionados.update(selecionaveis)
                        esperados.discard(assinatura)
            if esperados:
                raise ValueError("Originais coletados ausentes na competência.")
            if selecionados.keys() != importaveis.keys():
                raise ValueError("XMLs selecionados para importação ausentes da entrega.")
            pasta_pdf = Path(resultado["pasta"]) / arquivos.PASTA_PDF
            pasta_pdf.relative_to(mes)
            if (tipo in ("nfe_entrada", "nfe_saida") and arquivos.GERAR_PDF and arquivos.drive_pdfs.AGRUPADO_NFE_ATF
                    and resultado["notas"]):
                registro = arquivos._ler_registro(pasta_pdf)
                partes = arquivos._partes_de_nfe(pasta_pdf, nome)
                if not registro or not partes or registro["sem_pdf"] or not arquivos._partes_conferidas(partes, registro):
                    raise ValueError("Conjunto obrigatório de DANFEs incompleto.")
                for parte in partes:
                    arquivos_entrega[parte.relative_to(raiz).as_posix()] = entrega_drive.assinatura(parte)
            for nome_pdf in resultado["pdfs_cte_entrega"]:
                pdf = arquivo_validado(pasta_pdf, nome_pdf)
                arquivos_entrega[pdf.relative_to(raiz).as_posix()] = entrega_drive.assinatura(pdf)
        return arquivos_entrega, {"competencia": competencia, "selecionados": selecionados}


FINAIS = ("concluido", "sem_movimento", "erro")
MOTIVO_CURTO = {"senha_invalida": "login recusado pelo ATF", "fora_do_ar": "ATF fora do ar; agende de novo mais tarde",
                "certificado": "certificado A1 ausente, vencido ou recusado"}


def detalhes_finais(tipos: list[str], r: Resultado, andamento: dict) -> dict:
    """Situação final de CADA serviço da empresa, com o motivo só daquele serviço. Se a rodada caiu no meio,
    o que já tinha terminado (andamento) continua valendo e o resto fica com um motivo curto."""
    detalhes = {k: dict(v) for k, v in (r.detalhes or {}).items()}
    for tipo in tipos:
        d = detalhes.get(tipo)
        if d and d.get("situacao"):
            continue
        feito = andamento.get(tipo) or {}
        if feito.get("situacao") in FINAIS:
            detalhes[tipo] = {**(d or {}), **feito}
            continue
        if r.status == "cancelado":
            continue
        motivo = MOTIVO_CURTO.get(r.status) or (
            "o ATF não devolveu o XML" if tipo in TIPO_TELA else "não foi concluído nesta execução")
        detalhes[tipo] = {**(d or {}), "situacao": "erro", "mensagem": motivo}
    return detalhes


def so_o_que_terminou(tipos: list[str], r: Resultado, andamento: dict) -> Resultado:
    """O escritório foi suspenso no meio da coleta (PO-78-38). O serviço que já tinha terminado, mesmo com aviso, é entregue na
    liberação; o que parou no caminho sai como cancelado, mesmo com arquivos guardados, e o pedido também, com o motivo dado pelo banco."""
    detalhes = {}
    for tipo in tipos:
        fim, feito = r.detalhes.get(tipo) or {}, andamento.get(tipo) or {}
        if fim.get("situacao") in ("concluido", "sem_movimento"):
            detalhes[tipo] = dict(fim)
        elif feito.get("situacao") in FINAIS:
            detalhes[tipo] = {**fim, **feito}
        else:  # o erro que só apareceu depois da parada é consequência dela
            detalhes[tipo] = {"situacao": "cancelado", "mensagem": ""}
    situacoes = {d["situacao"] for d in detalhes.values()}
    status = next((s for s in ("cancelado", "concluido", "erro") if s in situacoes), "sem_notas")
    prontos = {tipo for tipo, d in detalhes.items() if d["situacao"] != "cancelado"}
    return replace(r, status=status, detalhes=detalhes, mensagem="" if status == "cancelado" else r.mensagem,
                   entrega={tipo: a for tipo, a in r.entrega.items() if tipo in prontos},
                   gravados={tipo: a for tipo, a in r.gravados.items() if tipo in prontos})


def sem_permissao(mensagem_atf: str) -> str:
    """Texto do erro quando o login do ATF não tem acesso à empresa (os outros serviços dela são pulados)."""
    return (f"o login do ATF não tem permissão sobre esta empresa ({mensagem_atf.rstrip('.')}). Confira se o cliente "
            "autorizou o contador no ATF, ou use o login certo na planilha; os outros serviços desta empresa foram pulados")


def situacao_emissao(e) -> dict:
    """Situação de um serviço feito na hora (faturas, extrato, omissão, certidão, cartão, MEI)."""
    if e.arquivos:
        return {"situacao": "concluido", "mensagem": f"{len(e.arquivos)} arquivo(s)"}
    if e.dados.get("resumo"):
        if e.dados["resumo"].get("planilha_pendente"):
            return {"situacao": "erro", "mensagem": mei.PLANILHA_PENDENTE}
        return {"situacao": "sem_movimento" if e.dados["resumo"].get("sem_movimento") else "concluido",
                "mensagem": "faturamento do mês salvo"}
    if e.sem_dados:
        return {"situacao": "sem_movimento", "mensagem": e.resposta or "nada a emitir"}
    return {"situacao": "erro", "mensagem": e.resposta or "o ATF não devolveu o arquivo"}


def rodadas(trabalhos: list, tamanho: int, chave=lambda t: t.login):
    """Agrupa por login, em rodadas de até 'tamanho' empresas."""
    grupos: dict[str, list] = {}
    for t in trabalhos:
        grupos.setdefault(chave(t).lower(), []).append(t)
    for grupo in grupos.values():
        for i in range(0, len(grupo), max(1, tamanho)):
            yield grupo[i:i + tamanho]


def competencias(texto: str | None) -> list[tuple[date, date]]:
    """'09/2026' -> [setembro]; '01/2026-09/2026' (ou '01/2026 a 09/2026') -> um período por mês."""
    partes = re.split(r"\s*(?:-|\ba\b|até)\s*(?=\d{1,2}/\d{2,4}\s*$)", (texto or "").strip())
    if len(partes) == 1:
        return [competencia(texto)]
    inicio, _ = competencia(partes[0])
    _, fim = competencia(partes[1])
    if fim < inicio:
        raise ValueError("competência final antes da inicial")
    saida, atual = [], inicio
    while atual <= fim:
        saida.append(competencia(f"{atual.month}/{atual.year}"))
        atual = saida[-1][1] + timedelta(days=1)
    return saida


def competencia(texto: str | None) -> tuple[date, date]:
    """'09/2026' -> 01/09/2026 a 30/09/2026. Sem texto: o mês anterior."""
    if texto:
        mes, ano = (int(x) for x in texto.replace("-", "/").split("/"))
        if ano < 100:
            ano += 2000
    else:
        ref = date.today().replace(day=1) - timedelta(days=1)
        mes, ano = ref.month, ref.year
    return date(ano, mes, 1), date(ano, mes, calendar.monthrange(ano, mes)[1])


# ====================================================================== portal (Supabase)
class ContratoPortalIndisponivel(RuntimeError):
    pass


class ReservaTarefaPerdida(RuntimeError):
    """A tentativa deixou de ter autorização para publicar."""


def contexto_nfse(tarefa: dict) -> ContextoArmazenamento:
    return ContextoArmazenamento("portal", tarefa["org_id"], "nfse_nacional", "cnpj", tarefa["cnpj"],
                                 tarefa.get("nome") or "", tarefa.get("codigo") or "",
                                 tarefa.get("org_nome") or "")


class Portal:
    """Conversa com o Supabase usando a chave service_role (só neste computador)."""

    def __init__(self, url: str, chave: str, timeout: int = 60, site: str = ""):
        self.url = url.rstrip("/")
        self.site = (site or "").rstrip("/")
        self._chave = chave
        self.timeout = timeout
        self.cabecalhos = {"apikey": chave}
        if not chave.startswith("sb_"):  # chaves antigas (JWT) vão também no Authorization
            self.cabecalhos["Authorization"] = f"Bearer {chave}"

    def _r(self, metodo, caminho, **kw):
        cab = {**self.cabecalhos, **kw.pop("headers", {})}
        prazo = kw.pop("timeout", self.timeout)
        for _ in range(3):
            r = requests.request(metodo, f"{self.url}{caminho}", headers=cab, timeout=prazo,
                                 allow_redirects=False, **kw)  # seguir levaria a chave a outro endereço (C14-P3-03)
            # duas operações se cruzaram e o banco desfez esta por inteiro: repetir é seguro
            if r.status_code < 400 or '"40P01"' not in r.text:
                break
        if r.status_code == 404 and caminho in (
            "/rest/v1/rpc/xml_nfse_reservar_lote", "/rest/v1/rpc/xml_atualizar_tarefa_reservada",
            "/rest/v1/rpc/xml_devolver_tarefa_reservada", "/rest/v1/rpc/xml_atf_reservar_lote",
            "/rest/v1/rpc/xml_renovar_reservas_atf", "/rest/v1/rpc/xml_mei_registrar_tarefa_reservada",
            "/rest/v1/rpc/xml_mei_registrar_contexto", "/rest/v1/rpc/xml_nfe_confirmar", "/rest/v1/rpc/xml_nfe_devolver",
            "/rest/v1/rpc/xml_entrega_registrar", "/rest/v1/rpc/xml_entrega_autorizar",
            "/rest/v1/rpc/xml_entrega_confirmar", "/rest/v1/rpc/xml_entrega_anotar",
            "/rest/v1/rpc/xml_entrega_anotar_falha",
            "/rest/v1/rpc/xml_entrega_rota", "/rest/v1/rpc/xml_entrega_encerrar", "/rest/v1/rpc/xml_pastas_pendentes",
            "/rest/v1/rpc/xml_tarefa_adiar", "/rest/v1/rpc/xml_tarefa_confirmar_parada",
            "/rest/v1/rpc/xml_monitor_meses", "/rest/v1/rpc/xml_monitor_retirar_meses",
        ):
            raise ContratoPortalIndisponivel(f"Função {caminho.rsplit('/', 1)[-1]} indisponível. Confira o banco e a migração de integração.")
        if r.status_code >= 300:
            raise RuntimeError(f"{metodo} {caminho} -> {r.status_code}: {r.text[:300]}")
        return r

    def pegar_lote(self, robo: str, login_aberto: str, maximo: int) -> list[dict]:
        """Tarefas liberadas de UM login (de preferência o que já está aberto no ATF)."""
        return self._r("POST", "/rest/v1/rpc/xml_atf_reservar_lote",
                       json={"p_robo": robo, "p_login": login_aberto, "p_max": maximo}).json() or []

    def pegar_lote_nfse(self, robo: str, maximo: int) -> list[dict]:
        """Tarefas liberadas da NFS-e (Portal Nacional), cada uma com o certificado A1 cifrado."""
        return self._r("POST", "/rest/v1/rpc/xml_nfse_reservar_lote", json={"p_robo": robo, "p_max": maximo}).json() or []

    def meses_nfse_consultados(self, tarefa: str, cnpj: str, competencia: str, *, org_id: str) -> list[str]:
        """O banco, e não as pastas do PC, comprova os meses consultados (inclusive zero)."""
        tarefas = self._r("GET", "/rest/v1/xml_tarefas", params={
            "select": "org_id,ie", "id": f"eq.{tarefa}"}).json()
        if len(tarefas) != 1 or tarefas[0]["org_id"] != org_id or tarefas[0]["ie"] != cnpj:
            raise RuntimeError("Tarefa NFS-e não encontrada para consultar o histórico")
        ano = competencia[:4]
        meses = self._r("GET", "/rest/v1/xml_mei_nfse_meses", params={
            "select": "competencia", "org_id": f"eq.{org_id}", "cnpj": f"eq.{cnpj}",
            "and": f"(competencia.gte.{ano}-01-01,competencia.lte.{competencia[:7]}-01)"}).json()
        return [m["competencia"][:7] for m in meses]

    def historico_nfse(self, cnpj: str, *, org_id: str):
        """O que já foi entregue e registrado: faturamento de cada mês e serviço pedido que saiu sem notas (PO-78-39 e 40). Vale a
        hora da consulta: com a pasta nova, o pedido só termina quando o Drive confirma."""
        import nfse
        meses = self._r("GET", "/rest/v1/xml_mei_nfse_meses", params={
            "select": "competencia,valor,quantidade", "org_id": f"eq.{org_id}", "cnpj": f"eq.{cnpj}"}).json()
        pedidos = self._r("GET", "/rest/v1/xml_agendamentos", params={
            "select": "competencia,xml_tarefas!inner(iniciado_em,tipos," + ",".join(
                f"{s}:detalhes->{s}->sem_notas" for s in nfse.SERVICO_DO_ARQUIVO.values()) + ")",
            "org_id": f"eq.{org_id}", "origem": "eq.nfse", "xml_tarefas.ie": f"eq.{cnpj}",
            "xml_tarefas.status": "in.(concluido,sem_notas,entregando)"}).json()
        historico = nfse.Historico({m["competencia"][:7]: (float(m["valor"]), m["quantidade"]) for m in meses})
        tarefas = [(t, p["competencia"][:7]) for p in pedidos for t in p["xml_tarefas"] if t["iniciado_em"]]
        for t, mes in sorted(tarefas, key=lambda x: x[0]["iniciado_em"]):
            for servico in nfse.SERVICO_DO_ARQUIVO.values():
                if t[servico]:
                    historico.sem_notas.setdefault(mes, {})[servico] = datetime.fromisoformat(t["iniciado_em"])
                elif servico in t["tipos"]:  # pedido de novo e com notas: vale o arquivo da pasta
                    historico.sem_notas.get(mes, {}).pop(servico, None)
        return historico

    def atualizar_tarefa_reservada(self, tarefa: dict, campos: dict) -> bool:
        if not tarefa.get("tentativa_id"):
            raise ReservaTarefaPerdida("A fila não informou o identificador da tentativa.")
        resposta = self._r("POST", "/rest/v1/rpc/xml_atualizar_tarefa_reservada", json={
            "p_tarefa": tarefa["id"], "p_tentativa": tarefa["tentativa_id"], "p_campos": campos,
        })
        return resposta.json() is True

    def renovar_reservas_atf(self, tentativas: list[str]):
        self._r("POST", "/rest/v1/rpc/xml_renovar_reservas_atf", json={"p_tentativas": tentativas})

    def devolver_tarefa_reservada(self, tarefa: dict) -> bool:
        resposta = self._r("POST", "/rest/v1/rpc/xml_devolver_tarefa_reservada", json={
            "p_tarefa": tarefa["id"], "p_tentativa": tarefa["tentativa_id"],
        })
        return resposta.json() is True

    def adiar_tarefa(self, tarefa: dict, mensagem: str) -> bool:
        """Volta à fila para tentar em alguns minutos. False: já esperou demais, a tentativa caiu ou o banco é antigo."""
        try:
            return self._r("POST", "/rest/v1/rpc/xml_tarefa_adiar", json={
                "p_tarefa": tarefa["id"], "p_tentativa": tarefa["tentativa_id"], "p_mensagem": mensagem}).json() is True
        except ContratoPortalIndisponivel:
            return False

    def confirmar_parada(self, tarefa: dict) -> None:
        """A tentativa cancelada foi largada: a tela deixa de mostrar "Cancelando". Se falhar, o prazo da reserva resolve."""
        try:
            self._r("POST", "/rest/v1/rpc/xml_tarefa_confirmar_parada",
                    json={"p_tarefa": tarefa["id"], "p_tentativa": tarefa["tentativa_id"]})
        except Exception as e:
            log.warning("   parada da tarefa %s não confirmada no portal: %s", tarefa["id"], type(e).__name__)

    # Registro de entrega (PO-78-31): a coleta termina no banco e a entrega no Drive segue sem ocupar a vaga dela.
    def _entrega(self, funcao: str, tarefa: dict, **campos) -> bool:
        return self._r("POST", f"/rest/v1/rpc/xml_entrega_{funcao}", json={
            "p_tarefa": tarefa["id"], "p_tentativa": tarefa["tentativa_id"], **campos}).json() is True

    def rpc(self, funcao: str, **argumentos):
        return self._r("POST", f"/rest/v1/rpc/{funcao}", json=argumentos).json()

    def entrega_registrar(self, tarefa: dict, campos: dict, lista: list[dict]) -> bool | None:
        """True: registrada. False: a tentativa não vale mais. None: o banco ainda não tem o registro de entrega."""
        try:
            return self._entrega("registrar", tarefa, p_campos=campos, p_arquivos=lista)
        except ContratoPortalIndisponivel:
            return None

    def entrega_rota(self, tarefa: dict) -> str | None:
        """Por onde sai a entrega: vazio (por tarefa), preparando, nova (pela pasta) ou pausada. None: tentativa encerrada."""
        try:
            return self.rpc("xml_entrega_rota", p_tarefa=tarefa["id"], p_tentativa=tarefa["tentativa_id"])
        except ContratoPortalIndisponivel:
            return ""

    def entrega_encerrar(self, tarefa: dict, arquivos: dict[str, dict]) -> bool:
        return self._entrega("encerrar", tarefa, p_arquivos=arquivos)

    def entrega_antecipada(self, tarefa: dict, servicos: list[str], mensagem: str | None = None) -> bool:
        return self.rpc("xml_entrega_antecipada", p_tarefa=tarefa["id"], p_tentativa=tarefa["tentativa_id"], p_servicos=servicos, p_mensagem=mensagem)

    def pastas_pendentes(self) -> list[dict]:
        try:
            return self.rpc("xml_pastas_pendentes")
        except ContratoPortalIndisponivel:
            return []

    def entregas_a_tentar(self) -> list[dict]:
        return self._r("GET", "/rest/v1/xml_tarefas", params={
            "select": "tentativa_id,entrega_tentar_em", "status": "eq.entregando", "order": "entrega_tentar_em.desc",
            "entrega_tentar_em": "not.is.null"}).json()

    def entrega_autorizar(self, tarefa: dict) -> bool:
        return self._entrega("autorizar", tarefa)

    def entrega_confirmar(self, tarefa: dict, caminho: str, md5: str) -> bool:
        return self._entrega("confirmar", tarefa, p_caminho=caminho, p_md5=md5)

    def entrega_anotar(self, tarefa: dict, mensagem: str, caminho: str | None = None) -> bool:
        try:
            return self._entrega("anotar_falha", tarefa, p_mensagem=mensagem, p_caminho=caminho,
                                 p_codigo=None if caminho else entrega_drive.codigo_da_falha(mensagem))  # o motivo do pedido vai no fim da passada
        except ContratoPortalIndisponivel:  # banco sem a migração 20261230100000: só o aviso
            return self._entrega("anotar", tarefa, p_mensagem=mensagem, p_caminho=caminho)

    def avisar_mei(self, ie: str, *, org_id: str | None = None) -> dict:
        """Pede ao portal que confira os limites desse MEI e mande o alerta à equipe (sem esperar o dia seguinte)."""
        if not self.site:
            return {}
        r = requests.post(f"{self.site}/api/robo/alertas-mei", json={"ie": ie, **({"org_id": org_id} if org_id else {})}, headers={"x-robo-chave": self._chave},
                          timeout=self.timeout)
        if r.status_code >= 400:
            raise RuntimeError(f"alertas MEI -> {r.status_code}: {r.text[:200]}")
        return r.json()

    def avisar_entrega_parada(self) -> dict:
        """Pede ao portal que mande à LotiVisse o e-mail das entregas paradas. Quem sabe se há o que avisar é o banco."""
        if not self.site:
            return {}
        r = requests.post(f"{self.site}/api/robo/entrega-parada", headers={"x-robo-chave": self._chave}, timeout=self.timeout)
        if r.status_code >= 400:
            raise RuntimeError(f"aviso de entrega parada -> {r.status_code}")
        return r.json()

    def situacao_escritorios(self) -> tuple[list[str], list[str]]:
        """PO-78-27/28: (suspensos, ativos), a lista inteira ou erro (regra em suspensos.ler_situacao)."""
        import suspensos

        def pedir(params):
            r = self._r("GET", "/rest/v1/organizacoes", headers={"Prefer": "count=exact"}, timeout=PRAZO_SUSPENSOS,
                        params=params)
            return r.json(), r.headers.get("Content-Range", "")
        return suspensos.ler_situacao(pedir)

    def suspensoes_em_processamento(self) -> dict[str, str | None]:
        """PO-78-28: escritórios suspensos cuja suspensão ainda não foi confirmada, com a marca de cada suspensão."""
        linhas = self._r("GET", "/rest/v1/organizacoes", timeout=PRAZO_SUSPENSOS, params={
            "select": "id,suspensa_em", "ativo": "is.false", "suspensao_efetiva_em": "is.null"}).json()
        if not isinstance(linhas, list):
            raise RuntimeError("Resposta inesperada ao listar suspensões em processamento.")
        return {linha["id"]: linha["suspensa_em"] for linha in linhas}

    def confirmar_suspensoes(self, marcas: dict[str, str | None]) -> int:
        """PO-78-28: marca a suspensão como completa. A marca é a lida antes da conferência: se o escritório foi
        reativado e suspenso de novo nesse meio tempo, a suspensão nova não é confirmada."""
        return self._r("POST", "/rest/v1/rpc/xml_confirmar_suspensoes", timeout=PRAZO_SUSPENSOS,
                       json={"p_orgs": list(marcas), "p_suspensas_em": list(marcas.values())}).json()

    def motivo_recusa(self, tarefa: dict) -> str | None:
        """Por que a tentativa foi recusada (Spec 01, C-3): tentativa, escritorio_inativo, cancelada, inexistente,
        entregue (a entrega já terminou)."""
        return self._r("POST", "/rest/v1/rpc/xml_tarefa_motivo_recusa",
                       json={"p_tarefa": tarefa["id"], "p_tentativa": tarefa.get("tentativa_id")}).json()

    def pegar_monitor(self, robo: str, maximo: int) -> list[dict]:
        """Monitor Fiscal: empresas cuja consulta diária da NF-e venceu, com o certificado A1 cifrado."""
        return self._r("POST", "/rest/v1/rpc/xml_nfe_pegar_monitor", json={"p_robo": robo, "p_max": maximo}).json() or []

    def confirmar_monitor(self, m: dict) -> bool:
        """NF-e recebidas: confirma e prorroga a reserva (tentativa vigente e escritório ativo)."""
        return self._r("POST", "/rest/v1/rpc/xml_nfe_confirmar",
                       json={"p_id": m["id"], "p_tentativa": m["tentativa_id"]}).json() is True

    def devolver_monitor(self, m: dict) -> bool:
        """Devolve à fila só a reserva desta tentativa (nunca a de outra execução)."""
        return self._r("POST", "/rest/v1/rpc/xml_nfe_devolver",
                       json={"p_id": m["id"], "p_tentativa": m["tentativa_id"]}).json() is True

    def lacunas_monitor(self, m: dict) -> dict | None:
        """NF-e recebidas: os NSU que não abriram em rodadas anteriores. None: reserva perdida."""
        return self._r("POST", "/rest/v1/rpc/xml_nfe_lacunas", json={"p_id": m["id"], "p_tentativa": m["tentativa_id"]}).json()

    def buscas_monitor(self, origem: str, m: dict) -> list[dict]:
        """As notas que o escritório mandou procurar e que ainda não estão no acervo (PO-78-47)."""
        return self._r("POST", "/rest/v1/rpc/xml_monitor_buscas_abertas",
                       json={"p_origem": origem, "p_id": m["id"], "p_tentativa": m["tentativa_id"]}).json() or []

    def responder_buscas(self, origem: str, m: dict, respostas: list[dict]) -> None:
        self._r("POST", "/rest/v1/rpc/xml_monitor_buscas_responder",
                json={"p_origem": origem, "p_id": m["id"], "p_tentativa": m["tentativa_id"], "p_respostas": respostas})

    def concluir_monitor(self, mid: str, r: dict, tentativa: str | None = None) -> int:
        return self._r("POST", "/rest/v1/rpc/xml_nfe_concluir", json={
            "p_id": mid, "p_ultimo_nsu": r.get("ultimo_nsu") or 0, "p_max_nsu": r.get("max_nsu") or 0,
            "p_notas": r.get("notas") or [], "p_status": r["status"], "p_mensagem": r.get("mensagem", "")[:500],
            "p_espera_minutos": r.get("espera_minutos") or 0, "p_tentativa": tentativa,
            # gravados com as notas e o NSU, na mesma transação; só vão quando o banco já informou o registro
            **({} if r.get("lacunas") is None else {"p_lacunas": r["lacunas"]})}).json() or 0

    def pegar_nfce(self, robo: str, maximo: int) -> list[dict]:
        """Monitor NFC-e: empresas cuja consulta venceu, com o A1 cifrado, as séries e o que falta em cada nota."""
        r = self._r("POST", "/rest/v1/rpc/xml_nfce_pegar_monitor", json={"p_robo": robo, "p_max": maximo})
        return r.json() or []

    def confirmar_nfce(self, tarefa: dict) -> bool:
        return self._r("POST", "/rest/v1/rpc/xml_nfce_confirmar",
                       json={"p_id": tarefa["id"], "p_tentativa": tarefa["tentativa_id"]}).json() is True

    def devolver_nfce(self, tarefa: dict) -> bool:
        return self._r("POST", "/rest/v1/rpc/xml_nfce_devolver",
                       json={"p_id": tarefa["id"], "p_tentativa": tarefa["tentativa_id"]}).json() is True

    def concluir_nfce(self, tarefa: dict, r: dict) -> int | None:
        return self._r("POST", "/rest/v1/rpc/xml_nfce_concluir", json={
            "p_id": tarefa["id"], "p_tentativa": tarefa["tentativa_id"],
            "p_series": r.get("series") or [], "p_notas": r.get("notas") or [], "p_status": r["status"],
            "p_mensagem": (r.get("mensagem") or "")[:500], "p_espera_minutos": r.get("espera_minutos") or 0,
            "p_reconsultado": bool(r.get("reconsultado"))}).json()

    def pegar_nfe_emitidas(self, robo: str, maximo: int) -> list[dict]:
        """Monitor NF-e emitidas: empresas cuja consulta venceu, com o A1 cifrado, as séries e o que falta."""
        r = self._r("POST", "/rest/v1/rpc/xml_nfe_emit_pegar_monitor", json={"p_robo": robo, "p_max": maximo})
        return r.json() or []

    def confirmar_nfe_emitidas(self, tarefa: dict) -> bool:
        return self._r("POST", "/rest/v1/rpc/xml_nfe_emit_confirmar",
                       json={"p_id": tarefa["id"], "p_tentativa": tarefa["tentativa_id"]}).json() is True

    def devolver_nfe_emitidas(self, tarefa: dict) -> bool:
        return self._r("POST", "/rest/v1/rpc/xml_nfe_emit_devolver",
                       json={"p_id": tarefa["id"], "p_tentativa": tarefa["tentativa_id"]}).json() is True

    def concluir_nfe_emitidas(self, tarefa: dict, r: dict) -> int | None:
        return self._r("POST", "/rest/v1/rpc/xml_nfe_emit_concluir", json={
            "p_id": tarefa["id"], "p_tentativa": tarefa["tentativa_id"],
            "p_series": r.get("series") or [], "p_notas": r.get("notas") or [], "p_status": r["status"],
            "p_mensagem": (r.get("mensagem") or "")[:500], "p_espera_minutos": r.get("espera_minutos") or 0,
            "p_reconsultado": bool(r.get("reconsultado"))}).json()

    def registrar_saldo(self, servico: str, saldo: float | None, unidade: str, usos: int, aviso: str | None):
        """Painel de saldos das APIs pagas (só o administrador vê)."""
        self._r("POST", "/rest/v1/rpc/xml_api_registrar_saldo", json={
            "p_servico": servico, "p_saldo": saldo, "p_unidade": unidade, "p_usos": int(usos),
            "p_aviso": None if aviso is None else aviso[:300]})

    def sinal(self, robo: str, info: dict):
        self._r("POST", "/rest/v1/xml_robos", json={"id": robo, "ultimo_sinal": agora(), "versao": VERSAO, "info": info},
                headers={"Prefer": "resolution=merge-duplicates,return=minimal"})


    def registrar_mei_tarefa(self, tarefa: dict, contexto: ContextoArmazenamento, meses: dict,
                            inicio_atividade: str | None) -> int | None:
        if (contexto.tipo_contexto, contexto.origem, contexto.tipo_documento) != ("portal", "sefaz_pb", "ie"):
            raise IdentidadeArmazenamentoInvalida("Só uma tarefa SEFAZ do portal pode enviar MEI.")
        resposta = self._r("POST", "/rest/v1/rpc/xml_mei_registrar_tarefa_reservada", json={
            "p_tarefa": tarefa["id"], "p_tentativa": tarefa["tentativa_id"],
            "p_org": contexto.contexto_id, "p_ie": contexto.documento,
            "p_meses": meses, "p_inicio_atividade": inicio_atividade,
        })
        return None if resposta.status_code == 204 else resposta.json()


    def registrar_mei_contexto(self, org: str, ie: str, meses: dict, inicio_atividade: str | None) -> int:
        return self._r("POST", "/rest/v1/rpc/xml_mei_registrar_contexto", json={
            "p_org": org, "p_ie": ie, "p_meses": meses, "p_inicio_atividade": inicio_atividade,
        }).json() or 0


def agora() -> str:
    return datetime.now(timezone.utc).isoformat()


class Robo:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        p = cfg["portal"]
        if not p["supabase_url"] or not p["chave_service_role"]:
            sys.exit("Configure 'portal.supabase_url' e 'portal.chave_service_role' no config.json "
                     "(veja web/IMPLANTACAO.md).")
        self.portal = Portal(p["supabase_url"], p["chave_service_role"], site=p.get("site", ""))
        self.privada = cripto.carregar_privada(cfg["chaves"]["privada"])
        self.nome = p["nome_robo"] or socket.gethostname()
        self.executor = Executor(cfg, p["segundos_assistido"])
        destino_drive = entrega_drive.destino_configurado()
        so_aqui = cfg["pastas"].get("so_neste_computador", False)
        if so_aqui and destino_drive:
            sys.exit("Este robô tem uma pasta do Google Drive configurada. Tire 'pastas.so_neste_computador' do config.json.")
        # sem destino, os pedidos esperam a configuração: só o robô que declara guardar tudo no próprio computador conclui sem entregar
        self.entrega_drive = None if so_aqui else entrega_drive.EntregaDrive(cfg["pastas"]["destino"], destino_drive)
        self.executor.confirmar_entrega_drive = self.entrega_drive is not None
        self._avisar_parada_em, self._erros_do_aviso = 0.0, []  # próxima chamada do e-mail de entrega parada
        self._tentar_atendidos: dict[str, str] = {}  # tentativa -> hora do último "tentar agora" já atendido
        self.executor.ao_progresso = self._andamento
        self.executor.ao_mei = self._mei
        self.em_curso: dict[int, tuple[dict, dict]] = {}  # trabalho -> (tarefa reservada, detalhes por serviço)
        self.tarefas_atuais: list[dict] = []
        self.aguardando: dict[int, dict] = {}  # trabalho -> tarefa à espera da última leitura das mensagens
        self.ultimo_sinal = 0.0
        self.partida = agora()
        self.ultimo_saldo = 0.0
        self.chrome_ok = True
        self.parar = False
        # filas de API (NFS-e e Monitor Fiscal): várias empresas ao mesmo tempo, em paralelo com o ATF
        self._trava = threading.Lock()
        self.em_paralelo: dict[tuple[str, str | None], dict] = {}  # (id, tentativa) -> NFS-e em andamento
        self.monitores_em_curso: dict[tuple[str, str | None], dict] = {}
        self.nfce_em_curso: dict[tuple[str, str | None], dict] = {}
        self.emitidas_em_curso: dict[tuple[str, str | None], dict] = {}
        self._travas_empresa: dict[tuple, threading.Lock] = {}

    def enviar_historico_mei(self):
        """Manda ao painel o faturamento MEI que já está salvo neste PC (meses consultados antes do painel)."""
        for h in mei.historicos_portal(self.cfg["pastas"]["destino"]):
            try:
                n = self.portal.registrar_mei_contexto(h["org_id"], h["ie"], h["meses"], h["inicio_atividade"])
                log.info("MEI: %d mês(es) atualizado(s) no escritório %s, IE %s.", n, h["org_id"], h["ie"])
            except ContratoPortalIndisponivel:
                raise
            except Exception as erro:
                log.warning("MEI não reenviado para escritório %s, IE %s: %s", h["org_id"], h["ie"], erro)

    def rodar(self):
        log.info("Robô '%s' conectado a %s. XML em: %s", self.nome, self.portal.url, self.cfg["pastas"]["destino"])
        filas = self.cfg["portal"]["filas"]
        log.info("Filas deste robô: %s", ", ".join({"sefaz": "SEFAZ (ATF)", "nfse": "NFS-e (Portal Nacional)"}[f] for f in filas))
        self._gravar_suspensos()  # antes de tudo: a cópia periódica já parte da lista do banco (27-3)
        # também antes do histórico MEI, que pode demorar mais do que a lista vale
        threading.Thread(target=self._vigiar_suspensos, name="escritorios-suspensos", daemon=True).start()
        if "sefaz" in filas:
            self.enviar_historico_mei()
        threading.Thread(target=self._batimento, name="sinal-de-vida", daemon=True).start()
        if self.entrega_drive is not None:
            threading.Thread(target=self._enviar_drive, name="entrega-drive", daemon=True).start()
        # NFS-e e Monitor Fiscal não usam o Chrome: cada fila tem a sua linha de trabalho, com várias empresas ao
        # mesmo tempo, enquanto o ATF segue aqui (um login por vez, no Chrome)
        p = self.cfg["portal"]
        if "nfse" in filas:
            threading.Thread(target=self._fila_paralela, name="fila-nfse", daemon=True,
                             args=("NFS-e", self.portal.pegar_lote_nfse, self._uma_nfse, self.em_paralelo,
                                   int(p.get("paralelo_nfse", 4)))).start()
        if p.get("monitor_nfe", True):
            threading.Thread(target=self._fila_paralela, name="fila-monitor", daemon=True,
                             args=("Monitor Fiscal", self.portal.pegar_monitor, self._um_monitor, self.monitores_em_curso,
                                   int(p.get("paralelo_monitor", 4)))).start()
        if p.get("monitor_nfce", True):
            threading.Thread(target=self._fila_paralela, name="fila-nfce", daemon=True,
                             args=("Monitor NFC-e", self.portal.pegar_nfce, self._um_nfce, self.nfce_em_curso,
                                   int(p.get("paralelo_nfce", 2)))).start()
        if p.get("monitor_nfe_emitidas", False):
            threading.Thread(target=self._fila_paralela, name="fila-nfe-emitidas", daemon=True,
                             args=("Monitor NF-e emitidas", self.portal.pegar_nfe_emitidas, self._um_emitidas,
                                   self.emitidas_em_curso, int(p.get("paralelo_nfe_emitidas", 2)))).start()
        while not self.parar:
            if "sefaz" not in filas:
                time.sleep(p["intervalo_segundos"])
                continue
            try:
                self._sinal()
                lote = self.portal.pegar_lote(self.nome, self.executor.login_aberto, self.cfg["atf"]["empresas_por_rodada"])
            except ContratoPortalIndisponivel:
                raise
            except Exception as e:
                log.warning("Sem contato com o portal: %s", e)
                time.sleep(30)
                continue
            if not lote and self.executor.pendencias:
                self._repescar()  # acabou a fila: última leitura das mensagens que faltaram
                continue
            if not lote:
                self.executor.encerrar_sessao_ociosa()
                time.sleep(self.cfg["portal"]["intervalo_segundos"])
                continue
            self.tarefas_atuais = lote
            try:
                self.processar(lote)
            except MensagensIndisponiveis as e:
                log.error("ERRO: %s Confira as tarefas e reservas antes de retomar.", e)
                self._repescar(ler=False)
                self.executor.fechar()
                sys.exit(f"ERRO: {e} Confira o ATF no Chrome e ligue o robô de novo.")
            except ContratoPortalIndisponivel:
                raise
            except ChromeIndisponivel as e:
                self.chrome_ok = False
                self.executor.fechar()
                sys.exit(str(e))
            except Exception:
                log.exception("Erro inesperado no lote de %s", lote[0].get("login_atf"))
                for t in self._lote_interrompido():
                    self._finalizar(t, Resultado("erro", FALHA_NO_RETORNO))
            self.tarefas_atuais = []

    def _gravar_suspensos(self):
        """PO-78-27: lista de escritórios suspensos para a cópia periódica. Se o banco não responder, a lista anterior
        continua valendo (nunca é trocada por uma vazia)."""
        import suspensos
        try:  # tudo aqui dentro: uma exceção que escape derruba a thread do sinal de vida (C12-P2-02)
            raiz = self.cfg["pastas"]["destino"]
            inicio = datetime.now(timezone.utc)  # antes de consultar: a rotina de envio grava a mesma lista
            fora, ativos = self.portal.situacao_escritorios()
            suspensos.gravar(raiz, fora, agora=inicio, ativos=ativos)
        except Exception as e:
            log.warning("Lista de escritórios suspensos não atualizada (vale a anterior): %s", e)
            return
        # PO-78-28: "Suspensão em processamento" passa a "Suspenso" quando a suspensão já vale para tudo
        try:
            pendentes = self.portal.suspensoes_em_processamento()
            efetivas = suspensos.confirmar_efetivas(raiz, list(pendentes)) if pendentes else []
            if efetivas:
                n = self.portal.confirmar_suspensoes({org: pendentes[org] for org in efetivas})
                log.info("Suspensão completa de %s escritório(s): nada novo vai ao Drive deles.", n)
        except Exception as e:
            log.warning("Suspensão em processamento ainda não confirmada no portal (tenta de novo): %s", e)

    def _vigiar_suspensos(self):
        """Refaz a lista a cada 30 s. Fica fora do sinal de vida: com o banco lento, as consultas e a espera da trava
        atrasariam o sinal e o portal mostraria o robô como desligado."""
        while not self.parar:
            for _ in range(30):
                if self.parar:
                    return
                time.sleep(1)
            self._gravar_suspensos()

    def _batimento(self):
        """Sinal de vida ao portal a cada 30 s, também no meio de uma rodada: esperando o ATF entregar os XML em
        Minhas Mensagens, a rodada leva muitos minutos e o portal mostraria o robô como desligado."""
        falhou = False
        while not self.parar:
            try:
                self._sinal(forcar=True)
                self._renovar_atf()
                if falhou:
                    log.info("Sinal de vida ao portal voltou.")
                falhou = False
            except Exception as e:
                if not falhou:
                    log.warning("Sinal de vida ao portal falhou (o robô continua trabalhando): %s", e)
                falhou = True
            if time.time() - getattr(self, "ultimo_saldo", 0.0) > SALDOS_SEGUNDOS:
                self.ultimo_saldo = time.time()
                try:
                    registrar_saldos(self.portal, self.cfg)
                except Exception as e:  # o painel de saldos não pode parar o sinal de vida
                    log.warning("Saldo das APIs pagas não gravado no portal: %s", e)
            for _ in range(30):
                if self.parar:
                    return
                time.sleep(1)

    def _enviar_drive(self):
        while not self.parar:
            self._atender_tentar_agora()
            try:
                self.entrega_drive.processar(self.portal.atualizar_tarefa_reservada, motivo=self.portal.motivo_recusa,
                                             banco=self.portal)
            except Exception:  # sem isto a rotina morre calada, com o robô ainda aparecendo ligado
                log.exception("Falha na passada de entrega ao Drive. O robô tenta de novo em seguida.")
            if time.monotonic() >= self._avisar_parada_em:
                self._avisar_parada_em = time.monotonic() + AVISO_PARADA_SEGUNDOS
                self._avisar_entrega_parada()
            time.sleep(15)

    def _avisar_entrega_parada(self):
        try:
            erros = self.portal.avisar_entrega_parada().get("erros") or []
        except Exception as erro:
            erros = [str(erro)]
        if erros != self._erros_do_aviso and erros:  # o mesmo erro não enche o registro a cada 10 minutos
            log.warning("E-mail de entrega parada não enviado: %s", "; ".join(erros)[:300])
        self._erros_do_aviso = erros

    def _atender_tentar_agora(self):
        """O botão do portal só encurta a espera: sem esta leitura, a nova tentativa vem na hora de sempre."""
        try:
            pedidos = {p["tentativa_id"]: p["entrega_tentar_em"] for p in self.portal.entregas_a_tentar()}
        except Exception as erro:
            log.debug("Pedidos de nova tentativa de entrega não lidos: %s", erro)
            return
        for tentativa, hora in pedidos.items():
            if self._tentar_atendidos.get(tentativa) != hora:
                self.entrega_drive.sem_espera(tentativa)
        self._tentar_atendidos = pedidos

    def _renovar_atf(self):
        tarefas = list(self.tarefas_atuais) + list(getattr(self, "aguardando", {}).values())
        tentativas = list(dict.fromkeys(t["tentativa_id"] for t in tarefas if t.get("tentativa_id")))
        if tentativas:
            self.portal.renovar_reservas_atf(tentativas)

    def _sinal(self, forcar=False):
        if forcar or time.time() - self.ultimo_sinal > 30:
            retiradas = list(getattr(self, "em_paralelo", {}))  # cópia de uma vez (sob o GIL)
            paralelas = list(dict.fromkeys(tid for tid, _ in retiradas))
            self.portal.sinal(self.nome, {"chrome": self.chrome_ok,
                                          "tarefas": [t["id"] for t in list(self.tarefas_atuais)] + paralelas,
                                          **self._situacao_do_envio()})
            self.ultimo_sinal = time.time()

    def _situacao_do_envio(self) -> dict:
        """Só com o Drive instalado: hora da última lista de suspensos (sem uma recente, nada vai ao Drive) e desde
        quando a rotina de envio não consulta o banco (sem isso, o envio para se o robô desligar, PO-78-30)."""
        if getattr(self, "entrega_drive", None) is None or getattr(self.entrega_drive, "destino", None) == "":
            return {}
        import suspensos
        try:
            lista, consultou, falhando = suspensos.situacao_do_envio(self.cfg["pastas"]["destino"])
        except Exception as e:  # informativo: não pode derrubar o sinal de vida
            log.warning("Situação do envio ao Drive não lida: %s", e)
            lista, consultou, falhando = None, True, None
        import drive_regravados
        try:
            recusados = drive_regravados.recusados_no_drive(self.cfg["pastas"]["destino"])
        except Exception as e:
            log.warning("Arquivos não atualizados no Drive não lidos: %s", e)
            recusados = None
        import copia_drive
        try:
            copia = copia_drive.situacao(self.cfg["pastas"]["destino"])
        except Exception as e:
            log.warning("Resultado da cópia ao Drive não lido: %s", e)
            copia = None
        # sem lista ou sem nenhuma consulta (drive.sh não reaplicado), conta da partida do robô
        return {"lista_drive_em": lista or self.partida, "consulta_drive_falha_desde": falhando if consultou else self.partida,
                **({"drive_recusados": recusados} if recusados else {}), **({"copia_drive": copia} if copia else {})}

    def processar(self, lote: list[dict]):
        self.em_curso = {}
        grupos = {}
        for tarefa in lote:
            if not tarefa.get("tentativa_id"):
                log.warning("Tarefa ATF %s recebida sem identificador de reserva.", tarefa.get("id"))
                continue
            try:
                contexto = contexto_portal(tarefa, "sefaz_pb", "ie")
                tipos = tarefa.get("tipos") or []
                inicio = date.fromisoformat(tarefa["data_inicio"])
                fim = date.fromisoformat(tarefa["data_fim"])
                if inicio > fim:
                    raise ValueError("Competência inválida.")
                login, cifra = tarefa["login_atf"], tarefa["senha_cifrada"]
            except (KeyError, ValueError, TypeError) as erro:
                self._finalizar(tarefa, Resultado("erro", f"Tarefa sem contexto válido: {erro}"))
                continue
            if not self.portal.atualizar_tarefa_reservada(tarefa, {}):
                self.portal.confirmar_parada(tarefa)
                continue
            publicador = getattr(self, "entrega_drive", None)
            if publicador:
                try:
                    retomada = publicador.retomar(tarefa, contexto)
                except ArmazenamentoOcupado:
                    self.portal.devolver_tarefa_reservada(tarefa)
                    self.tarefas_atuais = [t for t in self.tarefas_atuais if t["id"] != tarefa["id"]]
                    continue
                except (OSError, ValueError) as erro:
                    log.warning("Não foi possível verificar a entrega anterior de %s: %s", tarefa["id"], erro)
                    mensagem = "A entrega anterior precisa de conferência antes de ser retomada."
                    detalhes = {tipo: {"situacao": "erro", "mensagem": mensagem} for tipo in arquivos.expandir_tipos(tipos)}
                    self._finalizar(tarefa, Resultado("erro", mensagem, detalhes=detalhes))
                    continue
                if retomada:
                    self.tarefas_atuais = [t for t in self.tarefas_atuais if t["id"] != tarefa["id"]]
                    continue
            grupos.setdefault((contexto.contexto_id, login, cifra, inicio, fim), []).append((tarefa, contexto, tipos))

        for (_, login, cifra, inicio, fim), grupo in grupos.items():
            try:
                senha = cripto.decifrar(cifra, self.privada)
            except cripto.SenhaIlegivel as erro:
                for tarefa, _, _ in grupo:
                    self._finalizar(tarefa, Resultado("senha_invalida", f"Senha não pôde ser lida: {erro}"))
                continue
            trabalhos = []
            ies = set()
            for tarefa, contexto, tipos in grupo:
                # Uma IE repetida pode ser outra tarefa da mesma empresa e precisa de resultado próprio.
                if contexto.documento in ies:
                    self._executar_grupo_portal(trabalhos)
                    trabalhos, ies = [], set()
                ies.add(contexto.documento)
                trabalho = Trabalho(
                    contexto.documento, contexto.nome, login, senha, tipos, inicio, fim,
                    tarefa.get("cnpj") or "", contexto.codigo, contexto=contexto,
                    renovar_reserva=lambda tarefa=tarefa: self._renovar_reserva(tarefa),
                    motivo_da_perda=lambda tarefa=tarefa: self.portal.motivo_recusa(tarefa),
                    conferencias_decididas=lambda tarefa=tarefa, mes=f"{inicio:%Y-%m}-01": self.portal.rpc(
                        "xml_conferencias_decididas", p_org=tarefa["org_id"], p_ie=tarefa["ie"], p_competencia=mes),
                )
                trabalhos.append((tarefa, trabalho))
            self._executar_grupo_portal(trabalhos)
        self.chrome_ok = True

    def _renovar_reserva(self, tarefa: dict) -> bool:
        """Antes de cada consulta ao ATF. O andamento vai junto, porque a rede pode ter falhado ao gravá-lo: sem ele, a
        pausa acharia que a empresa não começou, e a consulta enviada ficaria sem dono na caixa do login."""
        andamento = next((d for t, d in list(self.em_curso.values()) if t["tentativa_id"] == tarefa["tentativa_id"]), None)
        return self.portal.atualizar_tarefa_reservada(tarefa, {"detalhes": andamento} if andamento else {})

    def _trava_da_empresa(self, chave: tuple) -> threading.Lock:
        """Serializa o cache da mesma identidade sem bloquear outro escritório."""
        with self._trava:
            return self._travas_empresa.setdefault(chave, threading.Lock())

    def _fila_paralela(self, nome: str, pegar, processar, em_curso: dict, paralelo: int):
        """Linha de trabalho de uma fila de API: mantém até `paralelo` empresas em andamento ao mesmo tempo e pega
        mais no portal assim que uma termina (de qualquer agendamento)."""
        from concurrent.futures import ThreadPoolExecutor
        paralelo = max(1, min(paralelo, 10))
        log.info("Fila %s: até %d empresa(s) ao mesmo tempo.", nome, paralelo)
        avisou = False
        vaga = threading.Event()  # avisa a linha quando uma empresa termina (pega a próxima na hora)
        with ThreadPoolExecutor(max_workers=paralelo, thread_name_prefix=f"fila-{nome}") as pool:
            while not self.parar:
                with self._trava:
                    livres = paralelo - len(em_curso)
                lote = []
                if livres > 0:
                    try:
                        lote = pegar(self.nome, livres) or []
                        avisou = False
                    except ContratoPortalIndisponivel as erro:
                        log.error("%s", erro)
                        self.parar = True
                        return
                    except Exception as e:  # sem contato, ou tabela ainda não criada (schema.sql antigo)
                        if not avisou:
                            log.warning("Fila %s indisponível no portal: %s", nome, e)
                            avisou = True
                        time.sleep(30)
                        continue
                for t in lote:
                    with self._trava:
                        em_curso[(t["id"], t.get("tentativa_id"))] = t
                    pool.submit(self._rodar_um, processar, t, em_curso, vaga, nome)
                if not lote:
                    vaga.wait(self.cfg["portal"]["intervalo_segundos"] if livres > 0 else 30)
                    vaga.clear()

    def _rodar_um(self, processar, t: dict, em_curso: dict, vaga, origem: str):
        try:
            chave = (origem, t.get("org_id"), t.get("cnpj") or t["id"])
            with self._trava_da_empresa(chave):
                if not self.parar:
                    processar(t)
        except Exception:
            log.exception("Erro inesperado em %s", t.get("nome"))
        finally:
            with self._trava:
                em_curso.pop((t["id"], t.get("tentativa_id")), None)
            if vaga is not None:
                vaga.set()

    def _uma_nfse(self, t: dict):
        ultima_confirmacao = time.monotonic()

        def confirmar_reserva(*, forcar=False):
            nonlocal ultima_confirmacao
            agora_monotonico = time.monotonic()
            if forcar or agora_monotonico - ultima_confirmacao >= 30:
                if not self.portal.atualizar_tarefa_reservada(t, {}):
                    raise ReservaTarefaPerdida
                ultima_confirmacao = agora_monotonico

        try:
            detalhes = {tipo: {"situacao": "andamento", "mensagem": ""} for tipo in t.get("tipos") or []}
            if not self.portal.atualizar_tarefa_reservada(t, {"detalhes": detalhes}):
                raise ReservaTarefaPerdida
            contexto = contexto_nfse(t)
            t = {**t, "meses_consultados": self.portal.meses_nfse_consultados(
                t["id"], contexto.documento, str(t["data_inicio"]), org_id=contexto.contexto_id),
                "historico": self.portal.historico_nfse(contexto.documento, org_id=contexto.contexto_id),
                # sem Drive neste robô, ninguém levaria o mês à pasta
                "rota": self.portal.entrega_rota(t) if getattr(self, "entrega_drive", None) else None}
            t["pela_pasta"] = bool(t["rota"])
            r = executar_nfse(self.cfg, t, self.privada, confirmar_reserva=confirmar_reserva)
        except ArmazenamentoOcupado:
            if self.portal.devolver_tarefa_reservada(t):
                log.info("   NFS-e %s: pasta em uso; tarefa devolvida à fila.", t.get("nome"))
            return
        except ReservaTarefaPerdida:
            log.warning("   NFS-e %s: tentativa encerrada após perder a reserva.", t.get("nome"))
            if t.get("pela_pasta"):
                self._guardar_meses_prontos(t)
            self.portal.confirmar_parada(t)
            return
        except ContratoPortalIndisponivel as erro:
            log.error("%s", erro)
            self.parar = True
            return
        except Exception:
            log.exception("Erro inesperado na NFS-e de %s", t["nome"])
            r = Resultado("erro", "Falha inesperada ao buscar as NFS-e. Agende de novo; se repetir, fale com a LotiVisse.")
        if not self._finalizar(t, r):
            log.warning("   NFS-e %s: resultado descartado após perder a reserva.", t.get("nome"))
            self.portal.confirmar_parada(t)
            return
        log.info("   NFS-e %s -> %s: %s", t["nome"], r.status, r.mensagem)
        if not t.get("pela_pasta"):  # com a pasta nova, o aviso só está dado quando o mês chega a ela
            confirmar_nfse(self.cfg, t, r)

        if r.detalhes.get("mei_nfse"):
            try:
                self.portal.avisar_mei(t["cnpj"], org_id=t["org_id"])
            except Exception as e:
                log.warning("   alerta MEI/NFS-e não pedido ao portal: %s", e)

    def _guardar_meses_prontos(self, t: dict) -> None:
        """PO-78-38: suspenso no meio da coleta, o que já estava pronto para a pasta nova é entregue na liberação."""
        import nfse
        try:
            if self.portal.motivo_recusa(t) not in ("suspensa", "escritorio_inativo"):
                return
            entregas, refeitos = nfse.meses_prontos(self.cfg["pastas"]["destino"], contexto_nfse(t), str(t["data_inicio"])[:7], t.get("historico"))
            if entregas:
                detalhes = {tipo: {"situacao": "cancelado", "mensagem": ""} for tipo in t.get("tipos") or []}
                if refeitos:
                    detalhes["nfse_refeitos"] = {"meses": _meses_refeitos(refeitos), "aviso": nfse.AVISO_NA_PASTA_NOVA}
                self._finalizar(t, Resultado("cancelado", "", detalhes=detalhes, nfse_entregas=entregas))
        except Exception as erro:  # nada se perde: o próximo pedido da empresa leva os mesmos meses
            log.warning("   NFS-e %s: meses prontos não guardados para a liberação: %s", t.get("nome"), erro)

    def _esperar_trava_cnpj(self, trava: threading.Lock, m: dict, confirmar_reserva) -> str:
        """Espera a consulta do mesmo CNPJ (outro escritório) terminar, confirmando a reserva a cada
        nfe.CONFIRMAR_A_CADA_SEGUNDOS. Devolve 'obtida' (trava tomada), 'perdida' (a reserva deixou de ser desta
        tentativa: nada a devolver) ou 'esgotada' (limite de espera ou robô parando: devolver à fila)."""
        import nfe

        log.info("   Monitor Fiscal de %s: CNPJ em consulta noutro escritório; aguardando a vez.", m["nome"])
        inicio = ultima = time.monotonic()
        while not self.parar:
            if trava.acquire(timeout=1):
                return "obtida"
            agora = time.monotonic()
            if agora - inicio >= ESPERA_CNPJ_RECEBIDAS_SEGUNDOS:
                return "esgotada"
            if agora - ultima >= nfe.CONFIRMAR_A_CADA_SEGUNDOS:
                ultima = agora
                try:
                    vigente = confirmar_reserva()
                except ContratoPortalIndisponivel as erro:
                    log.error("%s", erro)
                    self.parar = True
                    return "perdida"
                except Exception as erro:
                    log.warning("   Monitor Fiscal de %s: portal não confirmou a reserva na espera (%s).",
                                m["nome"], erro)
                    return "esgotada"
                if not vigente:
                    log.info("   Monitor Fiscal de %s perdeu a reserva enquanto aguardava o CNPJ.", m["nome"])
                    return "perdida"
        return "esgotada"

    def _um_monitor(self, m: dict):
        import nfe

        if not m.get("tentativa_id") or not m.get("org_id"):
            # sem identidade não há pasta por escritório (R26): nada de voltar à árvore antiga por nome
            log.warning("Monitor Fiscal sem identidade de escritório ou de tentativa. Confira a migração da fila.")
            return
        def confirmar_reserva():
            return not self.parar and self.portal.confirmar_monitor(m)

        trava = _trava_cnpj_recebidas(m["cnpj"])
        if not trava.acquire(blocking=False):
            # o mesmo CNPJ já está sendo consultado (outro escritório): duas consultas juntas arriscam o 656.
            # C10-P2-01: devolver na hora fazia a fila reservar de novo o mesmo monitor sem parar. A linha espera a
            # vez com a reserva confirmada; só devolve se a espera passar do limite ou o robô for parar.
            situacao = self._esperar_trava_cnpj(trava, m, confirmar_reserva)
            if situacao == "perdida":
                return
            if situacao != "obtida":
                try:
                    self.portal.devolver_monitor(m)
                except Exception as e:
                    log.warning("   Monitor Fiscal de %s não devolvido: %s", m["nome"], e)
                log.info("   Monitor Fiscal de %s: CNPJ ainda em consulta; volta à fila.", m["nome"])
                return

        try:
            try:
                if not confirmar_reserva():
                    raise nfe.ReservaMonitorPerdida
                try:
                    m["lacunas"] = self.portal.lacunas_monitor(m)
                except Exception as e:  # banco sem o registro: o documento que não abre segura o cursor, como antes
                    log.warning("   Monitor Fiscal de %s: documentos sem leitura não consultados no portal: %s", m["nome"], e)
                self._ler_buscas("nfe_recebidas", m)
                r = executar_monitor(self.cfg, m, self.privada, confirmar_reserva=confirmar_reserva)
            finally:
                trava.release()
        except nfe.ReservaMonitorPerdida as erro:
            if isinstance(erro.__cause__, ContratoPortalIndisponivel):
                log.error("%s", erro.__cause__)
                self.parar = True
            elif isinstance(erro, nfe.ConfirmacaoIndisponivel):
                log.warning("   Monitor Fiscal de %s: portal não confirmou a reserva (%s); nada mais é gravado e o NSU "
                            "não avança nesta execução.", m["nome"], erro)
            else:
                log.info("   Monitor Fiscal de %s perdeu a reserva; nada mais é gravado nesta execução.", m["nome"])
            return
        except ContratoPortalIndisponivel as erro:
            log.error("%s", erro)
            self.parar = True
            return
        except Exception:
            log.exception("Erro inesperado no Monitor Fiscal de %s", m["nome"])
            r = {"status": "erro", "mensagem": "Falha inesperada na consulta; o robô tenta de novo em 1 hora.",
                 "ultimo_nsu": m.get("ultimo_nsu") or 0, "notas": [], "espera_minutos": 61}
        try:
            self._responder_buscas("nfe_recebidas", m, r)
            novas = self.portal.concluir_monitor(m["id"], r, m.get("tentativa_id"))
        except Exception as e:  # os arquivos já estão salvos; a próxima consulta continua do NSU antigo
            log.warning("   Monitor Fiscal de %s não gravado no portal: %s", m["nome"], e)
            novas = 0
        log.info("   Monitor Fiscal %s -> %s: %s%s", m["nome"], r["status"], r.get("mensagem", ""),
                 f" ({novas} nova(s))" if novas else "")

    def _ler_buscas(self, origem: str, m: dict) -> None:
        try:
            m["buscas"] = self.portal.buscas_monitor(origem, m)
        except Exception as e:  # banco sem a busca, ou falha: a consulta de sempre continua, e a busca fica para a próxima
            log.warning("   Monitor de %s: notas a procurar não lidas no portal: %s", m["nome"], e)
            m["buscas"] = []

    def _responder_buscas(self, origem: str, m: dict, r: dict) -> None:
        """Antes de concluir, que encerra a tentativa. O que não for gravado é procurado de novo na próxima consulta."""
        if not r.get("buscas"):
            return
        try:
            self.portal.responder_buscas(origem, m, r["buscas"])
        except Exception as e:
            log.warning("   Monitor de %s: resposta das notas procuradas não gravada no portal: %s", m["nome"], e)

    def _um_nfce(self, m: dict):
        from nfce import ReservaNfcePerdida

        if not m.get("tentativa_id") or not m.get("org_id"):
            log.warning("Monitor NFC-e sem identidade de escritório ou de tentativa. Confira a migração da fila.")
            return

        def confirmar_reserva():
            if self.parar or not self.portal.confirmar_nfce(m):
                raise ReservaNfcePerdida

        try:
            confirmar_reserva()
            self._ler_buscas("nfce_monitor", m)
            r = executar_nfce(self.cfg, m, self.privada, confirmar_reserva=confirmar_reserva)
        except ReservaNfcePerdida:
            log.info("   Monitor NFC-e de %s perdeu a reserva.", m["nome"])
            return
        except Exception:
            log.exception("Erro inesperado no Monitor NFC-e de %s", m["nome"])
            r = {"status": "erro", "mensagem": "Falha inesperada na consulta; o robô tenta de novo em 1 hora.",
                 "series": [], "notas": [], "espera_minutos": 61}
        try:
            self._responder_buscas("nfce_monitor", m, r)
            novas = self.portal.concluir_nfce(m, r)
        except Exception as e:
            log.warning("   Monitor NFC-e de %s não gravado no portal: %s", m["nome"], e)
            return
        if novas is None:
            log.info("   Monitor NFC-e de %s perdeu a reserva antes de concluir.", m["nome"])
            return
        log.info("   Monitor NFC-e %s -> %s: %s%s", m["nome"], r["status"], r.get("mensagem", ""),
                 f" ({novas} gravada(s) agora)" if novas else "")

    def _um_emitidas(self, m: dict):
        from nfce import ReservaNfcePerdida

        if not m.get("tentativa_id") or not m.get("org_id"):
            log.warning("Monitor NF-e emitidas sem identidade de escritório ou de tentativa. Confira a migração da fila.")
            return

        def confirmar_reserva():
            if self.parar or not self.portal.confirmar_nfe_emitidas(m):
                raise ReservaNfcePerdida

        import meudanfe
        uso = meudanfe.Uso()
        try:
            confirmar_reserva()
            self._ler_buscas("nfe_emitidas", m)
            r = executar_nfe_emitidas(self.cfg, m, self.privada, confirmar_reserva=confirmar_reserva, uso_meudanfe=uso)
        except ReservaNfcePerdida:
            log.info("   Monitor NF-e emitidas de %s perdeu a reserva.", m["nome"])
            return
        except Exception:
            log.exception("Erro inesperado no Monitor NF-e emitidas de %s", m["nome"])
            r = {"status": "erro", "mensagem": "Falha inesperada na consulta; o robô tenta de novo em 1 hora.",
                 "series": [], "notas": [], "espera_minutos": 61}
        try:
            registrar_uso_meudanfe(self.portal, uso)
        except Exception as e:  # o painel de saldos não pode impedir a gravação das notas
            log.warning("   Uso do Meu Danfe não gravado no portal: %s", e)
        try:
            self._responder_buscas("nfe_emitidas", m, r)
            novas = self.portal.concluir_nfe_emitidas(m, r)
        except Exception as e:
            log.warning("   Monitor NF-e emitidas de %s não gravado no portal: %s", m["nome"], e)
            return
        if novas is None:
            log.info("   Monitor NF-e emitidas de %s perdeu a reserva antes de concluir.", m["nome"])
            return
        log.info("   Monitor NF-e emitidas %s -> %s: %s%s", m["nome"], r["status"], r.get("mensagem", ""),
                 f" ({novas} gravada(s) agora)" if novas else "")

    def _repescar(self, ler: bool = True):
        """Fila vazia: lê Minhas Mensagens mais uma vez para as tarefas que esperavam XML. Se ainda faltar,
        finaliza com o que chegou e o robô para de vez."""
        repescados, tudo = self.executor.repescar(ler=ler)
        for trabalhos, rs in repescados:
            for trabalho, r in zip(trabalhos, rs):
                t = self.aguardando.pop(id(trabalho), None)
                if t is not None and self._finalizar(t, r, trabalho):
                    log.info("   %s -> %s: %s", t["nome"], r.status, r.mensagem)
                if t is not None and trabalho.parada_decidida:
                    self.portal.confirmar_parada(t)
        if ler and not tudo:
            log.error("ERRO: o ATF não entregou todos os XML em Minhas Mensagens, nem na última leitura. "
                      "O robô parou de vez; o que funcionou foi salvo.")
            self.executor.fechar()
            sys.exit("ERRO: o ATF não entregou todos os XML. Confira o ATF e ligue o robô de novo.")

    def _andamento(self, trabalho, tipo: str, situacao: str, mensagem: str):
        """Cada serviço de cada empresa aparece no portal assim que muda (na fila, fazendo, concluído...)."""
        em_curso = self.em_curso.get(id(trabalho))
        if em_curso is None or trabalho.reserva_perdida:
            return
        tarefa, detalhes = em_curso
        if getattr(self, "entrega_drive", None) and tipo in TIPO_TELA and situacao == "concluido":
            situacao, mensagem = "aguardando_drive", entrega_drive.AGUARDANDO
        detalhes[tipo] = {"situacao": situacao, "mensagem": mensagem[:200]}
        if not self.portal.atualizar_tarefa_reservada(tarefa, {"detalhes": detalhes}):
            trabalho.perder_reserva()

    def _mei(self, trabalho, resumo: dict):
        em_curso = self.em_curso.get(id(trabalho))
        if em_curso is not None and not trabalho.reserva_perdida:
            registrados = self.portal.registrar_mei_tarefa(
                em_curso[0], trabalho.contexto, resumo.get("historico") or {}, resumo.get("inicio_atividade"))
            if registrados is None:
                trabalho.perder_reserva()
                return
            try:  # alerta de limite na hora (se falhar, sai no agendamento diário do portal)
                r = self.portal.avisar_mei(trabalho.ie, org_id=trabalho.contexto.contexto_id)
                if r.get("enviados"):
                    log.info("   alerta MEI enviado à equipe (%d e-mail(s))", r["enviados"])
                for erro in r.get("erros") or []:
                    log.warning("   alerta MEI: %s", erro)
            except Exception as e:
                log.warning("   alerta MEI não pedido ao portal: %s", e)

    def _dizer_o_que_nao_se_confirma(self, t: dict, detalhes: dict, prontos: dict) -> None:
        """Na entrega antiga, a NFS-e e os documentos vão ao Drive pela cópia automática: só "Concluído" pareceria entregue."""
        servicos = [d for tipo, d in detalhes.items() if d.get("situacao") == "concluido" and tipo not in prontos]
        try:
            if servicos and self.portal.entrega_rota(t) == "":
                for d in servicos:
                    d["mensagem"] = ". ".join(filter(None, (str(d.get("mensagem") or "").rstrip("."), SEM_CONFIRMACAO)))
        except Exception as erro:  # informativo: o pedido termina igual
            log.warning("Rota da entrega da tarefa %s não confirmada: %s", t["id"], erro)

    def _tem_rota(self, t: dict) -> bool:
        try:
            return bool(self.portal.entrega_rota(t))
        except Exception as erro:  # o pedido fica guardado no disco, e a rota é perguntada de novo ao registrar no portal
            log.warning("Rota da entrega da tarefa %s não confirmada: %s", t["id"], erro)
            return True

    def _finalizar(self, t, r: Resultado, trabalho: Trabalho | None = None) -> bool:
        tentativa = t["tentativa_id"]
        andamento = next((d for tarefa, d in list(self.em_curso.values()) if tarefa["tentativa_id"] == tentativa), {})
        if trabalho is not None and trabalho.reserva_perdida and not trabalho.parada_decidida:
            trabalho.saber_motivo()  # a pergunta pode ter falhado na hora
        if trabalho is not None and trabalho.suspenso:
            # o resultado parcial vale mais que o andamento, que ainda diz "aguardando" para o serviço que já chegou
            r = so_o_que_terminou(arquivos.expandir_tipos(t.get("tipos") or []), replace(r, gravados=trabalho.gravados),
                                  {**andamento, **trabalho.parcial})
        detalhes = detalhes_finais(arquivos.expandir_tipos(t.get("tipos") or []), r, andamento)
        campos = {
            "status": r.status, "mensagem": r.mensagem[:500], "qtd_xml": r.qtd_xml,
            "detalhes": detalhes, "pasta": r.pasta,
        }
        publicador = getattr(self, "entrega_drive", None)
        gravados = {servico: a for servico, a in r.gravados.items() if a}
        prontos, da_nfse = r.entrega, None
        if publicador and r.nfse_entregas:
            da_nfse = contexto_nfse(t)
            prontos = {publicador_nfse.SERVICO: publicador_nfse.arquivos_do_pedido(publicador.raiz, r.nfse_entregas)}
        if publicador:
            self._dizer_o_que_nao_se_confirma(t, detalhes, prontos)
        # sem serviço concluído, só a entrega pela pasta tem o que levar: documentos e o que veio antes de um erro
        if publicador and (prontos or gravados and self._tem_rota(t)):
            try:
                publicador.registrar(t, campos, prontos, gravados, da_nfse)
            except (OSError, ValueError) as erro:
                log.warning("Não foi possível registrar a entrega da tarefa %s: %s", t["id"], erro)
                campos.update(status="erro", mensagem="Os arquivos foram coletados, mas a entrega não pôde ser registrada.")
                for tipo in (t.get("tipos") or []) if da_nfse else r.entrega or gravados:
                    detalhes[tipo].update(situacao="erro", mensagem=campos["mensagem"])
                aceito = self.portal.atualizar_tarefa_reservada(t, campos)
            else:
                aceito = True
                try:  # já libera a próxima competência, mesmo com o envio de outro pedido em andamento
                    publicador.levar_ao_banco(f"{tentativa}.json", self.portal)
                except Exception as erro:
                    log.warning("Entrega da tarefa %s ainda não registrada no portal (tenta de novo): %s", t["id"], erro)
        else:  # cancelada pela suspensão e sem nada a entregar: o banco já tem o resultado
            aceito = r.status != "cancelado" and self.portal.atualizar_tarefa_reservada(t, campos)
        # Uma falha posterior não deve repetir o retorno de uma tentativa encerrada.
        self.tarefas_atuais = [pendente for pendente in getattr(self, "tarefas_atuais", [])
                              if pendente.get("tentativa_id") != tentativa]
        return aceito

    def encerrar(self, *_):
        log.info("Encerrando...")
        self.parar = True
        with self._trava:
            paralelas = list(self.em_paralelo.values())
            monitores = list(self.monitores_em_curso.values())
        interrompidas = list(self.tarefas_atuais) + list(self.aguardando.values())
        if interrompidas:
            log.info("ATF em andamento preservadas para conferência: %s", ", ".join(t["id"] for t in interrompidas))
        if paralelas:
            log.info("NFS-e em andamento preservadas para conferência: %s", ", ".join(t["id"] for t in paralelas))
        for m in monitores:  # a consulta interrompida sai de novo na próxima volta do robô
            try:
                self.portal.devolver_monitor(m)
            except Exception:
                pass
        with self._trava:  # Monitor NFC-e: a consulta interrompida sai de novo na próxima volta do robô
            nfces = list(self.nfce_em_curso.values())
        for m in nfces:
            try:
                self.portal.devolver_nfce(m)
            except Exception:
                pass
        with self._trava:
            emitidas = list(self.emitidas_em_curso.values())
        for m in emitidas:
            try:
                self.portal.devolver_nfe_emitidas(m)
            except Exception:
                pass
        self.executor.fechar()
        sys.exit(0)


    def _executar_grupo_portal(self, pares: list):
        trabalhos = [trabalho for _, trabalho in pares]
        self.em_curso.update({id(trabalho): (tarefa, {}) for tarefa, trabalho in pares})
        resultados = self.executor.executar_rodada(trabalhos)
        falha = None
        for (tarefa, trabalho), resultado in zip(pares, resultados, strict=True):
            trabalho.senha = ""
            try:
                self._registrar_resultado(tarefa, trabalho, resultado)
            except Exception as erro:  # a falha de uma empresa não perde o que as seguintes coletaram
                falha = falha or erro
        if falha:
            raise falha


    def _a_antecipar(self, tarefa, resultado) -> dict:
        """P07: o que já pode ir à pasta enquanto a caixa do ATF não devolve o resto. Só na entrega pela pasta."""
        prontos = {tipo: a for tipo, a in resultado.gravados.items() if a and tipo in resultado.prontos}
        try:
            return prontos if prontos and getattr(self, "entrega_drive", None) and self.portal.entrega_rota(tarefa) == "nova" else {}
        except Exception as erro:  # o fim da coleta entrega tudo
            log.warning("Rota da entrega da tarefa %s não confirmada: %s", tarefa["id"], erro)
            return {}


    def _registrar_resultado(self, tarefa, trabalho, resultado):
        da_entrega = getattr(self, "entrega_drive", None)
        if resultado.caixa_ocupada:
            try:
                if self.portal.adiar_tarefa(tarefa, "A caixa do ATF está em uso por outra consulta deste login. "
                                                    "O robô tenta de novo em 10 minutos."):
                    log.info("   %s: caixa do ATF em uso; volta à fila.", tarefa["nome"])
                    self.tarefas_atuais = [x for x in self.tarefas_atuais if x.get("tentativa_id") != tarefa["tentativa_id"]]
                    return
            except Exception as e:  # nada foi consultado: vencida a reserva, a tarefa volta à fila sozinha
                log.warning("   %s: não deu para devolver à fila (%s).", tarefa["nome"], type(e).__name__)
                return
        if resultado.pendente:
            # A caixa continua pendente, inclusive quando o banco recusou a atualização.
            self.aguardando[id(trabalho)] = tarefa
            trabalho.parcial = resultado.detalhes
            prontos = self._a_antecipar(tarefa, resultado)
            # ainda não chegou ao Drive: "Concluído" só depois. A cópia não muda `parcial`, de que a suspensão depende
            detalhes = {tipo: {**d, "situacao": "aguardando_drive"} if d.get("situacao") == "concluido" and (tipo in prontos or da_entrega and tipo in TIPO_TELA)
                        else dict(d) for tipo, d in resultado.detalhes.items()}
            for tipo in prontos:  # aponta nomes do acervo, que não são os da pasta
                detalhes[tipo].pop("importacao_xml", None)
            aceito = self.portal.atualizar_tarefa_reservada(tarefa, {"mensagem": resultado.mensagem[:500], "detalhes": detalhes})
            if aceito and prontos:  # nesta ordem: o "Concluído" da antecipação não pode ser sobrescrito
                da_entrega.antecipar(tarefa, prontos)
        else:
            aceito = self._finalizar(tarefa, resultado, trabalho)
        if not aceito and not resultado.pendente:
            trabalho.perder_reserva()  # a rodada pode ter acabado em erro sem saber do cancelamento
        if trabalho.parada_decidida:
            self.portal.confirmar_parada(tarefa)
        if aceito:
            log.info("   %s -> %s: %s", tarefa["nome"], resultado.status, resultado.mensagem)


    def _lote_interrompido(self):
        pendentes = {t["tentativa_id"] for t in self.aguardando.values()}
        return [t for t in self.tarefas_atuais if t.get("tentativa_id") and t["tentativa_id"] not in pendentes]


# ====================================================================== NFS-e (Portal Nacional)
def _meses_refeitos(refeitos: dict[str, dict]) -> list[dict]:
    return [{"competencia": m, "sairam": len(v["sairam"]), "entraram": len(v["entraram"])} for m, v in refeitos.items()]


def _texto_dos_refeitos(meses: list[dict], aviso: str) -> str:
    """PO-78-39 e 40: o que a tela mostra no serviço quando um mês já entregue mudou."""
    def conta(n: int, um: str, varios: str) -> list[str]:
        return [f"{um} 1 nota" if n == 1 else f"{varios} {n} notas"] if n else []

    movimento = " e ".join(conta(sum(m["sairam"] for m in meses), "saiu", "saíram")
                           + conta(sum(m["entraram"] for m in meses), "entrou", "entraram")) or "sem nota a mais nem a menos"
    nomes = [f"{m['competencia'][5:]}/{m['competencia'][:4]}" for m in meses]
    quais = nomes[0] if len(nomes) == 1 else ", ".join(nomes[:-1]) + " e " + nomes[-1] if len(nomes) <= 3 else (
        f"{len(nomes)} meses, de {nomes[0]} a {nomes[-1]}")
    return (f"O robô refez {quais}, já entregue{'s' if len(nomes) > 1 else ''}: {movimento}. "
            f"Antes de usar, abra o {aviso} na pasta d{'o mês' if len(nomes) == 1 else 'e cada mês'}.")


def confirmar_nfse(cfg: dict, t: dict, r: Resultado):
    """Depois que o portal aceitou o resultado. Se falhar, o próximo pedido só repete a mensagem."""
    import nfse
    if not r.nfse_refeitos:
        return
    try:
        nfse.confirmar_aceito(cfg["pastas"]["destino"], contexto_nfse(t), r.nfse_refeitos)
    except (ArmazenamentoOcupado, IdentidadeArmazenamentoInvalida, OSError, nfse.ErroADN) as erro:
        log.warning("   NFS-e %s: aviso de mês refeito fica pendente e será repetido: %s", t.get("nome"), erro)


def executar_nfse(cfg: dict, t: dict, privada, sessao_falsa=None, *, confirmar_reserva=None) -> Resultado:
    """Uma tarefa da NFS-e: abre o certificado A1 (só na memória), busca as notas da competência pela API
    oficial e devolve a situação de cada serviço (emitidas, recebidas, PDF, relatório de retenções)."""
    import nfse

    tipos = t.get("tipos") or []
    competencia = str(t["data_inicio"])[:7]

    def todos(situacao: str, mensagem: str) -> dict:
        return {tipo: {"situacao": situacao, "mensagem": mensagem[:200]} for tipo in tipos}

    try:
        contexto = contexto_nfse(t)
    except (KeyError, TypeError, ValueError) as erro:
        return Resultado("erro", f"Contexto NFS-e inválido: {erro}", detalhes=todos("erro", "contexto inválido"))

    try:
        if confirmar_reserva is not None:
            confirmar_reserva(forcar=True)
        pfx = cripto.decifrar_arquivo(t["pfx_cifrado"], privada)
        senha = cripto.decifrar(t["senha_cifrada"], privada)
    except cripto.SenhaIlegivel as e:
        return Resultado("certificado", f"Certificado não pôde ser aberto: {e}", detalhes=todos("erro", "certificado não pôde ser aberto"))
    try:
        info = nfse.dados_do_certificado(pfx, senha)
    except nfse.ErroADN as e:
        return Resultado("certificado", str(e), detalhes=todos("erro", "certificado recusado"))
    validade = info["validade"]
    if validade and validade.replace(tzinfo=validade.tzinfo or timezone.utc) < datetime.now(timezone.utc):
        msg = f"O certificado A1 venceu em {validade:%d/%m/%Y}. Envie o certificado novo em Certificados."
        return Resultado("certificado", msg, detalhes=todos("erro", "certificado vencido"))
    cnpj = t["cnpj"]
    # o CNPJ consultado vai sempre: com o certificado da própria empresa, o da matriz (filial) ou o do escritório
    # (procuração eletrônica, desde 01/11/2026). Sem ele, o Portal Nacional passou a recusar a consulta.
    consulta = cnpj
    procuracao = bool(t.get("procurador"))
    meses_extra: list[tuple[str, int]] = []
    meses_mei = []
    try:
        with nfse.contexto_tls(pfx, senha) as ctx:
            cliente = nfse.ClienteADN(sessao_falsa or nfse.sessao_com_certificado(ctx), cnpj_consulta=consulta)
            destino = cfg["pastas"]["destino"]
            opcoes = dict(pdf="nfse_pdf" in tipos, com_emitidas="nfse_emitidas" in tipos,
                          com_recebidas="nfse_recebidas" in tipos, relatorio="nfse_retencoes" in tipos)
            if confirmar_reserva is not None:
                opcoes["confirmar_reserva"] = confirmar_reserva
            if t.get("pela_pasta"):
                opcoes["entrega"] = str(t["id"])
            elif t.get("rota") == "":  # nula, sem Drive neste robô: não se sabe por onde o escritório recebe
                opcoes["entrega"] = ""
            anteriores = nfse.meses_sem_busca(competencia, t.get("meses_consultados") or [])
            r = nfse.baixar_competencia(cliente, contexto, competencia, destino, historico=t.get("historico"), **opcoes)
            # O cache contém emitidas mesmo se o usuário escolheu só salvar as recebidas.
            meses_mei.append(r.resumo_mei)
            # MEI (cadastrado como MEI na SEFAZ ou que emite NFS-e como MEI) que ainda não tinha o ano: os meses de
            # janeiro até a competência saem junto, somente onde ainda não há registro no banco
            if anteriores and not t.get("mei_bloqueado", False) and (t.get("mei") or r.detectado_mei):
                for mes in anteriores:
                    extra = nfse.baixar_competencia(cliente, contexto, mes, destino, atualizar=False,
                                                    **opcoes)
                    if extra.nao_refeitos:
                        r.nao_refeitos = sorted({*r.nao_refeitos, mes})
                        continue
                    r.entregas |= extra.entregas
                    n = len(extra.emitidas) + len(extra.recebidas)
                    meses_mei.append(extra.resumo_mei)
                    if n:
                        meses_extra.append((mes, n))
                log.info("   MEI %s: meses anteriores do ano conferidos (%s)", t["nome"],
                         ", ".join(f"{m[5:]}/{m[:4]}: {n} nota(s)" for m, n in meses_extra) or "nenhuma nota")
    except ArmazenamentoOcupado as erro:
        if confirmar_reserva is not None:
            raise
        return Resultado("erro", str(erro), detalhes=todos("erro", str(erro)))
    except (IdentidadeArmazenamentoInvalida, OSError) as erro:
        return Resultado("erro", str(erro), detalhes=todos("erro", str(erro)))
    except nfse.ErroADN as e:
        texto = str(e)
        if "certificado" in texto.lower() and "E2214" not in texto:
            if procuracao:  # certificado do escritório recusado para esta empresa: falta a procuração dela
                texto = ("O Portal Nacional não aceitou o certificado do escritório para esta empresa. Confira se ela deu "
                         "procuração eletrônica ao escritório no e-CAC (com acesso à NFS-e) e se a procuração está válida. "
                         f"Resposta do portal: {texto}")
                return Resultado("certificado", texto, detalhes=todos("erro", "sem procuração da empresa para o escritório"))
            return Resultado("certificado", texto, detalhes=todos("erro", "certificado recusado pelo Portal Nacional"))
        if "fora do ar" in texto or "limitando" in texto or "E2214" in texto:
            return Resultado("fora_do_ar", texto, detalhes=todos("erro", "Portal Nacional fora do ar; agende de novo mais tarde"))
        return Resultado("erro", texto, detalhes=todos("erro", texto))
    finally:
        del pfx, senha

    detalhes, partes = {}, []
    detalhes["mei_nfse"] = {"meses": meses_mei, "detectado_no_xml": r.detectado_mei}
    consultados = {m["competencia"] for m in meses_mei}
    if outros := [m for m in r.receitas if m["competencia"] not in consultados]:
        detalhes["mei_nfse"]["refeitos"] = outros
    for tipo, notas, rotulo in (("nfse_emitidas", r.emitidas, "emitida"), ("nfse_recebidas", r.recebidas, "recebida")):
        if tipo in tipos:
            detalhes[tipo] = ({"situacao": "concluido", "mensagem": f"{len(notas)} nota(s)", "arquivos": len(notas)} if notas
                              else {"situacao": "sem_movimento", "mensagem": f"nenhuma nota {rotulo} na competência", "sem_notas": True})
            partes.append(f"{len(notas)} {rotulo}(s)")
    total = len(r.emitidas) + len(r.recebidas)
    if "nfse_pdf" in tipos:
        if not total:
            detalhes["nfse_pdf"] = {"situacao": "sem_movimento", "mensagem": "sem notas na competência", "sem_notas": True}
        elif r.pdfs_faltando:
            detalhes["nfse_pdf"] = {"situacao": "erro" if not r.pdfs else "concluido",
                                    "mensagem": f"o Portal Nacional não entregou {r.pdfs_faltando} PDF(s)", "arquivos": r.pdfs}
        else:
            extra = f" ({r.pdfs_gerados} gerado(s) a partir do XML)" if r.pdfs_gerados else ""
            detalhes["nfse_pdf"] = {"situacao": "concluido", "mensagem": f"{r.pdfs} PDF(s){extra}", "arquivos": r.pdfs}
    if "nfse_retencoes" in tipos:
        detalhes["nfse_retencoes"] = ({"situacao": "concluido", "mensagem": "relatório salvo", "arquivos": 1} if r.relatorio
                                      else {"situacao": "sem_movimento", "mensagem": "sem notas na competência", "sem_notas": True})
    if r.refeitos:
        meses = _meses_refeitos(r.refeitos)
        aviso = nfse.AVISO_NA_PASTA_NOVA if t.get("pela_pasta") else nfse.AVISO_DO_MES
        # na pasta nova o ATF também tem aviso: o sino precisa dizer qual abrir
        detalhes["nfse_refeitos"] = {"meses": meses, **({"aviso": aviso} if t.get("pela_pasta") else {})}
        servico = detalhes[next(tipo for tipo in tipos if tipo in detalhes)]
        servico["mensagem"] = f"{servico['mensagem']}. {_texto_dos_refeitos(meses, aviso)}"
    if r.nao_refeitos:
        detalhes["nfse_nao_refeitos"] = {"meses": r.nao_refeitos}  # aparece no sino da LotiVisse
    if r.canceladas:
        partes.append(f"{r.canceladas} cancelada(s) fora")
    if meses_extra:
        partes.append(f"e mais {sum(n for _, n in meses_extra)} nota(s) dos meses anteriores do ano (MEI)")
    pasta = r.pasta.parent.relative_to(Path(destino).resolve()).as_posix() if r.pasta else ""
    return Resultado("concluido" if total else "sem_notas", "NFS-e: " + ", ".join(partes) if partes else "NFS-e: nada a baixar",
                     qtd_xml=total, detalhes=detalhes, pasta=pasta,
                     nfse_refeitos=r.refeitos, nfse_entregas=r.entregas)


ESPERA_CNPJ_RECEBIDAS_SEGUNDOS = 10 * 60  # espera da vez de um CNPJ consultado noutro escritório
_TRAVAS_CNPJ_RECEBIDAS: dict[str, threading.Lock] = {}
_TRAVA_DAS_TRAVAS = threading.Lock()


def _trava_cnpj_recebidas(cnpj: str) -> threading.Lock:
    with _TRAVA_DAS_TRAVAS:
        return _TRAVAS_CNPJ_RECEBIDAS.setdefault(cnpj, threading.Lock())


def contexto_recebidas(m: dict) -> ContextoArmazenamento:
    return ContextoArmazenamento("portal", m.get("org_id"), "nfe_recebidas", "cnpj", m.get("cnpj"),
                                 m.get("nome") or "", m.get("codigo") or "", m.get("org_nome") or "")


def executar_monitor(cfg: dict, m: dict, privada, sessao_falsa=None, *, confirmar_reserva=None) -> dict:
    """Uma empresa do Monitor Fiscal: abre o A1 (só na memória), consulta o Ambiente Nacional da NF-e desde o
    último NSU e devolve o que gravar no portal (notas, NSU, situação e quando consultar de novo)."""
    import nfe
    import nfse

    base = {"ultimo_nsu": m.get("ultimo_nsu") or 0, "notas": []}
    try:
        pfx = cripto.decifrar_arquivo(m["pfx_cifrado"], privada)
        senha = cripto.decifrar(m["senha_cifrada"], privada)
    except cripto.SenhaIlegivel as e:
        return {**base, "status": "certificado", "mensagem": f"Certificado não pôde ser aberto: {e}"}
    try:
        info = nfse.dados_do_certificado(pfx, senha)
        validade = info["validade"]
        if validade and validade.replace(tzinfo=validade.tzinfo or timezone.utc) < datetime.now(timezone.utc):
            return {**base, "status": "certificado",
                    "mensagem": f"O certificado A1 venceu em {validade:%d/%m/%Y}. Envie o certificado novo em Certificados."}
        opc = cfg.get("monitor_nfe") or {}
        with nfse.contexto_tls(pfx, senha) as ctx:
            if sessao_falsa is None:  # a SEFAZ usa certificados da ICP-Brasil, que não vêm no sistema
                pasta_cadeia = Path(cfg["chaves"]["privada"]).parent
                cadeia = nfe.cadeia_icp_brasil(pasta_cadeia)
                if cadeia:
                    ctx.load_verify_locations(str(cadeia))
                # Erro 9: o Ambiente Nacional não manda a AC intermediária; completa pelo AIA (conferido antes de usar)
                ambiente = str(opc.get("ambiente", "1"))
                for host in dict.fromkeys(urlparse(u).hostname for u in (nfe.EVENTO[ambiente], nfe.DISTRIBUICAO[ambiente])):
                    extra = nfe.cadeia_do_site(host, pasta_cadeia, cadeia)
                    if extra:
                        ctx.load_verify_locations(str(extra))
            sessao = sessao_falsa or nfse.sessao_com_certificado(ctx)
            cliente = nfe.ClienteNfe(sessao, m["cnpj"], uf=str(opc.get("uf_autor", "25")), ambiente=str(opc.get("ambiente", "1")),
                                     assinador=nfe.assinador_do_pfx(pfx, senha), dormir=time.sleep)
            r = nfe.monitorar(cliente, int(m.get("ultimo_nsu") or 0), cfg["pastas"]["destino"], contexto_recebidas(m),
                              ciencia=bool(m.get("ciencia", True)), pendentes=m.get("pendentes") or [],
                              pdf=bool(opc.get("pdf", True)), confirmar_reserva=confirmar_reserva,
                              lacunas=m.get("lacunas"), buscas=m.get("buscas"))
    except (nfse.ErroADN, nfe.ErroSefaz) as e:
        texto = str(e)
        if "certificado" in texto.lower():
            return {**base, "status": "certificado", "mensagem": texto}
        return {**base, "status": "erro", "mensagem": texto, "espera_minutos": 61}
    finally:
        del pfx, senha
    partes = [f"{r.novas_completas} nota(s) com XML"]
    if r.resumos:
        partes.append(f"{r.resumos} aguardando o XML completo")
    if r.canceladas:
        partes.append(f"{r.canceladas} cancelada(s)")
    if r.aviso:
        partes.append(r.aviso)
    return {"status": "erro" if r.parcial else "ok", "mensagem": ", ".join(partes), "ultimo_nsu": r.ult_nsu, "max_nsu": r.max_nsu,
            "lacunas": r.lacunas, "buscas": r.buscas,
            "notas": [n.para_portal() for n in r.notas.values()], "espera_minutos": r.espera_minutos}


# ====================================================================== Monitor NFC-e
def executar_nfce(cfg: dict, m: dict, privada, sessao_falsa=None, captcha_falso=None, sessao_web=None, *,
                  confirmar_reserva=None) -> dict:
    """Uma empresa do Monitor NFC-e: abre o A1 (só na memória), procura as notas novas de cada série na SVRS,
    consulta a situação, baixa os documentos da consulta pública e devolve o que gravar no portal."""
    import nfce
    import nfse

    base = {"series": [], "notas": []}
    if str(m.get("cuf") or "") not in nfce.UFS_ATENDIDAS:
        return {**base, "status": "erro", "espera_minutos": 24 * 60,
                "mensagem": f"A busca de NFC-e ainda não atende a UF de código {m.get('cuf') or '?'}."}
    try:
        pfx = cripto.decifrar_arquivo(m["pfx_cifrado"], privada)
        senha = cripto.decifrar(m["senha_cifrada"], privada)
    except cripto.SenhaIlegivel as e:
        return {**base, "status": "certificado", "mensagem": f"Certificado não pôde ser aberto: {e}"}
    opc = cfg.get("monitor_nfce") or {}
    try:
        info = nfse.dados_do_certificado(pfx, senha)
        validade = info["validade"]
        if validade and validade.replace(tzinfo=validade.tzinfo or timezone.utc) < datetime.now(timezone.utc):
            return {**base, "status": "certificado",
                    "mensagem": f"O certificado A1 venceu em {validade:%d/%m/%Y}. Envie o certificado novo em Certificados."}
        with nfse.contexto_tls(pfx, senha) as ctx:
            if sessao_falsa is None:  # a SVRS usa certificados da ICP-Brasil, que não vêm no sistema
                import nfe
                cadeia = nfe.cadeia_icp_brasil(Path(cfg["chaves"]["privada"]).parent)
                if cadeia:
                    ctx.load_verify_locations(str(cadeia))
            sessao = sessao_falsa or nfse.sessao_com_certificado(ctx)
            cliente = nfce.ClienteSvrs(sessao, ambiente=str(opc.get("ambiente", "1")), intervalo=float(opc.get("intervalo", 2.0)),
                                       limite=int(opc.get("limite_consultas", 150)))
            captcha = captcha_falso
            if captcha is None and opc.get("doiscaptcha_chave"):
                import nfce_rn_consulta
                captcha = nfce_rn_consulta.DoisCaptcha(str(opc["doiscaptcha_chave"]))
            r = nfce.monitorar(cliente, m, cfg["pastas"]["destino"], opc, captcha=captcha, sessao_web=sessao_web,
                               confirmar_reserva=confirmar_reserva)
    except (nfse.ErroADN, nfce.ErroNfce) as e:
        texto = str(e)
        if "certificado" in texto.lower():
            return {**base, "status": "certificado", "mensagem": texto}
        return {**base, "status": "erro", "mensagem": texto, "espera_minutos": 61}
    finally:
        del pfx, senha
    return r.para_portal()


# ====================================================================== Monitor NF-e emitidas
def registrar_saldos(portal, cfg: dict, *, doiscaptcha=None) -> None:
    """Lê o saldo das APIs pagas que têm consulta de saldo (hoje, o 2Captcha) e grava no portal, para o painel do
    administrador. Uma chave recusada vira aviso no painel."""
    chave = str((cfg.get("monitor_nfce") or {}).get("doiscaptcha_chave") or "").strip()
    if not chave:
        return
    if doiscaptcha is None:
        import nfce_rn_consulta
        doiscaptcha = nfce_rn_consulta.DoisCaptcha
    try:
        saldo, aviso = doiscaptcha(chave).saldo(), ""
    except (RuntimeError, ValueError, requests.RequestException) as e:
        saldo, aviso = None, str(e)
    portal.registrar_saldo("2captcha", saldo, "USD", 0, aviso)


def registrar_uso_meudanfe(portal, uso) -> None:
    """XML baixados no Meu Danfe nesta rodada e o aviso de créditos/API Key. Download que volta a dar certo limpa o aviso."""
    if uso.aviso is None and not uso.baixados:
        return
    portal.registrar_saldo("meudanfe", None, "BRL", uso.baixados, uso.aviso if uso.aviso is not None else "")


def portal_das_emitidas(opc: dict, sessao, ambiente=None, *, http=None, dormir=time.sleep, uso=None):
    """De onde vem o XML das NF-e emitidas: a API do Meu Danfe, se há API Key (variável MEUDANFE_API_KEY ou
    `meudanfe_chave` na configuração); senão, o Portal DF-e da SVRS com o A1. None = download desligado."""
    import meudanfe
    import nfe_svrs_portal

    if not opc.get("baixar_xml", True):
        return None
    ambiente = os.environ if ambiente is None else ambiente
    api_key = (ambiente.get("MEUDANFE_API_KEY") or opc.get("meudanfe_chave") or "").strip()
    if api_key:
        cliente = meudanfe.ClienteMeuDanfe(api_key, http=http, dormir=dormir,
                                           intervalo=float(opc.get("intervalo_meudanfe", 2.0)))
        return lambda chave: meudanfe.baixar(cliente, chave, uso=uso)
    return lambda chave: nfe_svrs_portal.baixar_xml(sessao, chave)


def executar_nfe_emitidas(cfg: dict, m: dict, privada, sessao_falsa=None, portal_falso=None, *,
                          confirmar_reserva=None, uso_meudanfe=None) -> dict:
    """Uma empresa do Monitor NF-e emitidas: abre o A1 (só na memória), procura as notas novas de cada série na
    SVRS NF-e, consulta a situação, baixa o XML (Meu Danfe ou Portal DF-e da SVRS) e devolve o que gravar no portal."""
    import nfce
    import nfe_emitidas
    import nfse

    base = {"series": [], "notas": []}
    if str(m.get("cuf") or "") not in nfe_emitidas.UFS_ATENDIDAS:
        return {**base, "status": "erro", "espera_minutos": 24 * 60,
                "mensagem": f"A busca de NF-e emitidas ainda não atende a UF de código {m.get('cuf') or '?'}."}
    try:
        pfx = cripto.decifrar_arquivo(m["pfx_cifrado"], privada)
        senha = cripto.decifrar(m["senha_cifrada"], privada)
    except cripto.SenhaIlegivel as e:
        return {**base, "status": "certificado", "mensagem": f"Certificado não pôde ser aberto: {e}"}
    opc = cfg.get("monitor_nfe_emitidas") or {}
    try:
        info = nfse.dados_do_certificado(pfx, senha)
        validade = info["validade"]
        if validade and validade.replace(tzinfo=validade.tzinfo or timezone.utc) < datetime.now(timezone.utc):
            return {**base, "status": "certificado",
                    "mensagem": f"O certificado A1 venceu em {validade:%d/%m/%Y}. Envie o certificado novo em Certificados."}
        with nfse.contexto_tls(pfx, senha) as ctx:
            if sessao_falsa is None:  # a SVRS usa certificados da ICP-Brasil, que não vêm no sistema
                import nfe
                cadeia = nfe.cadeia_icp_brasil(Path(cfg["chaves"]["privada"]).parent)
                if cadeia:
                    ctx.load_verify_locations(str(cadeia))
            sessao = sessao_falsa or nfse.sessao_com_certificado(ctx)
            if sessao_falsa is None:
                sessao.headers["Accept"] = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
            cliente = nfe_emitidas.ClienteSvrsNfe(sessao, ambiente=str(opc.get("ambiente", "1")),
                                                  intervalo=float(opc.get("intervalo", 2.0)),
                                                  limite=int(opc.get("limite_consultas", 150)))
            portal = portal_falso if portal_falso is not None else portal_das_emitidas(opc, sessao, uso=uso_meudanfe)
            r = nfe_emitidas.monitorar(cliente, m, cfg["pastas"]["destino"], opc, portal=portal,
                                       confirmar_reserva=confirmar_reserva)
    except (nfse.ErroADN, nfce.ErroNfce) as e:
        texto = str(e)
        if "certificado" in texto.lower():
            return {**base, "status": "certificado", "mensagem": texto}
        return {**base, "status": "erro", "mensagem": texto, "espera_minutos": 61}
    finally:
        del pfx, senha
    return r.para_portal()


# ====================================================================== modo local
def rodar_local(cfg: dict, arquivo: str, inicio: date, fim: date, *, contexto_local: tuple[str, str]):
    leitura = planilha.ler(arquivo)
    for e in leitura.erros + leitura.avisos:
        log.warning(e)
    if not leitura.empresas:
        sys.exit("Nenhuma empresa válida na planilha.")
    log.info("%d empresa(s), competência %s a %s", len(leitura.empresas), f"{inicio:%d/%m/%Y}", f"{fim:%d/%m/%Y}")
    # a senha do login é a primeira preenchida na planilha (as outras linhas do login podem vir em branco)
    senhas: dict[str, str] = {}
    for emp in leitura.empresas:
        if emp.senha:
            senhas.setdefault(emp.login.lower(), emp.senha)
    executor = Executor(cfg)
    resultados = []
    posicao: dict[int, int] = {}  # trabalho -> linha em resultados (a leitura final pode trocar o resultado)
    parada = ""
    try:
        prontos = []
        for emp in leitura.empresas:
            senha = senhas.get(emp.login.lower())
            if not senha:
                resultados.append((emp, Resultado("senha_invalida", f"SENHA do login {emp.login} em branco na planilha.")))
                continue
            prontos.append((emp, Trabalho(ie=emp.ie, nome=emp.nome, login=emp.login, senha=senha, tipos=emp.tipos,
                                          inicio=inicio, fim=fim, cnpj=emp.cnpj, codigo=emp.codigo,
                                          contexto=ContextoArmazenamento("local", contexto_local[0], "sefaz_pb", "ie", emp.ie, emp.nome, emp.codigo, contexto_local[1]))))
        for grupo in rodadas(prontos, cfg["atf"]["empresas_por_rodada"], chave=lambda p: p[1].login):
            log.info("Rodada do login %s: %d empresa(s)", grupo[0][1].login, len(grupo))
            try:
                rs = executor.executar_rodada([t for _, t in grupo])
            except ChromeIndisponivel as e:
                sys.exit(str(e))
            except MensagensIndisponiveis as e:
                parada = str(e)
                for emp, _ in grupo:
                    resultados.append((emp, Resultado("erro", f"Parado: {e}")))
                break
            for (emp, t), r in zip(grupo, rs):
                log.info("   %s -> %s: %s", emp.nome, r.status, r.mensagem)
                resultados.append((emp, r))
                posicao[id(t)] = len(resultados) - 1
        # no final: mais uma leitura das mensagens para as rodadas que ficaram esperando
        if executor.pendencias:
            repescados, tudo = executor.repescar(ler=not parada)
            for trabalhos, rs in repescados:
                for t, r in zip(trabalhos, rs):
                    emp = resultados[posicao[id(t)]][0]
                    resultados[posicao[id(t)]] = (emp, r)
                    log.info("   %s -> %s: %s", emp.nome, r.status, r.mensagem)
            if not tudo and not parada:
                parada = ("o ATF não entregou todos os XML em Minhas Mensagens, nem na última leitura do final. "
                          "O robô parou de vez.")
    finally:
        executor.fechar()
    log.info("Relatório: %s", salvar_relatorio(cfg, resultados, inicio, contexto_local=contexto_local))
    if parada:
        log.error("ERRO: %s O que já tinha sido baixado foi salvo; rode de novo mais tarde para o que faltou.", parada)
        sys.exit(1)


def salvar_relatorio(cfg, resultados, inicio: date, *, contexto_local: tuple[str, str]) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    wb = Workbook()
    ws = wb.active
    ws.title = "Resultado"
    ws.append(["ID", "Nome fantasia", "Inscrição estadual", "Status", "XML", "Mensagem", "Pasta"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for emp, r in resultados:
        ws.append([emp.codigo, emp.nome, planilha.formatar_ie(emp.ie), r.status, r.qtd_xml, r.mensagem, r.pasta])
    for col, w in zip("ABCDEFG", (10, 32, 16, 16, 8, 70, 40)):
        ws.column_dimensions[col].width = w
    pasta = area_do_contexto(cfg["pastas"]["destino"], "_relatorios", "local", contexto_local[0], str(uuid4()))
    destino = arquivo_validado(pasta, f"xml_{inicio:%Y-%m}.xlsx")
    try:
        publicar_arquivo(destino, wb.save)
    finally:
        wb.close()
    return destino


def testar_nfse(cfg: dict, competencia: str | None, *, contexto_local: tuple[str, str]):
    """Baixa as NFS-e de uma competência pelo Portal Nacional com um .pfx escolhido na hora.
    A senha é digitada aqui e não fica gravada em lugar nenhum."""
    import getpass

    import nfse

    caminho = input("Arquivo do certificado A1 (.pfx ou .p12) — pode arrastar o arquivo para esta janela: ")
    caminho = Path(caminho.strip().strip('"').strip("'"))
    if not caminho.is_file():
        sys.exit(f"Não achei o arquivo: {caminho}")
    pfx = caminho.read_bytes()
    senha = getpass.getpass("Senha do certificado (não aparece enquanto digita): ")
    try:
        info = nfse.dados_do_certificado(pfx, senha)
    except nfse.ErroADN as e:
        sys.exit(str(e))
    doc = f"CNPJ {info['cnpj']}" if info["cnpj"] else (f"CPF {info['cpf']}" if info["cpf"] else "(documento não encontrado)")
    print(f"Certificado: {info['nome']}  {doc}  válido até {info['validade']:%d/%m/%Y}")
    consulta = nfse.so_digitos(input("CNPJ a consultar: Enter = o do certificado; para uma filial ou uma empresa que deu "
                                     "procuração ao escritório, digite o CNPJ dela: "))
    cnpj = info["cnpj"]
    if not (consulta or cnpj):
        sys.exit("Certificado de pessoa física (e-CPF): informe o CNPJ da empresa a consultar.")
    try:
        inicio, _ = competencias(competencia)[0]
    except ValueError:
        sys.exit("Competência inválida: use MM/AAAA (ex.: 09/2026).")
    comp = f"{inicio:%Y-%m}"
    alvo = consulta or cnpj
    try:
        contexto = ContextoArmazenamento("local", contexto_local[0], "nfse_nacional", "cnpj", alvo,
                                         info["nome"] or alvo, nome_contexto=contexto_local[1])
    except (TypeError, ValueError) as erro:
        sys.exit(str(erro))
    log.info("NFS-e %s de %s: consultando o Portal Nacional...", f"{inicio:%m/%Y}", alvo)
    try:
        with nfse.contexto_tls(pfx, senha) as ctx:
            cliente = nfse.ClienteADN(nfse.sessao_com_certificado(ctx), cnpj_consulta=alvo)
            r = nfse.baixar_competencia(cliente, contexto, comp, cfg["pastas"]["destino"])
    except (nfse.ErroADN, IdentidadeArmazenamentoInvalida, ArmazenamentoOcupado, OSError) as e:
        sys.exit(f"Erro: {e}")
    log.info("%d documento(s) novo(s) recebido(s) do Portal Nacional", r.novos_documentos)
    log.info("Competência %s: %d emitida(s), %d recebida(s), %d cancelada(s) fora do relatório",
             f"{inicio:%m/%Y}", len(r.emitidas), len(r.recebidas), r.canceladas)
    log.info("PDF: %d salvo(s), %d não entregue(s) pelo portal", r.pdfs, r.pdfs_faltando)
    if r.relatorio:
        log.info("Relatório de retenções: %s", r.relatorio)
    log.info("Arquivos em: %s", r.pasta)


# ====================================================================== entrada
def endereco_banco(valor: str) -> str:
    """Aceita somente a origem do banco, sem credenciais nem parâmetros na URL."""
    if not isinstance(valor, str) or not valor or any(c.isspace() for c in valor):
        raise config.ConfigInvalida("Informe o endereço do Supabase.")
    try:
        url = urlsplit(valor)
        _ = url.port  # Valida a porta antes de apresentar o endereço.
        if (url.scheme not in ("https", "http") or not url.hostname or url.username is not None
                or url.password is not None or url.path not in ("", "/") or "?" in valor or "#" in valor):
            raise ValueError
    except ValueError as erro:
        raise config.ConfigInvalida("Endereço do Supabase inválido. Use apenas a origem, sem credenciais ou parâmetros.") from erro
    return valor.rstrip("/")


def main():
    ap = argparse.ArgumentParser(description="Robô de XML da SEFAZ-PB")
    ap.add_argument("--gerar-chaves", action="store_true", help="cria o par de chaves das senhas do ATF")
    ap.add_argument("--mostrar-chave-publica", action="store_true", help="mostra de novo a chave pública")
    ap.add_argument("--modelo", metavar="PASTA", help="copia a planilha modelo para a pasta")
    ap.add_argument("--local", metavar="PLANILHA", help="roda direto da planilha, sem o portal")
    ap.add_argument("--competencia", help="MM/AAAA, ou um intervalo MM/AAAA-MM/AAAA (um mês de cada vez; padrão: mês anterior)")
    ap.add_argument("--mei-ano", action="store_true",
                    help="Dossiê MEI: busca de novo todos os meses do ano até a competência (sem isso, só os que faltam)")
    ap.add_argument("--enviar-mei", action="store_true",
                    help="manda ao painel o faturamento MEI já salvo neste PC e sai (o robô também faz isso ao ligar)")
    ap.add_argument("--gravar", nargs="?", const="", metavar="SERVICO",
                    help="grava os passos que você faz no Chrome do robô (ex.: --gravar faturas)")
    ap.add_argument("--nfse-teste", action="store_true",
                    help="NFS-e do Portal Nacional com um certificado A1 deste PC (pergunta o arquivo e a senha)")
    ap.add_argument("--conferir-banco", action="store_true", help="mostra o endereço efetivo do Supabase")
    ap.add_argument("--confirmar-banco", metavar="URL", help="confirma o banco antes de iniciar ou reenviar")
    ap.add_argument("--criar-contexto-local", action="store_true", help="autoriza o identificador persistente do modo local ATF ou teste NFS-e")
    args = ap.parse_args()
    if args.criar_contexto_local and not (args.nfse_teste or args.local):
        ap.error("--criar-contexto-local exige --local ou --nfse-teste")
    usa_portal = not (args.local or args.nfse_teste or args.gerar_chaves or args.mostrar_chave_publica
                     or args.modelo or args.gravar is not None)


    try:
        cfg = config.carregar(preparar_pastas=False)
        if usa_portal or args.conferir_banco:
            banco = endereco_banco(cfg["portal"]["supabase_url"])
            if args.conferir_banco:
                print(f"Banco efetivo: {banco}")
                return
            if not args.confirmar_banco or endereco_banco(args.confirmar_banco) != banco:
                sys.exit("Confira --conferir-banco e informe a URL esperada em --confirmar-banco.")
            cfg["portal"]["supabase_url"] = banco
        if args.nfse_teste or args.local:
            contexto_local = config.carregar_contexto_local(confirmar_criacao=args.criar_contexto_local)
        cfg["_avisos"] = config.resolver_pastas(cfg)
    except config.ConfigInvalida as erro:
        sys.exit(str(erro))

    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%d/%m %H:%M:%S",
        handlers=[logging.StreamHandler(), logging.FileHandler(config.RAIZ / "robo_xml.log", encoding="utf-8")],
    )
    for aviso in cfg.get("_avisos", []):
        log.warning("ATENÇÃO: %s", aviso)
    arquivos.FORMATO_COMPETENCIA = cfg["pastas"]["formato_competencia"]  # pasta do mês: 102026 ou 2026-10
    arquivos.GERAR_PDF = bool(cfg["pastas"].get("pdf_das_notas", True))
    if not (args.gerar_chaves or args.mostrar_chave_publica or args.modelo or args.gravar is not None):
        log.info("ATF e NFS-e por escritório: %s", Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS)
        log.info("NFS-e por escritório: %s", Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS)

    if args.gerar_chaves:
        publica = cripto.gerar_chaves(Path(cfg["chaves"]["privada"]))
        print("\nChave privada salva em:", cfg["chaves"]["privada"])
        print("Faça uma cópia de segurança dela (pendrive/cofre). Sem ela, as senhas cadastradas não abrem.\n")
        print("Cole este valor na variável XML_CHAVE_PUBLICA da Vercel:\n")
        print(publica)
        return
    if args.mostrar_chave_publica:
        print(cripto.publica_de(cripto.carregar_privada(cfg["chaves"]["privada"])))
        return
    if args.gravar is not None:
        from gravador import Gravador
        try:
            Gravador(cfg, args.gravar).gravar()
        except ChromeIndisponivel as e:
            sys.exit(str(e))
        return
    if args.modelo:
        print(planilha.copiar_modelo(args.modelo))
        return
    if args.nfse_teste:
        testar_nfse(cfg, args.competencia, contexto_local=contexto_local)
        return
    if args.mei_ano:
        cfg["mei"]["refazer_ano"] = True
    if args.local:
        try:
            periodos = competencias(args.competencia)
        except ValueError:
            sys.exit("Competência inválida: use MM/AAAA (ex.: 09/2026) ou um intervalo (ex.: 01/2026-09/2026).")
        for inicio, fim in periodos:
            if len(periodos) > 1:
                log.info("===== Competência %s =====", f"{inicio:%m/%Y}")
            rodar_local(cfg, args.local, inicio, fim, contexto_local=contexto_local)
            cfg["mei"]["refazer_ano"] = False  # o ano já foi refeito na primeira competência
        return

    robo = Robo(cfg)
    if args.enviar_mei:
        robo.enviar_historico_mei()
        return
    signal.signal(signal.SIGINT, robo.encerrar)
    signal.signal(signal.SIGTERM, robo.encerrar)
    robo.rodar()


if __name__ == "__main__":
    main()
