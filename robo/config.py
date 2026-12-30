"""Configuração do robô de XML.

Os valores padrão ficam aqui. Para mudar algo, crie um `config.json` na pasta do robô
(use `config.exemplo.json` como modelo) contendo só as chaves que quer alterar.
O `config.json` fica fora do Git porque guarda credenciais.
"""
import copy
import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from armazenamento import (ArmazenamentoOcupado, gravar_json_atomico, normalizar_id_contexto, trava_exclusiva)

RAIZ = Path(__file__).resolve().parent
ARQUIVO_CONFIG = RAIZ / "config.json"


def pasta_documentos() -> Path:
    """A pasta Documentos de verdade deste computador. No Windows pergunta ao próprio sistema (com o
    OneDrive ligado ela fica em ...\\OneDrive\\Documentos); se não der, usa <usuário>\\Documents."""
    if os.name == "nt":
        try:
            import ctypes
            from ctypes import wintypes
            buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
            # CSIDL_PERSONAL = 5 (Documentos), SHGFP_TYPE_CURRENT = 0
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buf) == 0 and buf.value:
                return Path(buf.value)
        except Exception:
            pass
    documentos = Path.home() / "Documents"
    return documentos if documentos.is_dir() or not (Path.home() / "Documentos").is_dir() else Path.home() / "Documentos"


DESTINO_PADRAO = pasta_documentos() / "RPA XML LotiVisse"


def _pasta_gravavel(pasta: Path) -> bool:
    """Cria a pasta (se faltar) e testa a gravação de um arquivo."""
    try:
        pasta.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=pasta, prefix=".teste_gravacao-") as teste:
            teste.write(b"ok")
            teste.flush()
        return True
    except OSError:
        return False


def resolver_pastas(cfg: dict):
    pastas = cfg["pastas"]
    pedido = os.path.expandvars(os.path.expanduser(str(pastas.get("destino") or "").strip()))
    destino = Path(pedido) if pedido else DESTINO_PADRAO
    if "SEU-USUARIO" in pedido.upper() or not _pasta_gravavel(destino):
        raise ConfigInvalida(f"Escolha uma pasta de destino gravável: {destino}")
    destino = destino.resolve()
    pastas["destino"] = str(destino)
    diagnostico = os.path.expandvars(os.path.expanduser(str(pastas.get("diagnostico") or "").strip()))
    if not diagnostico or not _pasta_gravavel(Path(diagnostico)):
        diagnostico = str(destino / "_diagnostico")
    pastas["diagnostico"] = diagnostico
    return []

PADRAO = {
    "armazenamento": {"local_id": "", "local_nome": "Escritório local"},
    "chrome": {
        "porta": 9222,
        # Pasta onde o Chrome salva downloads (usada para achar o XML/ZIP baixado à mão)
        "pasta_downloads": str(Path.home() / "Downloads"),
        "fechar_abas": True,
    },
    "pastas": {
        # Onde os arquivos ficam. Vazio = pasta Documentos deste computador / RPA XML LotiVisse
        # ATF e NFS-e usam Arquivos por empresa v2/<contexto>/<origem>/<documento>/...
        "destino": "",
        # Verdadeiro só no robô que guarda os arquivos no próprio computador e não tem Google Drive: o pedido termina sem entrega.
        # Falso, sem a pasta do Drive configurada, o pedido espera (Spec 04).
        "so_neste_computador": False,
        # Gravador/fluxos ainda não integrados. No ATF, diagnóstico é sempre por contexto e execução.
        "diagnostico": "",
        # Compatibilidade do Monitor Fiscal nesta etapa. ATF e NFS-e usam sempre UUID do escritório.
        "por_escritorio": False,
        # Compatibilidade do Monitor. ATF/NFS-e reencontram meses existentes; novos usam MMAAAA.
        "formato_competencia": "MMAAAA",
        # PDF das notas baixadas do ATF, gerado do XML, em <tipo>/PDF/: NF-e (DANFE) reunida em PDFs de até 50 notas,
        # CT-e (DACTE) um por nota; NFC-e do ATF não ganha PDF
        "pdf_das_notas": True,
    },
    "chaves": {
        # Chave privada que abre as senhas do ATF cifradas pelo portal (gerada com --gerar-chaves)
        "privada": str(RAIZ / "chaves" / "robo_privada.pem"),
    },
    "atf": {
        "url_login": "https://www4.sefaz.pb.gov.br/atf/",
        # Telas de consulta: caminho no menu, código da função (campo "Função" do topo) e título
        "telas": {
            "nfe": {
                "menu": ["NF-e", "Consulta NF-e por Emitentes/Destinatários"],
                "funcao": "FIS_1322",
                "pagina": "FISf_ConsultarNFeXml2.do",
                "pronta": 'input[name="edtDtInicial"]',  # a tela só está pronta com este campo
                "titulo": "Consulta NF-e por Emitentes/Destinat",
                "rotulos_data": ["Data de Emissão"],
            },
            "nfce": {
                "menu": ["NFC-e", "Consulta por Emitente"],
                "funcao": "FIS_1484",
                "pagina": "",
                "titulo": "Consulta Genérica da NFC-e",
                "rotulos_data": ["Data Emissão Inicial", "Data Emissão Final"],
            },
            "cte": {  # Consulta Genérica de CT-e (gravação de 20/10/2026): IE no bloco Destinatário
                "funcao": "FIS_1192",
                "pagina": "FISf_ConsultarCTeGenerica.do",
                "endereco": "fis/FISf_ConsultarCTeGenerica.do?limparSessao=true",
                "pronta": 'input[name="edtDtInicial"]',
                "titulo": "Consulta Genérica de Conhecimentos de Transporte",
                "rotulos_data": ["Data Inicial", "Data Final"],
            },
            # Serviços que o ATF responde na hora com um PDF (gravações de 18/10/2026). Abertos pelo
            # campo "Função" do topo (como na gravação) ou, se não der, pelo endereço direto no quadro de conteúdo.
            "faturas": {  # Emissão de DAR > Lançamentos Espontâneos
                "menu": ["Emissão de DAR", "Lançamentos Espontâneos"],
                "funcao": "ARR_278",
                "pagina": "ARRf_LancamentoEmitirDarContribuinte",
                "endereco": "arr/ARRf_LancamentoEmitirDarContribuinte.do?limparSessao=true",
                "pronta": 'input[name="btnSubmeter"], input[name="btnEmitir"]',
                "titulo": "Emitir DAR/FC/PIX",
                "componente": "cmpContribuinte",
                "enviar": 'input[name="btnSubmeter"]',
            },
            "extrato": {  # Extratos de Pagamento por Contribuinte
                "funcao": "ARR_087",
                "pagina": "ARRf_ConsultarExtrPgtoCont.do",
                "endereco": "arr/ARRf_ConsultarExtrPgtoCont.do?limparSessao=true",
                "pronta": 'input[name="edtDataInicial"]',
                "titulo": "Extratos de Pagamento por Contribuinte",
                "componente": "cmpContribuinte",
                "enviar": 'input[name="Submit"]',
            },
            "omissao": {  # Consultar Omissos/Inadimplentes (Consultar = o PDF completo)
                "funcao": "COB_187",
                "pagina": "COBf_OmiGeralConsGenericaContribuinte.do",
                "endereco": "cob/COBf_OmiGeralConsGenericaContribuinte.do?limparSessao=true",
                "pronta": 'input[name="btnConsultar"]',
                "titulo": "Consulta de Omissos/Inadimplentes",
                "componente": "cmpHumanoInst",
                "enviar": 'input[name="btnConsultar"]',
            },
            "certidao": {  # Emitir Certidão de Débito
                "funcao": "DIA_061",
                "pagina": "DIAf_EmitirCertidaoDebitoIntranet.do",
                "endereco": "dia/DIAf_EmitirCertidaoDebitoIntranet.do?limparSessao=true",
                "pronta": 'input[name="btnEmitirCertidao"]',
                "titulo": "Emitir Certidão de Débito",
                "componente": "Contribuinte",
                "enviar": 'input[name="btnEmitirCertidao"]',
            },
            "cartao": {  # Dossiê do Contribuinte > Docs fiscais > "Cartão" (abre a janela das administradoras)
                "funcao": "DEC_381",
                "pagina": "DECf_DossierContribuinte.do",
                "endereco": "dec/DECf_DossierContribuinte.do?limparSessao=true",
                "pronta": 'input[name="edtnrInscrEstadual"]',
                "titulo": "Dossiê",
            },
            "mei": {  # Dossiê MEI: a mesma tela do cartão (Docs fiscais: entradas e saídas do mês)
                "funcao": "DEC_381",
                "pagina": "DECf_DossierContribuinte.do",
                "endereco": "dec/DECf_DossierContribuinte.do?limparSessao=true",
                "pronta": 'input[name="edtnrInscrEstadual"]',
                "titulo": "Dossiê",
            },
            # onde o ATF entrega os XML (sino do topo)
            "mensagens": {
                "funcao": "SEG_064",
                "pagina": "SEGf_MinhasMensagens.do",
                "pronta": 'a[href*="abrirFilhas"], button[name="btnAtualizarMensagens"], button[name="btnVoltar"]',
                "titulo": "Minhas Mensagens",
                "botao": ['[title*="Mensage" i]', '[aria-label*="Mensage" i]', '[title*="Notifica" i]',
                          '[aria-label*="Notifica" i]', 'button:has(.bi-bell)', 'a:has(.bi-bell)',
                          'button:has(.fa-bell)', 'a:has(.fa-bell)'],
            },
        },
        # Seletores CSS fixos da tela de login, caso a detecção automática não acerte. Vazio = automático.
        "seletores": {
            "login": "",
            "senha": "",
            "entrar": "",
        },
        "tentar_automatico": True,
        "segundos_login": 60,
        # Depois de clicar em Consultar: quanto esperar a resposta na tela (sem resposta = segue)
        "segundos_resposta": 25,
        # Antes de pedir o XML, o robô consulta em HTML (responde na hora) e lê o "(N) registro(s) encontrado(s)":
        # 0 = sem movimento, e o XML nem é pedido. Também confere em HTML a consulta em XML que ficou sem resposta.
        "conferir_em_html": True,
        # Gravação do passo a passo: um print da tela do ATF a cada passo, em <diagnóstico>/passos (últimos dias)
        "gravar_passos": False,
        "dias_passos": 3,
        # Quanto esperar o ATF entregar os XML em Minhas Mensagens, e de quanto em quanto olhar
        "minutos_espera_mensagens": 30,
        # Quantas vezes a caixa é lida em cada rodada. O que não chegou fica pendente: o robô segue para as
        # próximas empresas e, no final, lê a caixa mais uma vez; se ainda faltar, para e salva o que funcionou.
        "leituras_mensagens": 3,
        # O ATF só deixa consultar a caixa de mensagens de 1 em 1 minuto
        "segundos_entre_verificacoes": 65,
        # O ATF às vezes é lento: quanto esperar uma tela carregar depois de um clique
        "segundos_carregar": 20,
        # Minhas Mensagens não abriu: espera e tenta de novo; depois de N tentativas o robô para
        "tentativas_mensagens": 3,
        "segundos_nova_tentativa_mensagens": 30,
        # Faturas, extrato, omissão e certidão: quanto esperar o PDF depois do clique final
        "segundos_documento": 90,
        # Empresas por rodada (um login): envia todas as consultas e depois recolhe as mensagens
        "empresas_por_rodada": 15,
        # Tempo que o modo assistido espera você concluir no Chrome.
        "segundos_assistido": 300,
        # O ATF encerra a sessão com 15 min sem uso: depois disso o robô entra de novo.
        "minutos_sessao": 12,
    },
    "monitor_nfe": {
        # UF de quem consulta (cUFAutor; 25 = Paraíba) e ambiente (1 = produção, 2 = homologação)
        "uf_autor": "25",
        "ambiente": "1",
        "pdf": True,
    },
    "monitor_nfce": {
        # Monitor Fiscal · NFC-e: ambiente (1 = produção, 2 = homologação) e o ritmo das consultas à SVRS
        "ambiente": "1",
        "intervalo": 2.0,             # segundos entre uma consulta e outra
        "limite_consultas": 150,      # por empresa e por rodada; a próxima rodada continua de onde parou
        "historico": 300,             # na primeira vez, quantos números olhar para trás da nota de referência
        "tolerancia": 5,              # números seguidos sem nota antes de parar de procurar para a frente
        "documentos_por_rodada": 30,  # DANFE da consulta pública (captcha) por empresa e por rodada
        # chave da API do 2Captcha, para o captcha numérico da consulta pública (sem ela, só chaves e situação)
        "doiscaptcha_chave": "",
    },
    "monitor_nfe_emitidas": {
        # Monitor Fiscal · NF-e (55) emitidas: numeração das séries na SVRS NF-e e XML pela chave na API do Meu Danfe
        # (sem a API Key, tenta a consulta completa do Portal DF-e da SVRS com o A1). Veja NFE_EMITIDAS.md.
        "ambiente": "1",
        "intervalo": 2.0,             # segundos entre uma consulta e outra
        "limite_consultas": 150,      # por empresa e por rodada; a próxima rodada continua de onde parou
        "historico": 100,             # na primeira vez, quantos números olhar para trás da nota de referência
        "tolerancia": 5,              # números seguidos sem nota antes de parar de procurar para a frente
        "xml_por_rodada": 30,         # XML baixados por empresa e por rodada
        "baixar_xml": True,           # False = só chaves, situação e protocolo
        "pdf": True,                  # DANFE gerado do XML
        # API Key do Meu Danfe (Área do Cliente > API / Integração). R$ 0,03 na primeira busca de cada chave.
        # Também pode vir da variável de ambiente MEUDANFE_API_KEY, que vale mais que esta.
        "meudanfe_chave": "",
        "intervalo_meudanfe": 2.0,    # segundos entre os pedidos da mesma chave (o Meu Danfe exige no mínimo 1)
    },
    "mei": {
        # Dossiê MEI: na competência, o robô busca também os meses do ano que ainda não estão no
        # acompanhamento (de janeiro em diante). True = busca todos de novo (o mesmo que --mei-ano).
        "refazer_ano": False,
    },
    "portal": {
        # Robô do portal LotiVisse XML. Veja web/IMPLANTACAO.md.
        "supabase_url": "",
        "chave_service_role": "",
        "nome_robo": "",
        "intervalo_segundos": 10,
        # Sem ninguém olhando o Chrome: quanto o modo assistido espera antes de desistir.
        "segundos_assistido": 120,
        # Filas que este robô atende: "sefaz" (ATF, usa o Chrome) e "nfse" (Portal Nacional, só a API).
        # Com dois robôs, dá para dividir: ex. o do computador com ["sefaz"] e o da VPS com ["nfse"].
        "filas": ["sefaz", "nfse"],
        # Monitor Fiscal: consulta todo dia o Ambiente Nacional da NF-e (notas destinadas) das empresas monitoradas
        "monitor_nfe": True,
        # Quantas empresas ao mesmo tempo nas filas de API (NFS-e e Monitor Fiscal), em paralelo com o ATF
        "paralelo_nfse": 4,
        "paralelo_monitor": 4,
        # Monitor Fiscal · NFC-e: notas emitidas pela numeração das séries (SVRS) e DANFE da consulta pública
        "monitor_nfce": True,
        "paralelo_nfce": 2,
        # Monitor Fiscal · NF-e (55) emitidas (saída). Ligue depois de rodar a migração 20261206120000 no Supabase.
        "monitor_nfe_emitidas": False,
        "paralelo_nfe_emitidas": 2,
        # Endereço do portal: o robô avisa quando grava o Dossiê MEI, e a equipe recebe o alerta de limite na hora
        "site": "https://xml.lotivisse.com.br",
    },
}


def _mesclar(base: dict, extra: dict) -> dict:
    for chave, valor in extra.items():
        if chave.startswith("_"):
            continue  # chaves de comentário
        if isinstance(valor, dict) and isinstance(base.get(chave), dict):
            _mesclar(base[chave], valor)
        else:
            base[chave] = valor
    return base


class ConfigInvalida(Exception):
    pass


FILAS = ("sefaz", "nfse")


def carregar_contexto_local(*, confirmar_criacao: bool = False) -> tuple[str, str]:
    """Retorna o identificador persistente e o nome do contexto local."""
    arquivo = ARQUIVO_CONFIG
    try:
        with trava_exclusiva(arquivo.with_suffix(".local-id.lock")):
            if arquivo.is_symlink():
                raise ConfigInvalida("O config.json do modo local deve ser um arquivo regular.")
            try:
                dados = json.loads(arquivo.read_text(encoding="utf-8-sig"))
            except FileNotFoundError:
                dados = {}
            if not isinstance(dados, dict):
                raise ConfigInvalida("O config.json deve conter um objeto JSON.")
            armazenamento = dados.setdefault("armazenamento", {})
            if not isinstance(armazenamento, dict):
                raise ConfigInvalida("A configuração armazenamento deve conter um objeto JSON.")
            nome = armazenamento.get("local_nome", PADRAO["armazenamento"]["local_nome"])
            if not isinstance(nome, str) or not nome.strip():
                raise ConfigInvalida("armazenamento.local_nome deve ser um texto não vazio.")

            identificador = armazenamento.get("local_id", "")
            if identificador != "":
                return normalizar_id_contexto(identificador), nome
            if confirmar_criacao is not True:
                raise ConfigInvalida("Confirme a criação de armazenamento.local_id no config.json com --criar-contexto-local.")
            identificador = str(uuid4())
            armazenamento.update(local_id=identificador, local_nome=nome)
            gravar_json_atomico(arquivo, dados)
            return identificador, nome
    except (OSError, ValueError, ArmazenamentoOcupado) as erro:
        raise ConfigInvalida(f"Não foi possível preparar o contexto local em {arquivo}: {erro}") from erro


def carregar(*, preparar_pastas: bool = True) -> dict:
    cfg = copy.deepcopy(PADRAO)
    if ARQUIVO_CONFIG.exists():
        # utf-8-sig: aceita o arquivo salvo pelo Bloco de Notas (que grava um BOM no início)
        with open(ARQUIVO_CONFIG, encoding="utf-8-sig") as f:
            try:
                dados = json.load(f)
            except json.JSONDecodeError as e:
                raise ConfigInvalida(
                    f"O arquivo config.json tem um erro na linha {e.lineno}, coluna {e.colno}: {e.msg}.\n\n"
                    "Confira aspas, vírgulas e chaves { }. Arquivo: " + str(ARQUIVO_CONFIG)
                ) from e
        if not isinstance(dados, dict):
            raise ConfigInvalida("O config.json precisa conter um objeto JSON.")
        _mesclar(cfg, dados)

    cfg["_avisos"] = resolver_pastas(cfg) if preparar_pastas else []
    portal = cfg["portal"]
    portal["supabase_url"] = os.environ.get("SUPABASE_URL", portal["supabase_url"])
    portal["chave_service_role"] = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", portal["chave_service_role"])
    portal["chave_service_role"] = str(portal["chave_service_role"]).strip()
    if re.search(r"\s", portal["chave_service_role"]):  # a biblioteca recusaria, com a chave no texto do erro
        raise ConfigInvalida('"portal" > "chave_service_role" tem espaço ou quebra de linha no meio. Copie a chave de novo.')
    filas = [str(f).strip().lower() for f in (portal.get("filas") or [])]
    erradas = [f for f in filas if f not in FILAS]
    if erradas or not filas:
        raise ConfigInvalida(f'"portal" > "filas" no config.json aceita {", ".join(FILAS)} (veio: {portal.get("filas")}).')
    portal["filas"] = filas
    formato = str(cfg["pastas"].get("formato_competencia") or "MMAAAA").strip().upper()
    if formato not in ("MMAAAA", "AAAA-MM"):
        raise ConfigInvalida(f'"pastas" > "formato_competencia" no config.json aceita MMAAAA ou AAAA-MM (veio: {formato}).')
    cfg["pastas"]["formato_competencia"] = formato
    if not isinstance(cfg["pastas"].get("so_neste_computador"), bool):
        raise ConfigInvalida('"pastas" > "so_neste_computador" no config.json aceita true ou false, sem aspas.')
    return cfg
