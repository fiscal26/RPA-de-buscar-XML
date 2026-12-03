"""Robô de XML da SEFAZ-PB (portal LotiVisse XML).

Roda no seu PC (com o Chrome aberto pelo abrir_chrome.bat), pega os agendamentos feitos no
portal, entra no ATF com o login do contador, pesquisa as notas de cada empresa pela inscrição
estadual e salva os XML em pastas.destino:
    <destino>/Arquivos baixados/<ID>-<Nome>/<MMAAAA>/<NF-e Saida | NF-e Entrada | NFC-e> - R$ <total>/
(o ZIP baixado do ATF é guardado como veio, sem descompactar)
Faturas, extrato de pagamentos, omissão e inadimplência e certidão de débitos saem na hora, em PDF:
    <destino>/Arquivos baixados/<ID>-<Nome>/<MMAAAA>/<Serviço>/<Serviço> <AAAA-MM>.pdf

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
import re
import signal
import socket
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from armazenamento import (ArmazenamentoOcupado, ContextoArmazenamento,
                           IdentidadeArmazenamentoInvalida, PASTA_CONTEXTOS)

import requests

import arquivos
import config
import cripto
import planilha
from atf_pb import (SERVICOS, TIPO_TELA, MensagensIndisponiveis, AtfPB, Diagnostico, Emissao, Envio, EtapaNaoConcluida, Recolha,
                    SenhaInvalida, SessaoExpirada, SiteForaDoAr)
from navegador import Chrome, ChromeIndisponivel

VERSAO = "0.5-nfse-contexto"
FALHA_NO_RETORNO = "O ATF não devolveu os XML. Tente agendar novamente mais tarde."

log = logging.getLogger("robo")


@dataclass
class Resultado:
    status: str                      # concluido | sem_notas | senha_invalida | certificado | erro | fora_do_ar
    mensagem: str
    qtd_xml: int = 0
    detalhes: dict = field(default_factory=dict)
    pasta: str = ""
    pendente: bool = False           # falta XML: o robô lê a caixa mais uma vez no final da execução


@dataclass
class Pendencia:
    """Rodada cujas mensagens não chegaram nas leituras da caixa: fica para o final da execução."""
    trabalhos: list
    senha: str
    envios: dict
    emissoes: dict
    esperadas: dict
    desde: datetime
    relevante: object
    alvos: list
    recolha: Recolha

    def faltam(self) -> dict[str, int]:
        return {c: n - self.recolha.recebidas.get(c, 0) for c, n in self.esperadas.items()
                if n - self.recolha.recebidas.get(c, 0) > 0}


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
    destino: str = ""  # pasta dos arquivos desta empresa (a do escritório dela, no robô da VPS)

    def __post_init__(self):
        self.tipos = arquivos.expandir_tipos(self.tipos)  # "cte" = CT-e Remetente + CT-e Destinatario

    @property
    def rotulo(self) -> str:
        return f"{self.nome} (IE {planilha.formatar_ie(self.ie)})"


def destino_da_tarefa(cfg: dict, tarefa: dict) -> str:
    """Pasta dos arquivos de uma tarefa do portal: a do escritório dela, quando o robô separa por escritório."""
    pastas = cfg["pastas"]
    escritorio = tarefa.get("org_nome") or ""
    if pastas.get("por_escritorio") and not escritorio:
        log.warning("O portal não informou o escritório da tarefa (rode o schema.sql de novo no Supabase); "
                    "os arquivos vão para a pasta principal.")
    return arquivos.destino_do_escritorio(pastas["destino"], escritorio, bool(pastas.get("por_escritorio")))


class Executor:
    """Mantém o Chrome e a sessão do ATF abertos e processa rodadas: um login, várias empresas.

    1. envia todas as consultas da rodada (cada empresa × cada XML marcado; Tipo de Exibição XML);
    2. acompanha Minhas Mensagens até o ATF entregar as respostas e baixa os anexos;
    3. distribui cada XML pela IE/CNPJ de dentro dele e salva nas pastas das empresas."""

    def __init__(self, cfg: dict, segundos_assistido: int | None = None):
        self.cfg = cfg
        self.segundos_assistido = segundos_assistido
        self.chrome: Chrome | None = None
        self.atf: AtfPB | None = None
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

    def _conferir_em_html(self, envios: dict, por_ie: dict, com_sessao):
        """Consulta em XML sem resposta a tempo, ou com um "Nenhum registro" que chegou atrasado (pode ser de outra
        consulta): refaz em HTML, que responde na hora. 0 registro = sem movimento; havendo notas, espera o XML
        (e pede de novo se o ATF não confirmou o envio para a caixa de mensagens)."""
        atf = self.atf
        for chave, envio in list(envios.items()):
            ie, tipo = chave
            t = por_ie.get(ie)
            if t is None:
                continue
            nome = arquivos.TIPOS.get(tipo, tipo)
            if envio.duvidoso:
                self._progresso(t, tipo, "andamento", "conferindo no ATF (consulta em HTML)")
                n = com_sessao(atf.conferir_html, tipo, ie, t.inicio, t.fim, nome)
            elif envio.ok and envio.notas_html and envio.atrasada and not envio.confirmada:
                n = envio.notas_html  # o HTML já mostrou notas, mas o XML recebeu um "Nenhum registro": pede de novo
            else:
                continue
            if n is None:
                log.info("   %s IE %s: não deu para conferir em HTML; fica como o ATF respondeu", nome, ie)
            elif n == 0:
                envio.sem_notas = True
            else:
                envio.sem_notas = False
                if not envio.confirmada:  # a consulta em XML pode não ter sido aceita: pede de novo
                    log.info("   %s IE %s: %d nota(s) no HTML; pedindo o XML de novo", nome, ie, n)
                    novo = com_sessao(atf.solicitar, tipo, ie, t.inicio, t.fim, nome)
                    atf.esperar_respostas_atrasadas(0)  # o HTML já respondeu: um alerta atrasado não vale mais
                    if novo.ok and novo.sem_notas:  # o ATF respondeu na hora que não há notas: vale a resposta
                        log.info("   %s IE %s: o XML pedido de novo voltou sem notas; fica sem movimento", nome, ie)
                        envio = envios[chave] = novo
                    elif novo.ok:
                        novo.sem_notas = False
                        novo.hora = min(h for h in (envio.hora, novo.hora) if h) if (envio.hora or novo.hora) else None
                        envio = envios[chave] = novo
            if not envio.ok:
                self._progresso(t, tipo, "erro", envio.resposta or "consulta não aceita")
            elif envio.sem_notas:
                self._progresso(t, tipo, "sem_movimento", "sem notas no período (conferido em HTML)" if n == 0
                                else "sem notas no período")
            else:
                self._progresso(t, tipo, "aguardando", "consulta enviada; o ATF entrega em Minhas Mensagens")

    @staticmethod
    def _impressao(login: str, senha: str) -> tuple[str, str]:
        return login.lower(), hashlib.sha256(senha.encode()).hexdigest()

    def _garantir_chrome(self, diag: Diagnostico):
        if self.atf is not None and not self.atf.page.is_closed():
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
        login, senha = trabalhos[0].login, trabalhos[0].senha
        if self._impressao(login, senha) in self.recusados:
            return [Resultado("senha_invalida", f"O ATF já recusou o login {login} nesta rodada; não tentei de novo "
                                                "para não bloquear o acesso. Atualize a senha e agende de novo.")] * len(trabalhos)
        diag = Diagnostico(self.cfg["pastas"]["diagnostico"], login)
        try:
            self._garantir_chrome(diag)
            return self._rodada(trabalhos)
        except SenhaInvalida as e:
            self.recusados.add(self._impressao(login, senha))
            return [Resultado("senha_invalida", f"Login {login} recusado pelo ATF: {e}")] * len(trabalhos)
        except SiteForaDoAr as e:
            return [Resultado("fora_do_ar", f"ATF fora do ar: {e} Agende de novo mais tarde.")] * len(trabalhos)
        except EtapaNaoConcluida as e:
            log.info("   motivo: %s", e)
            return [Resultado("erro", FALHA_NO_RETORNO)] * len(trabalhos)
        except (ChromeIndisponivel, MensagensIndisponiveis):
            raise
        except Exception:
            log.exception("   falha inesperada")
            self.fechar()  # conexão com o Chrome pode ter caído: recomeça na próxima
            return [Resultado("erro", FALHA_NO_RETORNO)] * len(trabalhos)

    def _entrar(self, t: Trabalho):
        if not self.atf.sessao_valida(t.login):
            self.atf.entrar(t.login, t.senha)

    def _rodada(self, trabalhos: list[Trabalho]) -> list[Resultado]:
        atf = self.atf
        t0 = trabalhos[0]
        self._entrar(t0)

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

        # 1) envia as consultas de XML (uma por empresa e tipo; Emitente OU Destinatário)
        html_antes = atf.atf.get("conferir_em_html", True)
        envios: dict[tuple[str, str], object] = {}
        for t in trabalhos:
            log.info("%s — %s", t.rotulo, ", ".join(arquivos.TIPOS.get(x, x) for x in t.tipos))
            for tipo in t.tipos:
                if tipo in TIPO_TELA and atf.bloqueada(t.ie):  # o login não tem acesso: pula o resto da empresa
                    envios[(t.ie, tipo)] = Envio(ie=t.ie, tipo=tipo, ok=False, resposta=sem_permissao(atf.bloqueada(t.ie)))
                    self._progresso(t, tipo, "erro", envios[(t.ie, tipo)].resposta)
                    continue
                if tipo in TIPO_TELA:
                    nome = arquivos.TIPOS.get(tipo, tipo)
                    self._progresso(t, tipo, "andamento", "consultando no ATF")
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
                    envio = envios[(t.ie, tipo)] = com_sessao(atf.solicitar, tipo, t.ie, t.inicio, t.fim, nome)
                    envio.notas_html = n
                    if atf.bloqueada(t.ie):
                        envio.ok, envio.resposta = False, sem_permissao(atf.bloqueada(t.ie))
                    if not envio.ok:
                        self._progresso(t, tipo, "erro", envio.resposta or "consulta não aceita")
                    elif envio.sem_notas:
                        self._progresso(t, tipo, "sem_movimento", "sem notas no período")
                    else:
                        self._progresso(t, tipo, "aguardando", "consulta enviada; o ATF entrega em Minhas Mensagens")

        # 1b) enquanto o ATF prepara os XML: faturas, extrato, omissão e certidão (o PDF vem na hora)
        emissoes: dict[tuple[str, str], object] = {}
        for t in trabalhos:
            for tipo in t.tipos:
                if tipo in SERVICOS and atf.bloqueada(t.ie):
                    e = emissoes[(t.ie, tipo)] = Emissao(ie=t.ie, tipo=tipo, ok=False, resposta=sem_permissao(atf.bloqueada(t.ie)))
                    self._progresso(t, tipo, **situacao_emissao(e))
                    continue
                if tipo in SERVICOS:
                    nome = arquivos.TIPOS.get(tipo, tipo)
                    extra = {}
                    if tipo == "mei":  # meses do ano que ainda faltam (cliente que chega sem acompanhamento)
                        extra["periodos_extra"] = tuple(arquivos.periodos_mei(
                            self._destino(t), t.nome, t.ie, t.codigo, t.inicio, self.cfg["mei"]["refazer_ano"]))
                    self._progresso(t, tipo, "andamento", "fazendo no ATF")
                    e = emissoes[(t.ie, tipo)] = com_sessao(atf.emitir, tipo, t.ie, t.inicio, t.fim, nome, **extra)
                    if e.arquivos:
                        arquivos.salvar_documentos(e.arquivos, self._destino(t), t.nome, t.ie, tipo,
                                                   f"{t.inicio:%Y-%m}", t.codigo)
                    if e.dados:  # Dossiê MEI: entradas e saídas, notas e cartão acumulados no ano
                        for mes, dados in sorted(e.dados.pop("outros_meses", {}).items()):
                            dados.setdefault("inicio_atividade", e.dados.get("inicio_atividade"))
                            arquivos.salvar_faturamento_mei(self._destino(t), t.nome, t.ie, mes, dados, t.codigo)
                        e.dados["resumo"] = arquivos.salvar_faturamento_mei(
                            self._destino(t), t.nome, t.ie, f"{t.inicio:%Y-%m}", e.dados, t.codigo)
                        if self.ao_mei is not None:
                            try:
                                self.ao_mei(t, e.dados["resumo"])
                            except Exception as erro:  # o arquivo já está salvo no PC: o painel recebe na próxima vez
                                log.warning("   faturamento MEI não enviado ao portal: %s", erro)
                    self._progresso(t, tipo, **situacao_emissao(e))

        # 2) recolhe as respostas em Minhas Mensagens. Antes, a última consulta ainda pode receber o "Nenhum registro
        # satisfaz a pesquisa" atrasado: sem notas o ATF não manda mensagem, e o robô ficaria esperando por ela.
        atf.esperar_respostas_atrasadas(atf.atf["segundos_resposta"])
        por_ie = {t.ie: t for t in trabalhos}
        for envio in envios.values():  # o HTML mostrou notas: um "Nenhum registro" atrasado não vale
            if envio.notas_html and envio.atrasada and envio.sem_notas:
                envio.sem_notas = False
                log.info("   %s IE %s: alerta atrasado ignorado (o HTML mostrou %d nota(s))", envio.tipo, envio.ie,
                         envio.notas_html)
        if html_antes:
            self._conferir_em_html(envios, por_ie, com_sessao)
        for (ie, tipo), envio in envios.items():
            if envio.ok and envio.sem_notas and ie in por_ie:
                self._progresso(por_ie[ie], tipo, "sem_movimento", "sem notas no período")
        esperadas: dict[str, int] = {}
        for (ie, tipo), envio in envios.items():
            if envio.ok and not envio.sem_notas:
                codigo = atf.atf["telas"][TIPO_TELA[tipo][0]]["funcao"]
                esperadas[codigo] = esperadas.get(codigo, 0) + 1
        alvos = [arquivos.Alvo(t.ie, t.cnpj, t.tipos) for t in trabalhos]

        periodo = (f"{t0.inicio:%d/%m/%Y}", f"{t0.fim:%d/%m/%Y}")

        def relevante(anexos: list, texto: str) -> bool:
            # "Período solicitado: 01/09/2026 a 30/09/2026": resposta de outra competência não conta
            # (CT-e: "Data emissão: 01/09/2026 à 30/09/2026")
            m = re.search(r"(?:per[ií]odo\s+solicitado|data\s+emiss[aã]o):?\s*(\d{2}/\d{2}/\d{4})\s*[aà]\s*(\d{2}/\d{2}/\d{4})",
                          texto, re.I)
            if m and (m.group(1), m.group(2)) != periodo:
                return False
            xmls = [x for nome, dados in anexos for x in arquivos.extrair(dados, nome)]
            if xmls:
                return bool(arquivos.distribuir(xmls, alvos)[0])
            return True  # sem anexo: "não existem dados para o período consultado"

        # as respostas chegam depois do clique em Consultar (hora do próprio ATF)
        horas = [e.hora for e in envios.values() if e.hora]
        desde = min(horas) if horas else datetime.now() - timedelta(minutes=1)
        recolha = Recolha()
        if esperadas:
            for tentativa in (1, 2):
                try:
                    recolha = atf.recolher(esperadas, desde, self.cfg["atf"]["minutos_espera_mensagens"], relevante,
                                           leituras=self.cfg["atf"]["leituras_mensagens"])
                    break
                except MensagensIndisponiveis as e:
                    if e.recolha is not None:  # salva o que já foi baixado antes de parar
                        self._salvar_recolha(trabalhos, alvos, e.recolha)
                    raise
                except SessaoExpirada:
                    atf.login_atual = ""
                    self._entrar(t0)
                    if tentativa == 2:
                        raise EtapaNaoConcluida("a sessão do ATF expirou duas vezes")

        # mensagem atrasada de uma rodada anterior (pendente) chega aqui: vai para a rodada dela
        self._entregar_atrasadas(recolha)

        # 3) distribui os XML pelo conteúdo e salva
        por_destino = self._salvar_recolha(trabalhos, alvos, recolha, salvar_empresas=False)
        completas = not recolha.tempo_esgotado
        resultados = [self._resultado(t, envios, por_destino, recolha, completas, emissoes, final=False)
                      for t in trabalhos]
        if any(r.pendente for r in resultados):
            log.info("   Minhas Mensagens: faltam %s depois de %d leitura(s); segue para as próximas tarefas e "
                     "volta às mensagens no final", {c: n - recolha.recebidas.get(c, 0) for c, n in esperadas.items()
                                                     if n > recolha.recebidas.get(c, 0)},
                     self.cfg["atf"]["leituras_mensagens"])
            recolha.ignorados, recolha.mensagens_ignoradas = [], []  # já salvos em _sem_empresa
            self.pendencias.append(Pendencia(trabalhos, t0.senha, envios, emissoes, esperadas, desde, relevante,
                                             alvos, recolha))
        return resultados

    def _entregar_atrasadas(self, recolha: Recolha, pendencias: list[Pendencia] | None = None):
        """Uma mensagem que não era desta rodada pode ser a que faltava numa rodada pendente (mesmo login):
        o anexo vai para ela, e não para _sem_empresa."""
        for codigo, anexos, texto in list(recolha.mensagens_ignoradas):
            for p in (self.pendencias if pendencias is None else pendencias):
                if p.faltam().get(codigo) and p.relevante(anexos, texto):
                    p.recolha.arquivos.extend(anexos)
                    p.recolha.recebidas[codigo] = p.recolha.recebidas.get(codigo, 0) + 1
                    for anexo in anexos:
                        if anexo in recolha.ignorados:
                            recolha.ignorados.remove(anexo)
                    recolha.mensagens_ignoradas.remove((codigo, anexos, texto))
                    log.info("   resposta atrasada de %s entregue à rodada anterior", p.trabalhos[0].rotulo)
                    break

    def repescar(self, ler: bool = True) -> tuple[list[tuple[list, list[Resultado]]], bool]:
        """Final da execução: lê Minhas Mensagens mais uma vez para cada rodada pendente. Devolve
        ([(trabalhos, resultados)], tudo_chegou). Se ainda faltar, o robô deve parar de vez.
        ler=False só fecha as pendências com o que já chegou (o robô já está parando)."""
        pendencias, self.pendencias = self.pendencias, []
        saida, tudo = [], True
        parou = "" if ler else "parando"
        for i, p in enumerate(pendencias):
            t0 = p.trabalhos[0]
            if p.faltam() and not parou:
                log.info("Última leitura de Minhas Mensagens para o login %s (faltam %s)", t0.login, p.faltam())
                try:
                    self._garantir_chrome(Diagnostico(self.cfg["pastas"]["diagnostico"], t0.login))
                    t0.senha = t0.senha or p.senha
                    self._entrar(t0)
                    nova = self.atf.recolher(p.faltam(), p.desde, self.cfg["atf"]["minutos_espera_mensagens"],
                                             p.relevante, leituras=1)
                    p.recolha.arquivos.extend(nova.arquivos)
                    for c, n in nova.recebidas.items():
                        p.recolha.recebidas[c] = p.recolha.recebidas.get(c, 0) + n
                    self._entregar_atrasadas(nova, pendencias[i + 1:])
                    p.recolha.ignorados = nova.ignorados
                except MensagensIndisponiveis as e:
                    parou = str(e)
                    if e.recolha is not None:
                        p.recolha.arquivos.extend(e.recolha.arquivos)
                except (SenhaInvalida, SiteForaDoAr, EtapaNaoConcluida, SessaoExpirada, ChromeIndisponivel) as e:
                    log.info("   não consegui ler as mensagens de novo: %s", e)
                except Exception:
                    log.exception("   falha inesperada na última leitura das mensagens")
            completa = not p.faltam()
            tudo = tudo and completa
            p.recolha.tempo_esgotado = not completa
            por_destino = self._salvar_recolha(p.trabalhos, p.alvos, p.recolha, salvar_empresas=False)
            saida.append((p.trabalhos, [self._resultado(t, p.envios, por_destino, p.recolha, completa, p.emissoes)
                                        for t in p.trabalhos]))
            p.senha = ""
        return saida, tudo

    def _destino(self, t: Trabalho) -> str:
        return t.destino or self.cfg["pastas"]["destino"]

    def _salvar_recolha(self, trabalhos: list[Trabalho], alvos, recolha: Recolha, salvar_empresas: bool = True):
        """Distribui os arquivos baixados pelo conteúdo, cada um INTEIRO (o ZIP continua ZIP). Nada se
        perde: arquivo de empresa fora da rodada vai para _sem_empresa e o que não é XML/ZIP vai para
        _nao_identificados."""
        # uma rodada é de um login só, e o login é de um escritório: a pasta é a dele
        destino = self._destino(trabalhos[0]) if trabalhos else self.cfg["pastas"]["destino"]
        por_destino, sem_empresa, brutos = arquivos.distribuir_arquivos(recolha.arquivos, alvos)
        if brutos:
            for caminho, (nome, dados) in zip(arquivos.salvar_nao_identificados(brutos, destino), brutos):
                log.warning("   ATENÇÃO: o arquivo baixado '%s' (%s, %d bytes) não é XML nem ZIP de XML; guardado em %s",
                            nome, arquivos.tipo_de_arquivo(dados), len(dados), caminho)
        sem_empresa = sem_empresa + list(recolha.ignorados)
        if sem_empresa:
            n = arquivos.salvar_sem_empresa(sem_empresa, destino)
            log.info("   %d arquivo(s) de empresas fora desta rodada salvos em %s/_sem_empresa", n, arquivos.PASTA_BAIXADOS)
        if salvar_empresas:
            for t in trabalhos:
                for tipo in t.tipos:
                    if por_destino.get((t.ie, tipo)):
                        arquivos.salvar_originais(por_destino[(t.ie, tipo)], self._destino(t), t.nome, t.ie, tipo,
                                                  f"{t.inicio:%Y-%m}", t.codigo)
        return por_destino

    def _resultado(self, t: Trabalho, envios, por_destino, recolha: Recolha, completas: bool,
                   emissoes: dict | None = None, final: bool = True) -> Resultado:
        detalhes: dict = {}
        sem_notas, faltando, falhas, partes = [], [], [], []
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
                    detalhes[tipo].update(arquivos=1, saidas=r["saidas"], entradas=r["entradas"], cartao=r["cartao"],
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
            envio = envios.get((t.ie, tipo))
            baixados = por_destino.get((t.ie, tipo), [])
            r = arquivos.salvar_originais(baixados, self._destino(t), t.nome, t.ie, tipo,
                                          f"{t.inicio:%Y-%m}", t.codigo) if baixados else None
            vazio = r is None
            # todas as respostas chegaram e nenhuma trouxe arquivo desta empresa/tipo: sem notas no período
            sem = vazio and envio.ok and (envio.sem_notas or completas)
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
                detalhes[tipo].update(situacao="erro", mensagem="o ATF não entregou em Minhas Mensagens")
            if r:
                total_notas += r["notas"]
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

        pasta = arquivos.pasta_empresa(self._destino(t), t.nome, t.ie, t.codigo).name
        if sem_notas:
            partes.append("sem notas em " + ", ".join(sem_notas))
        if faltando and not final:
            partes.append(f"{', '.join(faltando)}: aguardando o ATF (o robô lê as mensagens de novo no final)")
        elif faltando:
            partes.append(f"o ATF não entregou {', '.join(faltando)} em Minhas Mensagens "
                          f"({self.cfg['atf']['leituras_mensagens']} leituras e mais uma no final)")
        if falhas:
            partes.append("; ".join(falhas))
        msg = "; ".join(partes) + "."
        if any(d["arquivos"] or d["repetidos"] for d in detalhes.values()):
            status = "concluido"
        elif faltando or falhas:
            status = "erro"
        else:
            status = "sem_notas"
        return Resultado(status, msg[:1].upper() + msg[1:], total_notas, detalhes, pasta,
                         pendente=bool(faltando) and not final)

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


def sem_permissao(mensagem_atf: str) -> str:
    """Texto do erro quando o login do ATF não tem acesso à empresa (os outros serviços dela são pulados)."""
    return (f"o login do ATF não tem permissão sobre esta empresa ({mensagem_atf.rstrip('.')}). Confira se o cliente "
            "autorizou o contador no ATF, ou use o login certo na planilha; os outros serviços desta empresa foram pulados")


def situacao_emissao(e) -> dict:
    """Situação de um serviço feito na hora (faturas, extrato, omissão, certidão, cartão, MEI)."""
    if e.arquivos:
        return {"situacao": "concluido", "mensagem": f"{len(e.arquivos)} arquivo(s)"}
    if e.dados.get("resumo"):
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
        r = requests.request(metodo, f"{self.url}{caminho}", headers=cab, timeout=self.timeout, **kw)
        if r.status_code == 404 and caminho in (
            "/rest/v1/rpc/xml_nfse_reservar_lote", "/rest/v1/rpc/xml_atualizar_tarefa_reservada",
            "/rest/v1/rpc/xml_devolver_tarefa_reservada",
        ):
            raise ContratoPortalIndisponivel("Reserva da fila NFS-e indisponível. Confira o banco e a migração.")
        if r.status_code >= 400:
            raise RuntimeError(f"{metodo} {caminho} -> {r.status_code}: {r.text[:300]}")
        return r

    def pegar_lote(self, robo: str, login_aberto: str, maximo: int) -> list[dict]:
        """Tarefas liberadas de UM login (de preferência o que já está aberto no ATF)."""
        return self._r("POST", "/rest/v1/rpc/xml_pegar_lote",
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

    def atualizar_tarefa(self, tid: str, campos: dict):
        self._r("PATCH", f"/rest/v1/xml_tarefas?id=eq.{tid}", json=campos, headers={"Prefer": "return=minimal"})

    def atualizar_tarefa_reservada(self, tarefa: dict, campos: dict) -> bool:
        if not tarefa.get("tentativa_id"):
            raise ReservaTarefaPerdida("A fila não informou o identificador da tentativa.")
        resposta = self._r("POST", "/rest/v1/rpc/xml_atualizar_tarefa_reservada", json={
            "p_tarefa": tarefa["id"], "p_tentativa": tarefa["tentativa_id"], "p_campos": campos,
        })
        return resposta.json() is True

    def devolver_tarefa_reservada(self, tarefa: dict) -> bool:
        resposta = self._r("POST", "/rest/v1/rpc/xml_devolver_tarefa_reservada", json={
            "p_tarefa": tarefa["id"], "p_tentativa": tarefa["tentativa_id"],
        })
        return resposta.json() is True

    def registrar_mei(self, tarefa: str, meses: dict, inicio_atividade: str | None):
        """Dossiê MEI: grava o ano mês a mês no painel (a empresa e o escritório saem da tarefa)."""
        self._r("POST", "/rest/v1/rpc/xml_mei_registrar",
                json={"p_tarefa": tarefa, "p_meses": meses, "p_inicio_atividade": inicio_atividade})

    def registrar_mei_ie(self, ie: str, nome: str, meses: dict, inicio_atividade: str | None) -> int:
        """Histórico do Dossiê MEI salvo no PC: grava em todos os escritórios que têm essa IE cadastrada."""
        return self._r("POST", "/rest/v1/rpc/xml_mei_registrar_ie",
                       json={"p_ie": ie, "p_nome": nome, "p_meses": meses, "p_inicio_atividade": inicio_atividade}).json() or 0

    def avisar_mei(self, ie: str) -> dict:
        """Pede ao portal que confira os limites desse MEI e mande o alerta à equipe (sem esperar o dia seguinte)."""
        if not self.site:
            return {}
        r = requests.post(f"{self.site}/api/robo/alertas-mei", json={"ie": ie}, headers={"x-robo-chave": self._chave},
                          timeout=self.timeout)
        if r.status_code >= 400:
            raise RuntimeError(f"alertas MEI -> {r.status_code}: {r.text[:200]}")
        return r.json()

    def pegar_monitor(self, robo: str, maximo: int) -> list[dict]:
        """Monitor Fiscal: empresas cuja consulta diária da NF-e venceu, com o certificado A1 cifrado."""
        return self._r("POST", "/rest/v1/rpc/xml_nfe_pegar_monitor", json={"p_robo": robo, "p_max": maximo}).json() or []

    def devolver_monitor(self, mid: str):
        self._r("PATCH", f"/rest/v1/xml_nfe_monitor?id=eq.{mid}&status=eq.processando",
                json={"status": "fila", "iniciado_em": None, "robo": None}, headers={"Prefer": "return=minimal"})

    def concluir_monitor(self, mid: str, r: dict) -> int:
        return self._r("POST", "/rest/v1/rpc/xml_nfe_concluir", json={
            "p_id": mid, "p_ultimo_nsu": r.get("ultimo_nsu") or 0, "p_max_nsu": r.get("max_nsu") or 0,
            "p_notas": r.get("notas") or [], "p_status": r["status"], "p_mensagem": r.get("mensagem", "")[:500],
            "p_espera_minutos": r.get("espera_minutos") or 0}).json() or 0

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

    def sinal(self, robo: str, info: dict):
        self._r("POST", "/rest/v1/xml_robos", json={"id": robo, "ultimo_sinal": agora(), "versao": VERSAO, "info": info},
                headers={"Prefer": "resolution=merge-duplicates,return=minimal"})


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
        self.executor.ao_progresso = self._andamento
        self.executor.ao_mei = self._mei
        self.em_curso: dict[int, tuple[str, dict]] = {}  # trabalho -> (id da tarefa, detalhes por serviço)
        self.tarefas_atuais: list[dict] = []
        self.aguardando: dict[int, dict] = {}  # trabalho -> tarefa à espera da última leitura das mensagens
        self.ultimo_sinal = 0.0
        self.chrome_ok = True
        self.parar = False
        # filas de API (NFS-e e Monitor Fiscal): várias empresas ao mesmo tempo, em paralelo com o ATF
        self._trava = threading.Lock()
        self.em_paralelo: dict[tuple[str, str | None], dict] = {}  # (id, tentativa) -> NFS-e em andamento
        self.monitores_em_curso: dict[tuple[str, str | None], dict] = {}
        self.nfce_em_curso: dict[tuple[str, str | None], dict] = {}
        self._travas_empresa: dict[tuple, threading.Lock] = {}

    def enviar_historico_mei(self):
        """Manda ao painel o faturamento MEI que já está salvo neste PC (meses consultados antes do painel)."""
        historicos = arquivos.historicos_mei(self.cfg["pastas"]["destino"])
        if not historicos:
            return
        enviados = 0
        for h in historicos:
            try:
                n = self.portal.registrar_mei_ie(h["ie"], h["nome"], h["meses"], h["inicio_atividade"])
            except Exception as e:
                log.warning("Faturamento MEI de %s não enviado ao painel: %s", h["nome"] or h["ie"], e)
                continue
            if n:
                enviados += 1
            else:
                log.info("   %s (IE %s): IE sem cadastro no portal; o faturamento MEI fica só no PC",
                         h["nome"], planilha.formatar_ie(h["ie"]))
        log.info("Monitoramento MEI: %d de %d empresa(s) enviadas ao painel.", enviados, len(historicos))

    def rodar(self):
        log.info("Robô '%s' conectado a %s. XML em: %s", self.nome, self.portal.url, self.cfg["pastas"]["destino"])
        filas = self.cfg["portal"]["filas"]
        log.info("Filas deste robô: %s", ", ".join({"sefaz": "SEFAZ (ATF)", "nfse": "NFS-e (Portal Nacional)"}[f] for f in filas))
        if "sefaz" in filas:
            self.enviar_historico_mei()
        threading.Thread(target=self._batimento, name="sinal-de-vida", daemon=True).start()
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
        while not self.parar:
            if "sefaz" not in filas:
                time.sleep(p["intervalo_segundos"])
                continue
            try:
                self._sinal()
                lote = self.portal.pegar_lote(self.nome, self.executor.login_aberto, self.cfg["atf"]["empresas_por_rodada"])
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
                log.error("ERRO: %s O robô vai parar; as tarefas voltam para a fila.", e)
                for t in lote:
                    self.portal.atualizar_tarefa(t["id"], {"status": "pendente", "iniciado_em": None, "robo": None})
                self.tarefas_atuais = []
                self._repescar(ler=False)  # as que esperavam mensagens ficam com o que já chegou
                self.executor.fechar()
                sys.exit(f"ERRO: {e} Confira o ATF no Chrome e ligue o robô de novo.")
            except ChromeIndisponivel as e:
                self.chrome_ok = False
                log.error("%s — as tarefas voltam para a fila; nova tentativa em 60 s.", e)
                for t in lote:
                    self.portal.atualizar_tarefa(t["id"], {"status": "pendente", "iniciado_em": None, "robo": None})
                self._sinal(forcar=True)
                time.sleep(60)
            except Exception:
                log.exception("Erro inesperado no lote de %s", lote[0].get("login_atf"))
                for t in lote:
                    self._finalizar(t, Resultado("erro", FALHA_NO_RETORNO))
            self.tarefas_atuais = []

    def _batimento(self):
        """Sinal de vida ao portal a cada 30 s, também no meio de uma rodada: esperando o ATF entregar os XML em
        Minhas Mensagens, a rodada leva muitos minutos e o portal mostraria o robô como desligado."""
        falhou = False
        while not self.parar:
            try:
                self._sinal(forcar=True)
                if falhou:
                    log.info("Sinal de vida ao portal voltou.")
                falhou = False
            except Exception as e:
                if not falhou:
                    log.warning("Sinal de vida ao portal falhou (o robô continua trabalhando): %s", e)
                falhou = True
            for _ in range(30):
                if self.parar:
                    return
                time.sleep(1)

    def _sinal(self, forcar=False):
        if forcar or time.time() - self.ultimo_sinal > 30:
            retiradas = list(getattr(self, "em_paralelo", {}))  # cópia de uma vez (sob o GIL)
            paralelas = list(dict.fromkeys(tid for tid, _ in retiradas))
            self.portal.sinal(self.nome, {"chrome": self.chrome_ok,
                                          "tarefas": [t["id"] for t in list(self.tarefas_atuais)] + paralelas})
            self.ultimo_sinal = time.time()

    def processar(self, lote: list[dict]):
        login = lote[0]["login_atf"]
        log.info("Rodada do login %s: %d empresa(s)", login, len(lote))
        try:
            senha = cripto.decifrar(lote[0]["senha_cifrada"], self.privada)
        except cripto.SenhaIlegivel as e:
            for t in lote:
                self._finalizar(t, Resultado("senha_invalida", f"Senha não pôde ser lida: {e}"))
            return
        trabalhos = [Trabalho(ie=t["ie"], nome=t["nome"], login=login, senha=senha, tipos=t["tipos"],
                              inicio=date.fromisoformat(t["data_inicio"]), fim=date.fromisoformat(t["data_fim"]),
                              cnpj=t.get("cnpj") or "", codigo=t.get("codigo") or "",
                              destino=destino_da_tarefa(self.cfg, t)) for t in lote]
        del senha
        self.em_curso = {id(tr): (t["id"], {}) for tr, t in zip(trabalhos, lote)}
        # mesma competência na rodada (o banco pode juntar agendamentos diferentes do mesmo login)
        resultados = []
        for grupo in rodadas(trabalhos, len(trabalhos), chave=lambda t: f"{t.inicio}"):
            resultados.extend(zip(grupo, self.executor.executar_rodada(grupo)))
        por_ie_periodo = {(t.ie, t.inicio): (t, r) for t, r in resultados}
        for t in trabalhos:
            t.senha = ""
        self.chrome_ok = True
        for t in lote:
            trabalho, r = por_ie_periodo[(t["ie"], date.fromisoformat(t["data_inicio"]))]
            log.info("   %s -> %s: %s", t["nome"], r.status, r.mensagem)
            if r.pendente:  # fica "processando" até a última leitura das mensagens, no final da fila
                self.aguardando[id(trabalho)] = t
                self.portal.atualizar_tarefa(t["id"], {"mensagem": r.mensagem[:500], "detalhes": r.detalhes})
            else:
                self._finalizar(t, r)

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
                t["id"], contexto.documento, str(t["data_inicio"]), org_id=contexto.contexto_id)}
            r = executar_nfse(self.cfg, t, self.privada, confirmar_reserva=confirmar_reserva)
        except ArmazenamentoOcupado:
            if self.portal.devolver_tarefa_reservada(t):
                log.info("   NFS-e %s: pasta em uso; tarefa devolvida à fila.", t.get("nome"))
            return
        except ReservaTarefaPerdida:
            log.warning("   NFS-e %s: tentativa encerrada após perder a reserva.", t.get("nome"))
            return
        except ContratoPortalIndisponivel as erro:
            log.error("%s", erro)
            self.parar = True
            return
        except Exception:
            log.exception("Erro inesperado na NFS-e de %s", t["nome"])
            r = Resultado("erro", "Falha inesperada ao buscar as NFS-e. Agende de novo; se repetir, fale com a LotiVisse.")
        if not self._finalizar(t, r, reservada=True):
            log.warning("   NFS-e %s: resultado descartado após perder a reserva.", t.get("nome"))
            return
        log.info("   NFS-e %s -> %s: %s", t["nome"], r.status, r.mensagem)

        if r.detalhes.get("mei_nfse"):
            try:
                self.portal.avisar_mei(t["cnpj"])
            except Exception as e:
                log.warning("   alerta MEI/NFS-e não pedido ao portal: %s", e)

    def _um_monitor(self, m: dict):
        try:
            r = executar_monitor(self.cfg, m, self.privada)
        except Exception:
            log.exception("Erro inesperado no Monitor Fiscal de %s", m["nome"])
            r = {"status": "erro", "mensagem": "Falha inesperada na consulta; o robô tenta de novo em 1 hora.",
                 "ultimo_nsu": m.get("ultimo_nsu") or 0, "notas": [], "espera_minutos": 61}
        try:
            novas = self.portal.concluir_monitor(m["id"], r)
        except Exception as e:  # os arquivos já estão salvos; a próxima consulta continua do NSU antigo
            log.warning("   Monitor Fiscal de %s não gravado no portal: %s", m["nome"], e)
            novas = 0
        log.info("   Monitor Fiscal %s -> %s: %s%s", m["nome"], r["status"], r.get("mensagem", ""),
                 f" ({novas} nova(s))" if novas else "")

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
            r = executar_nfce(self.cfg, m, self.privada, confirmar_reserva=confirmar_reserva)
        except ReservaNfcePerdida:
            log.info("   Monitor NFC-e de %s perdeu a reserva.", m["nome"])
            return
        except Exception:
            log.exception("Erro inesperado no Monitor NFC-e de %s", m["nome"])
            r = {"status": "erro", "mensagem": "Falha inesperada na consulta; o robô tenta de novo em 1 hora.",
                 "series": [], "notas": [], "espera_minutos": 61}
        try:
            novas = self.portal.concluir_nfce(m, r)
        except Exception as e:
            log.warning("   Monitor NFC-e de %s não gravado no portal: %s", m["nome"], e)
            return
        if novas is None:
            log.info("   Monitor NFC-e de %s perdeu a reserva antes de concluir.", m["nome"])
            return
        log.info("   Monitor NFC-e %s -> %s: %s%s", m["nome"], r["status"], r.get("mensagem", ""),
                 f" ({novas} gravada(s) agora)" if novas else "")

    def processar_nfse(self, lote: list[dict]):
        """Uma a uma (modo de teste); no robô ligado, a fila da NFS-e roda em paralelo (_fila_paralela)."""
        for t in lote:
            if self.parar:
                break
            self._uma_nfse(t)

    def processar_monitor(self, lote: list[dict]):
        for m in lote:
            if self.parar:
                break
            self._um_monitor(m)

    def _repescar(self, ler: bool = True):
        """Fila vazia: lê Minhas Mensagens mais uma vez para as tarefas que esperavam XML. Se ainda faltar,
        finaliza com o que chegou e o robô para de vez."""
        repescados, tudo = self.executor.repescar(ler=ler)
        for trabalhos, rs in repescados:
            for trabalho, r in zip(trabalhos, rs):
                t = self.aguardando.pop(id(trabalho), None)
                if t is not None:
                    self._finalizar(t, r)
                    log.info("   %s -> %s: %s", t["nome"], r.status, r.mensagem)
        if ler and not tudo:
            log.error("ERRO: o ATF não entregou todos os XML em Minhas Mensagens, nem na última leitura. "
                      "O robô parou de vez; o que funcionou foi salvo.")
            self.executor.fechar()
            sys.exit("ERRO: o ATF não entregou todos os XML. Confira o ATF e ligue o robô de novo.")

    def _andamento(self, trabalho, tipo: str, situacao: str, mensagem: str):
        """Cada serviço de cada empresa aparece no portal assim que muda (na fila, fazendo, concluído...)."""
        tarefa = self.em_curso.get(id(trabalho))
        if tarefa is None:
            return
        tid, detalhes = tarefa
        detalhes[tipo] = {"situacao": situacao, "mensagem": mensagem[:200]}
        self.portal.atualizar_tarefa(tid, {"detalhes": detalhes})

    def _mei(self, trabalho, resumo: dict):
        tarefa = self.em_curso.get(id(trabalho))
        if tarefa is not None:
            self.portal.registrar_mei(tarefa[0], resumo.get("historico") or {}, resumo.get("inicio_atividade"))
            try:  # alerta de limite na hora (se falhar, sai no agendamento diário do portal)
                r = self.portal.avisar_mei(trabalho.ie)
                if r.get("enviados"):
                    log.info("   alerta MEI enviado à equipe (%d e-mail(s))", r["enviados"])
                for erro in r.get("erros") or []:
                    log.warning("   alerta MEI: %s", erro)
            except Exception as e:
                log.warning("   alerta MEI não pedido ao portal: %s", e)

    def _finalizar(self, t, r: Resultado, *, reservada=False):
        andamento = next((d for tid, d in list(self.em_curso.values()) if tid == t["id"]), {})
        detalhes = detalhes_finais(arquivos.expandir_tipos(t.get("tipos") or []), r, andamento)
        campos = {
            "status": r.status, "mensagem": r.mensagem[:500], "qtd_xml": r.qtd_xml,
            "detalhes": detalhes, "pasta": r.pasta,
        }
        if reservada:
            return self.portal.atualizar_tarefa_reservada(t, campos)
        self.portal.atualizar_tarefa(t["id"], {**campos, "concluido_em": agora()})

    def encerrar(self, *_):
        log.info("Encerrando...")
        self.parar = True
        with self._trava:
            paralelas = list(self.em_paralelo.values())
            monitores = list(self.monitores_em_curso.values())
        for t in list(self.tarefas_atuais) + list(self.aguardando.values()):  # retomada do ATF será integrada na etapa própria
            try:
                self.portal.atualizar_tarefa(t["id"], {"status": "pendente", "iniciado_em": None, "robo": None})
            except Exception:
                pass
        if paralelas:
            log.info("NFS-e em andamento preservadas para conferência: %s", ", ".join(t["id"] for t in paralelas))
        for m in monitores:  # a consulta interrompida sai de novo na próxima volta do robô
            try:
                self.portal.devolver_monitor(m["id"])
            except Exception:
                pass
        with self._trava:  # Monitor NFC-e: a consulta interrompida sai de novo na próxima volta do robô
            nfces = list(self.nfce_em_curso.values())
        for m in nfces:
            try:
                self.portal.devolver_nfce(m)
            except Exception:
                pass
        self.executor.fechar()
        sys.exit(0)


# ====================================================================== NFS-e (Portal Nacional)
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
            anteriores = nfse.meses_sem_busca(competencia, t.get("meses_consultados") or [])
            r = nfse.baixar_competencia(cliente, contexto, competencia, destino, **opcoes)
            # O cache contém emitidas mesmo se o usuário escolheu só salvar as recebidas.
            meses_mei.append(r.resumo_mei)
            # MEI (cadastrado como MEI na SEFAZ ou que emite NFS-e como MEI) que ainda não tinha o ano: os meses de
            # janeiro até a competência saem junto, somente onde ainda não há registro no banco
            if anteriores and not t.get("mei_bloqueado", False) and (t.get("mei") or r.detectado_mei):
                for mes in anteriores:
                    extra = nfse.baixar_competencia(cliente, contexto, mes, destino, atualizar=False,
                                                    **opcoes)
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
    if r.canceladas:
        partes.append(f"{r.canceladas} cancelada(s) fora")
    if meses_extra:
        partes.append(f"e mais {sum(n for _, n in meses_extra)} nota(s) dos meses anteriores do ano (MEI)")
    pasta = r.pasta.parent.relative_to(Path(destino).resolve()).as_posix() if r.pasta else ""
    return Resultado("concluido" if total else "sem_notas", "NFS-e: " + ", ".join(partes) if partes else "NFS-e: nada a baixar",
                     qtd_xml=total, detalhes=detalhes, pasta=pasta)


def executar_monitor(cfg: dict, m: dict, privada, sessao_falsa=None) -> dict:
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
                cadeia = nfe.cadeia_icp_brasil(Path(cfg["chaves"]["privada"]).parent)
                if cadeia:
                    ctx.load_verify_locations(str(cadeia))
            sessao = sessao_falsa or nfse.sessao_com_certificado(ctx)
            cliente = nfe.ClienteNfe(sessao, m["cnpj"], uf=str(opc.get("uf_autor", "25")), ambiente=str(opc.get("ambiente", "1")),
                                     assinador=nfe.assinador_do_pfx(pfx, senha), dormir=time.sleep)
            r = nfe.monitorar(cliente, int(m.get("ultimo_nsu") or 0), destino_da_tarefa(cfg, m), m["nome"], m.get("codigo") or "",
                              ciencia=bool(m.get("ciencia", True)), pendentes=m.get("pendentes") or [],
                              pdf=bool(opc.get("pdf", True)))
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
    return {"status": "ok", "mensagem": ", ".join(partes), "ultimo_nsu": r.ult_nsu, "max_nsu": r.max_nsu,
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


# ====================================================================== modo local
def rodar_local(cfg: dict, arquivo: str, inicio: date, fim: date):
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
                                          inicio=inicio, fim=fim, cnpj=emp.cnpj, codigo=emp.codigo)))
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
    log.info("Relatório: %s", salvar_relatorio(cfg, resultados, inicio))
    if parada:
        log.error("ERRO: %s O que já tinha sido baixado foi salvo; rode de novo mais tarde para o que faltou.", parada)
        sys.exit(1)


def salvar_relatorio(cfg, resultados, inicio: date) -> Path:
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
    pasta = Path(cfg["pastas"]["destino"]) / "_relatorios"
    pasta.mkdir(parents=True, exist_ok=True)
    destino = pasta / f"xml_{inicio:%Y-%m}_{datetime.now():%Y%m%d_%H%M%S}.xlsx"
    wb.save(destino)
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
    ap.add_argument("--criar-contexto-local", action="store_true", help="autoriza o identificador persistente do teste NFS-e")
    args = ap.parse_args()
    if args.criar_contexto_local and not args.nfse_teste:
        ap.error("--criar-contexto-local exige --nfse-teste nesta etapa")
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
        if args.nfse_teste:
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
        log.info("Arquivos do ATF: %s", Path(cfg["pastas"]["destino"]) / arquivos.PASTA_BAIXADOS)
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
            rodar_local(cfg, args.local, inicio, fim)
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
