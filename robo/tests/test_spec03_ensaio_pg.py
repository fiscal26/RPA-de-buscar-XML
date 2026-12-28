"""Spec 03, passo 6: ensaio completo de um escritório de teste, da entrega antiga à pasta nova. O robô, o banco (PostgreSQL real, com
as permissões do Supabase) e a rotina do Drive (linhas de servidor/drive.sh) são os do produto. São fictícios o que o ATF responde, o
Drive da pasta nova e os dados. O manifesto de cada etapa é escrito à mão e conferido sem o código do produto."""
from __future__ import annotations

import copy
import gzip
import hashlib
import io
import itertools
import json
import os
import re
import shutil
import tempfile
import time
import zipfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest
from pypdf import PdfReader

import atf_pb
import config
import entrega_drive
import robo_xml
import selecao
import test_spec01_s6_c
from armazenamento import ContextoArmazenamento, abrir_empresa, criar_subpasta_validada, pasta_da_competencia
from atf_pb import TIPO_TELA, Emissao
from drive_de_mentira import DriveDeMentira
from observar_entregas import observar
from publicador_pasta import PublicadorPasta
from test_atf_contexto import CaixaSimulada, CapturaSimulada
from test_spec01_s6_c import _Banco, _casa, _rodar, precisa
from test_spec02_entrega_e2e_pg import SCHEMA, Intermediario, _psql, pg  # noqa: F401
from test_spec02_entrega_e2e_pg import pytestmark as com_pg
from util import cte as cte_sem_dados
from util import evento, evento_cte, nfe
from xml_completo import cte

pytestmark = [com_pg, precisa]
A, B = "00000000-0000-4000-8000-0000000000a1", "00000000-0000-4000-8000-0000000000b2"
ESCRITORIO, VIZINHO, LOTIVISSE = (f"00000000-0000-4000-8000-0000000000{n}" for n in ("e1", "e2", "e3"))
IE, CNPJ, OUTRO = "160100003", "11222333000181", "99888777000166"  # os dois escritórios têm a mesma empresa, com o mesmo código
SERVICOS = ["nfe_saida", "nfe_entrada", "nfce", "cte", "faturas", "extrato", "omissao", "certidao", "cartao", "mei"]
PORTAL = "pasta/Arquivos por empresa v2/portal"
ANTIGA, NOVA = "A/sefaz_pb/ie_160100003--0007-Padaria", "A/Empresas/0007-Padaria do Zé"
SUSPENDER, LIBERAR = (f"update organizacoes set ativo={v} where id='{A}'" for v in ("false", "true"))
VER_CONFERENCIA = "select xml_pasta_escolher_versao(pasta_id, competencia, item, '{}', array(select v->>'versao' from jsonb_array_elements(versoes) v), coalesce(vale, '')) from xml_conferencias_portal()"


# ------------------------------------------------------------------------------------------------ o que o ATF responde
class Caixa(CaixaSimulada):
    """`respostas`: serviço -> anexos (vazio: sem movimento), ou os dados do Dossiê MEI. Quem lê a caixa e decide é o robô."""

    def __init__(self, cfg, respostas, ao_consultar):
        super().__init__(cfg)
        self.respostas, self.ao_consultar = respostas, ao_consultar

    def limpar_cache_dossie(self):
        pass

    def solicitar(self, tipo, ie, *a, registrar_envio=None):
        envio = super().solicitar(tipo, ie, *a, registrar_envio=registrar_envio)
        anexos = [(f"{n}.anexo", d) for n, d in enumerate(self.respostas[tipo])]
        sem = f"Inscrição Estadual {TIPO_TELA[tipo][1]}: {ie}. Nenhum registro satisfaz a pesquisa."
        self.publicar(tipo, anexos, texto="Tarefa executada." if anexos else sem)
        self.mensagens[-1]["codigo"] = self.atf["telas"][TIPO_TELA[tipo][0]]["funcao"]
        return envio

    def emitir(self, tipo, ie, *a, **k):
        r = self.respostas[tipo]
        return Emissao(ie, tipo, dados=r) if isinstance(r, dict) else Emissao(ie, tipo, [("documento", d) for d in r])


_respostas = itertools.count()


def zipar(*xmls):
    """Como o ATF: cada resposta é um ZIP novo, com outra data interna, ainda que as notas sejam as mesmas."""
    saida, minuto = io.BytesIO(), next(_respostas)
    with zipfile.ZipFile(saida, "w") as z:
        for n, x in enumerate(xmls):
            z.writestr(zipfile.ZipInfo(f"{n}.xml", (2026, 12, 1, minuto // 60 % 24, minuto % 60, 0)), x)
    return saida.getvalue()


def saida(n, mes, valor=100.0):
    return nfe(CNPJ, OUTRO, n, data=f"{mes}-05", ie_emit=IE, valor=valor)


def entrada(n, mes):
    return nfe(OUTRO, CNPJ, n, data=f"{mes}-05", ie_dest=IE)


def frete(n, valor=b"80.00"):
    """CT-e completo de 2026-11, com a empresa como remetente."""
    return cte(n).replace(OUTRO.encode(), CNPJ.encode()).replace(b"160123453", IE.encode()).replace(b"80.00", valor)


# ------------------------------------------------------------------------------------------------ leitura sem o código do produto
def ler(dados: bytes) -> list[str]:
    """Nota: "número=valor". Aviso: título e números das notas. O resto: o próprio texto."""
    if dados[:2] == b"\x1f\x8b":
        return ler(gzip.decompress(dados))
    if dados[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(dados)) as z:
                if "xl/workbook.xml" in z.namelist():
                    return ["planilha com 100" if any(b"<v>100</v>" in z.read(n) for n in z.namelist()) else "planilha"]
                return sorted(x for n in z.namelist() for x in ler(z.read(n)))
        except zipfile.BadZipFile:
            return ["não abre"]
    if m := re.search(rb"<ch(?:NFe|CTe)>\d{25}(\d{9})\d+</ch(?:NFe|CTe)><dhEvento>.*<tpEvento>110111<", dados, re.S):
        return [f"cancelamento da {int(m[1])}"]
    if m := re.search(rb"<n[NC][FT]>(\d+)<.*<v(?:NF|TPrest)>([\d.]+)<", dados, re.S):
        return [f"{m[1].decode()}={m[2].decode()}"]
    if dados[:4] == b"%PDF" and len(dados) > 2000:  # gerado pelo robô: de qual CT-e e com qual valor
        texto = re.sub(r"\s", "", "".join(p.extract_text() for p in PdfReader(io.BytesIO(dados)).pages))
        [n] = {int(c) for c in re.findall(r"25\d{4}\d{14}57\d{3}(\d{9})\d{10}", texto)}
        return [f"PDF do CT-e {n}: " + " ".join(v for v in ("80,00", "90,00") if v in texto)]
    texto = dados.decode("utf-8", "replace").lstrip("\ufeff")
    if texto.startswith("Aviso do Sistema — XMLs divergentes"):
        return [f"aviso antigo: {' '.join(str(int(c)) for c in re.findall(r'chave [0-9]{25}([0-9]{9})', texto))}"]
    if texto.startswith("AVISO DO SISTEMA"):
        blocos = [b.strip().splitlines() for b in texto.split("\n\n")[2:]]
        return [f"{b[0]}: " + ", ".join(re.sub(r"chave \d{25}(\d{9})\d+", lambda m: str(int(m[1])), x[2:]) for x in b if x.startswith("- "))
                + (" (nenhuma na pasta)" if "Nenhuma das versões" in b[1] else "") for b in blocos]
    return [texto]


class Ensaio:
    def __init__(self, sock, banco, base):
        self.sock, self.banco, self.raiz, self.antiga = sock, banco, base / "arquivos", base / "drive" / "pasta"
        self.nova = DriveDeMentira()
        self.nova.pastas(f"{PORTAL}/org_{A}--Contábil")  # a pasta do escritório já existe e está compartilhada
        self.inter, self.https = Intermediario(sock, banco, "service_role"), _Banco(base, [])
        self.casa, self.relogio, self.sinais = _casa(base, self.https.porta), 0.0, 0
        self.religar_robo()

    # -------------------------------------------------------------------------------- quem fala com o banco
    def lab(self, sql):
        """Quem opera o teste: leitura, e o que a LotiVisse faz à mão no banco (rota e suspensão)."""
        return _psql(self.sock, self.banco, sql)

    def como(self, usuario, sql):
        return _psql(self.sock, self.banco, f"set role authenticated; set \"request.jwt.claim.sub\" = '{usuario}'; {sql}")

    def rota(self, valor):
        self.lab(f"update organizacoes set drive_rotas={'null' if valor is None else repr(json.dumps({'sefaz_pb': valor}))} where id='{A}'")

    def tarefa(self, t):
        return json.loads(self.lab(f"select row_to_json(t)::text from xml_tarefas t where id='{t}'"))

    def fim(self, t):
        return self.tarefa(t)["status"]

    # -------------------------------------------------------------------------------- o robô e a rotina do Drive
    def religar_robo(self):
        """Processo novo: só sabe o que está no disco e no banco."""
        cfg = copy.deepcopy(config.PADRAO)
        cfg["pastas"]["destino"] = str(self.raiz)
        cfg["atf"].update(conferir_em_html=False, leituras_mensagens=1)
        cfg["portal"].update(supabase_url=self.inter.url, chave_service_role="sb_ficticia", site="", nome_robo="r1")
        self.robo = robo_xml.Robo(cfg)
        self.robo.entrega_drive.pasta = PublicadorPasta(self.raiz, "gdrive:pasta", self.nova, self.robo.portal)

    def pedir(self, org, mes, ao_consultar=None, **respostas):
        """O pedido como o portal faz, já confirmando a nova captura, e a coleta como o robô faz."""
        tipos = list(dict.fromkeys("cte" if s.startswith("cte") else s for s in respostas))
        _psql(self.sock, self.banco, f"""set role service_role; select xml_agendar_pedido('{org}','{ESCRITORIO if org == A else VIZINHO}',
          '{mes}-01','{mes}-01',now(),'sefaz','Pedido',(select jsonb_build_array(jsonb_build_object('id',id,'tipos',array{tipos}))
          from xml_empresas where org_id='{org}'),null,true)""")
        self.religar_robo()
        [t] = self.robo.portal.pegar_lote("r1", "", 4)
        assert t["org_id"] == org
        caixa = Caixa(self.robo.cfg, respostas, ao_consultar)
        self.robo.executor._garantir_chrome = lambda diag: setattr(self.robo.executor, "atf", caixa)
        self.robo.tarefas_atuais = [t]
        self.robo.processar([t])
        return t["id"]

    def entregar(self, religar=True):
        if religar:
            self.religar_robo()
        p = self.robo.portal
        self.robo.entrega_drive.processar(p.atualizar_tarefa_reservada, motivo=p.motivo_recusa, banco=p)

    def ciclo(self, cedo=False):
        """Um ciclo do timer. `cedo`: o que o robô acabou de gravar tem menos de dois minutos."""
        self.https.linhas[:] = json.loads(self.lab("select json_agg(json_build_object('id',id,'ativo',ativo,'drive_rotas',drive_rotas)) from organizacoes"))
        antes = time.time() - 600
        for a in [] if cedo else self.raiz.rglob("*"):
            if a.is_file() and "_diagnostico" not in a.parts:
                os.utime(a, (antes, antes))
        passos = _rodar(self.raiz, self.antiga, self.casa, self.https.cert)
        assert all(codigo == 0 for _, codigo, _ in passos), passos

    # -------------------------------------------------------------------------------- conferência
    def _sinal(self, org, origem):
        """Um arquivo novo que só a cópia periódica leva: ela está viva para o vizinho e para a outra origem."""
        chave = ("ie", IE) if origem == "sefaz_pb" else ("cnpj", CNPJ)
        with abrir_empresa(self.raiz, ContextoArmazenamento("portal", org, origem, *chave, "Padaria", "0007", "Contábil" if org == A else "Vizinho")) as empresa:
            arquivo = criar_subpasta_validada(pasta_da_competencia(empresa, "2026-01"), "sinal") / f"sinal {self.sinais}.txt"
        arquivo.write_text(f"{origem} {self.sinais}")

    def _pastas(self) -> dict[str, list[list[str]]]:
        tudo: dict[str, list[bytes]] = {f"pasta/{p.relative_to(self.antiga).as_posix()}": [p.read_bytes()] for p in self.antiga.rglob("*") if p.is_file()}
        for caminho, copias in self.nova.arvore().items():
            tudo.setdefault(caminho, []).extend(copias)
        curto = lambda c: c.removeprefix(f"{PORTAL}/").replace(f"org_{A}--Contábil/", "A/").replace(f"org_{B}--Vizinho/", "B/")  # noqa: E731
        return {curto(c): [ler(d) for d in copias] for c, copias in tudo.items()}

    def arvore(self) -> dict[str, list[str]]:
        """A pasta antiga e a nova numa só, como o escritório vê."""
        return {c: [" ".join(itens) for itens in copias] for c, copias in self._pastas().items()}

    def conferir(self, etapa, esperado, lixeira=(), suspenso=False, em_troca=False):
        self.sinais += 1
        self._sinal(A, "nfse_nacional")
        self._sinal(B, "sefaz_pb")
        self.ciclo()
        achado = self.arvore()
        sinais = Counter(c[0] for c in list(achado) if "/sinal/" in c and achado.pop(c))
        parados = 1 if suspenso else 0  # o vizinho nunca para; a outra origem do suspenso espera a liberação
        assert sinais == Counter({"A": self.sinais - parados, "B": self.sinais}), f"{etapa}: a cópia periódica parou para quem devia continuar: {sinais}"
        esperado = {c: [v] for c, v in esperado.items()}
        diferencas = {c: f"esperado {esperado.get(c)}, na pasta {achado.get(c)}" for c in sorted({*esperado, *achado}) if esperado.get(c) != achado.get(c)}
        assert not diferencas, f"{etapa}: {json.dumps(diferencas, ensure_ascii=False, indent=1)}"
        pastas = Counter(self.nova.caminho(i) for i, f in self.nova.f.items() if f["pasta"])
        assert not [c for c, n in pastas.items() if c and n > 1], f"{etapa}: duas pastas com o mesmo nome"
        assert Counter(f["nome"] for f in self.nova.f.values() if f["lixeira"]) == Counter(lixeira), f"{etapa}: lixeira"
        if not (suspenso or em_troca):
            publicadas = int(self.lab("select count(*) from xml_publicacoes where estado='publicada'"))
            assert publicadas == sum(c.startswith(NOVA) for c in achado), f"{etapa}: o banco e a pasta discordam"
            assert self.lab("select count(*) from xml_publicacoes where estado in ('criar','retirar')") == "0", f"{etapa}: troca pela metade"

    def so_na_vps(self) -> dict[str, tuple[int, str]]:
        """O que o ATF respondeu e não está em pasta nenhuma: conteúdo -> (arquivos em que está, situação no registro de entrega)."""
        nas_pastas = {u for copias in self._pastas().values() for itens in copias for u in itens}
        registro = {(r["caminho"], r["md5"]): r["estado"] + (f": {r['motivo']}" if r["motivo"] else "")
                    for r in json.loads(self.lab("select coalesce(json_agg(e), '[]')::text from xml_entregas e"))}
        faltam: dict[str, list[str]] = {}
        base = self.raiz / "Arquivos por empresa v2"
        for p in (*base.glob(f"portal/org_{A}--*/sefaz_pb/**/*"), *base.glob(f"_*/portal/{A}/**/*")):
            if p.is_file() and "_diagnostico" not in p.parts and p.suffix not in (".json", ".txt"):  # .json e .txt: controle do robô
                situacao = registro.get((p.relative_to(self.raiz).as_posix(), hashlib.md5(p.read_bytes()).hexdigest()), "sem registro")
                area = p.relative_to(base).parts[0]
                for u in ler(p.read_bytes()):
                    if u not in nas_pastas:
                        faltam.setdefault(u, []).append(situacao if area == "portal" else area)
        return {u: (len(r), ", ".join(sorted(set(r)))) for u, r in faltam.items()}

    def sem_registro(self):
        achado = observar(self.raiz, A, json.loads(self.lab("select coalesce(json_agg(e),'[]')::text from xml_entregas e")), str(self.antiga))
        return [c.split("0007-Padaria/")[1] for c in achado["sem_registro"]]


@pytest.fixture
def ensaio(pg, monkeypatch):  # noqa: F811
    banco, papeis = f"ensaio_{time.time_ns()}", "anon, authenticated, service_role"
    _psql(pg, "postgres", f"create database {banco}")
    _psql(pg, banco, f"""create schema auth; create table auth.users(id uuid primary key);
      create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub', true), '')::uuid$$;
      grant usage on schema public, auth to {papeis};
      alter default privileges in schema public grant all on tables to {papeis};
      alter default privileges in schema public grant all on sequences to {papeis};
      alter default privileges in schema public grant all on functions to {papeis};
      {SCHEMA.read_text(encoding='utf-8')}
      insert into organizacoes(id,nome) values('{A}','Contábil'),('{B}','Vizinho');
      insert into auth.users values('{ESCRITORIO}'),('{VIZINHO}'),('{LOTIVISSE}');
      insert into perfis(id,org_id,nome,email,papel) values('{ESCRITORIO}','{A}','Ana','ana@ficticio.test','usuario'),
        ('{VIZINHO}','{B}','Vera','vera@ficticio.test','gestor'),('{LOTIVISSE}',null,'','lotivisse@ficticio.test','admin')
        on conflict (id) do update set org_id=excluded.org_id, nome=excluded.nome, email=excluded.email, papel=excluded.papel;
      insert into xml_acessos(org_id,login,senha_cifrada) values('{A}','login1','v1:x'),('{B}','login2','v1:x');
      insert into xml_empresas(org_id,ie,cnpj,codigo,nome,acesso_id,tipos)
        select org_id,'{IE}','{CNPJ}','0007','Padaria',id,array{SERVICOS} from xml_acessos;""")
    base = Path(tempfile.mkdtemp(prefix="lvens-", dir="/tmp"))  # curto como na VPS: em caminho longo o robô corta o nome da pasta
    for pasta in ("arquivos", "drive"):
        (base / pasta).mkdir()
    (base / "rclone.conf").write_text(f"[gdrive]\ntype = alias\nremote = {base / 'drive'}\n", encoding="utf-8")
    monkeypatch.setenv("RCLONE_CONFIG", str(base / "rclone.conf"))
    monkeypatch.setenv("PASTA_DRIVE", "pasta")
    for var in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    monkeypatch.setattr(atf_pb, "CapturadorArquivos", CapturaSimulada)
    monkeypatch.setattr(robo_xml.cripto, "carregar_privada", lambda _: object())
    monkeypatch.setattr(robo_xml.cripto, "decifrar", lambda *_: "ficticia")
    e = Ensaio(pg, banco, base)
    monkeypatch.setattr(entrega_drive, "time", SimpleNamespace(**{**vars(time), "monotonic": lambda: 1000 + e.relogio}))  # só anda quando o teste manda
    yield e
    e.inter.srv.shutdown()
    e.https.parar()
    shutil.rmtree(base, ignore_errors=True)


def sem_acesso_do_navegador(e):
    """Nenhuma função que o robô chamou pode ser chamada pelo navegador, com ou sem login. São tentadas de verdade."""
    funcoes = sorted({nome for nome, *_ in e.inter.chamadas})
    assert {"xml_publicador_reservar", "xml_pasta_decidir", "xml_publicacao_autorizar", "xml_entrega_registrar"} <= {*funcoes}
    for papel in ("anon", "authenticated"):
        for nome in funcoes:
            argumentos = e.lab(f"select string_agg('null::' || format_type(t, null), ',' order by n) from pg_proc p, "
                               f"unnest(p.proargtypes) with ordinality x(t, n) where p.oid = 'public.{nome}'::regproc")
            with pytest.raises(RuntimeError, match="permission denied for function"):
                e.lab(f"set role {papel}; select {nome}({argumentos})")
        assert e.lab(f"set role {papel}; select count(*) from xml_empresas") == "0", "sem login ou sem escritório, nada aparece"


def recusado(e, usuario, sql):
    with pytest.raises(RuntimeError, match="permission denied|Só a LotiVisse"):
        e.como(usuario, sql)


def ligar_nova(e):
    e.rota("preparando")
    e.rota("nova")
    assert e.como(ESCRITORIO, f"select xml_pasta_nomear('{A}','{IE}','0007','Padaria do Zé','')") == "ok"


# ------------------------------------------------------------------------------------------------ o percurso
def percurso(e):
    ago, sete, out = "2026-08", "2026-09", "2026-10"

    # E1. Os dois escritórios na entrega antiga
    e.pedir(A, out, nfe_saida=[zipar(saida(1, out), saida(2, out))], certidao=[b"%PDF-certidao de outubro"])
    e.entregar()
    e.pedir(A, sete, nfe_saida=[zipar(saida(11, sete))])
    e.entregar()
    v = e.pedir(B, out, nfe_saida=[zipar(saida(1, out, 7.0))])
    e.entregar()
    assert e.fim(v) == "concluido"
    vizinho = {"B/sefaz_pb/ie_160100003--0007-Padaria/102026/NF-e Saida 2026-10.zip": "1=7.00"}
    antiga = {f"{ANTIGA}/102026/NF-e Saida 2026-10.zip": "1=100.00 2=100.00",
              f"{ANTIGA}/102026/Certidão de Débitos/Certidão de Débitos 2026-10.pdf": "%PDF-certidao de outubro",
              f"{ANTIGA}/092026/NF-e Saida 2026-09.zip": "11=100.00"}
    e.conferir("E1 antes", {**vizinho, **antiga})

    # E2. Troca feita cedo demais: a coleta com erro e a certidão ainda não estão no Drive, e o diagnóstico diz quais
    t = e.pedir(A, sete, nfe_saida=[zipar(saida(11, sete, 999.0), saida(12, sete))], certidao=[b"%PDF-certidao de setembro"])
    assert e.fim(t) == "erro", "duas versões da nota 11"
    e.entregar()
    e.ciclo(cedo=True)
    e.rota("preparando")
    e.conferir("E2 cedo demais", {**vizinho, **antiga})
    conferir_xml = "Conferir XML/092026/25260911222333000181550010000000111000000110"
    assert e.sem_registro() == ["092026/Certidão de Débitos/Certidão de Débitos 2026-09.pdf", "092026/NF-e Saida 2026-09 (2).zip",
                                "Aviso do Sistema.txt", f"{conferir_xml}/Versão 1.xml", f"{conferir_xml}/Versão 2.xml"]
    e.rota(None)
    antiga |= {f"{ANTIGA}/092026/Certidão de Débitos/Certidão de Débitos 2026-09.pdf": "%PDF-certidao de setembro",
               f"{ANTIGA}/092026/NF-e Saida 2026-09 (2).zip": "11=999.00 12=100.00", f"{ANTIGA}/Aviso do Sistema.txt": "aviso antigo: 11",
               f"{ANTIGA}/{conferir_xml}/Versão 1.xml": "11=999.00", f"{ANTIGA}/{conferir_xml}/Versão 2.xml": "11=100.00"}
    e.conferir("E2 outro ciclo", {**vizinho, **antiga})

    # E2. Agora sim, com um pedido entregue pela metade: a rota muda depois do primeiro arquivo confirmado
    e.inter.depois["xml_entrega_confirmar"] = f"""update organizacoes set drive_rotas='{{"sefaz_pb":"preparando"}}' where id='{A}'"""
    metade = e.pedir(A, ago, nfe_saida=[zipar(saida(21, ago))], nfe_entrada=[zipar(entrada(22, ago))])
    e.entregar()
    antiga |= {f"{ANTIGA}/082026/NF-e Saida 2026-08.zip": "21=100.00"}  # daqui em diante a parte do ATF da pasta antiga não muda mais
    e.conferir("E2 preparando", {**vizinho, **antiga})
    assert (e.fim(metade), e.tarefa(metade)["mensagem"]) == ("entregando", entrega_drive.PAUSADA)
    # as condições do roteiro que o ensaio consegue conferir (4, 5 e 6)
    assert not [p for p in (e.raiz / "_diagnostico" / "entregas-atf").rglob("*.json") if A in p.read_text()]
    assert e.lab(f"select count(*) from xml_tarefas where org_id='{A}' and status='processando'") == "0"
    assert e.sem_registro() == []
    e.rota("nova")

    # E3. Falta o nome da pasta: o pedido espera, com o motivo, e sai sem nova coleta
    e.entregar()
    e.conferir("E3 sem pasta", {**vizinho, **antiga})
    assert e.tarefa(metade)["mensagem"] == entrega_drive.SEM_PASTA
    assert e.como(ESCRITORIO, f"select mensagem from xml_tarefas where id='{metade}'") == entrega_drive.SEM_PASTA, "o escritório vê o motivo"
    nomear = f"select xml_pasta_nomear('{A}','{IE}','0007','Padaria do Zé','')"
    assert e.como(ESCRITORIO, "select esperando, codigo_cadastro, codigo is null from xml_pastas_portal()") == "1|0007|t"
    assert (e.como(VIZINHO, "select count(*) from xml_pastas_portal()"), e.como(VIZINHO, nomear)) == ("0", "sem_empresa")
    assert e.como(VIZINHO, f"select count(*) from xml_tarefas where org_id='{A}'") == "0"
    recusado(e, ESCRITORIO, f"insert into xml_pastas_entrega(org_id,ie,codigo,apelido) values('{A}','{IE}','7','X')")
    recusado(e, ESCRITORIO, f"select xml_entrega_encerrar('{metade}','{metade}','{{}}')")
    assert e.como(ESCRITORIO, nomear) == "ok"
    e.entregar(religar=False)
    assert e.fim(metade) == "entregando", "o robô que já estava ligado ainda espera"
    e.relogio += 300
    e.entregar(religar=False)
    assert e.fim(metade) == "concluido"
    nova = {f"{NOVA}/082026/NF-e Saida 2026-08.zip": "21=100.00", f"{NOVA}/082026/NF-e Entrada 2026-08.zip": "22=100.00"}
    e.conferir("E3 confirmada", {**vizinho, **antiga, **nova})
    outro_nome = f"select xml_pasta_nomear('{A}','{IE}','0007','Outro','0007-Padaria do Zé')"
    assert e.como(ESCRITORIO, outro_nome) == "so_lotivisse", "já houve entrega"
    recusado(e, ESCRITORIO, f"select xml_pasta_renomeada('{A}','{IE}','0007-Padaria do Zé')")

    # E5. O mês que começou na pasta antiga: o mesmo pedido, um lote maior e um menor
    for etapa, notas, na_pasta in (("mesmo pedido", (1, 2), "1=100.00 2=100.00"), ("lote maior", (1, 2, 3), "1=100.00 2=100.00 3=100.00"),
                                   ("lote menor", (1,), "1=100.00 2=100.00 3=100.00")):
        t = e.pedir(A, out, nfe_saida=[zipar(*(saida(n, out) for n in notas))])
        e.entregar()
        assert e.fim(t) == "concluido"
        nova |= {f"{NOVA}/102026/NF-e Saida 2026-10.zip": na_pasta, f"{NOVA}/102026/Documentos/Certidão de Débitos 2026-10.pdf": "%PDF-certidao de outubro"}
        if etapa == "lote menor":
            nova[f"{NOVA}/102026/Aviso do Sistema.txt"] = "NOTAS QUE NÃO VIERAM NA ÚLTIMA COLETA: NF-e Saida: 2"
        e.conferir(f"E5 {etapa}", {**vizinho, **antiga, **nova})

    # E6. As duas versões que vieram da entrega antiga: nenhuma entra sem a LotiVisse escolher
    lote = [zipar(saida(11, sete, 999.0), saida(12, sete))]
    t = e.pedir(A, sete, nfe_saida=lote)
    e.entregar()
    assert e.fim(t) == "erro"
    mensagem = e.como(ESCRITORIO, f"select mensagem from xml_tarefas where id='{t}'")
    assert mensagem.endswith("Veja as versões em Empresas, Pastas no Drive. A LotiVisse confere qual vale.") and "raiz da empresa" not in mensagem
    aviso, solta = f"{NOVA}/092026/Aviso do Sistema.txt", f"{NOVA}/092026/25260911222333000181550010000000121000000120.xml"
    nova |= {aviso: "NOTAS EM DUAS VERSÕES: 11 (nenhuma na pasta)", solta: "12=100.00",
             f"{NOVA}/092026/Documentos/Certidão de Débitos 2026-09.pdf": "%PDF-certidao de setembro"}
    e.conferir("E6 duas versões", {**vizinho, **antiga, **nova})
    versoes = json.loads(e.como(LOTIVISSE, "select versoes from xml_conferencias_portal()"))
    [certa] = [v["versao"] for v in versoes if v["campos"]["total/ICMSTot/vNF"] == "999.00"]
    assert len(versoes) == 2 and "caminho" not in versoes[0]
    assert e.como(ESCRITORIO, "select pode_escolher from xml_conferencias_portal()") == "f"
    recusado(e, ESCRITORIO, VER_CONFERENCIA.format(certa))
    assert e.como(VIZINHO, "select count(*) from xml_conferencias_portal()") == "0"
    pasta = e.lab("select id from xml_pastas_entrega")
    recusado(e, VIZINHO, f"select xml_pasta_escolher_versao('{pasta}','{sete}-01','{versoes[0]['versao']}','{{}}',array['{certa}'],'')")
    assert e.como(LOTIVISSE, VER_CONFERENCIA.format(certa)) == "t"
    e.entregar()
    del nova[aviso]
    escolhida = f"{NOVA}/092026/25260911222333000181550010000000111000000110.xml"
    e.conferir("E6 escolhida", {**vizinho, **antiga, **nova, escolhida: "11=999.00"}, lixeira=["Aviso do Sistema.txt"])
    t = e.pedir(A, sete, nfe_saida=lote)
    e.entregar()
    assert e.fim(t) == "concluido" and e.tarefa(t)["detalhes"]["nfe_saida"]["valor"] == 1099.0, "a coleta conta a versão escolhida"
    del nova[solta]
    nova[f"{NOVA}/092026/NF-e Saida 2026-09 (3).zip"] = "11=999.00 12=100.00"  # terceira resposta do mês: o robô guarda cada uma
    e.conferir("E6 pedido novo", {**vizinho, **antiga, **nova}, lixeira=["Aviso do Sistema.txt", Path(solta).name, Path(escolhida).name])

    # E8. O vizinho continua na entrega antiga, com os pedidos dele
    v = e.pedir(B, sete, nfe_saida=[zipar(saida(11, sete, 8.0))])
    e.entregar()
    assert e.fim(v) == "concluido"
    vizinho["B/sefaz_pb/ie_160100003--0007-Padaria/092026/NF-e Saida 2026-09.zip"] = "11=8.00"
    e.conferir("E8 vizinho", {**vizinho, **antiga, **nova}, lixeira=["Aviso do Sistema.txt", Path(solta).name, Path(escolhida).name])
    assert e.so_na_vps() == {}
    assert e.lab("select count(*) from xml_tarefas where status not in ('concluido','erro')") == "0"
    assert not list((e.raiz / "_diagnostico").glob("entregas-*/**/*.json")), "nenhum pedido esquecido na fila"
    sem_acesso_do_navegador(e)


def test_percurso_da_entrega_antiga_a_pasta_nova(ensaio):
    percurso(ensaio)


def test_arquivo_velho_que_ficou_para_tras_so_chega_com_pedido_feito_depois_da_troca(ensaio):
    """A cópia antiga não leva arquivo com mais de 35 dias, e o pedido repetido antes da troca não o faz andar."""
    e, out = ensaio, "2026-10"
    certidao = f"{NOVA}/102026/Documentos/Certidão de Débitos 2026-10.pdf"
    e.pedir(A, out, certidao=[b"%PDF-certidao"])
    [original] = e.raiz.rglob("Certidão de Débitos 2026-10.pdf")
    os.utime(original, (time.time() - 40 * 86400,) * 2)
    e.pedir(A, out, certidao=[b"%PDF-certidao"])
    e.ciclo(cedo=True)
    assert e.sem_registro() == ["102026/Certidão de Débitos/Certidão de Débitos 2026-10.pdf"] and e.arvore() == {}
    ligar_nova(e)
    e.pedir(A, out, certidao=[b"%PDF-certidao"])
    e.entregar()
    assert e.arvore() == {certidao: ["%PDF-certidao"]}


# ------------------------------------------------------------------------------------------------ E4: todas as saídas
def test_cada_resposta_do_atf_chega_ao_lugar_dela(ensaio):
    e, nov = ensaio, "2026-11"
    e.pedir(A, nov, nfe_saida=[zipar(saida(1, nov))])
    e.entregar()
    [original] = e.raiz.rglob("NF-e Saida 2026-11.zip")
    original.write_bytes(original.read_bytes()[:-30])  # estragou na VPS depois de entregue
    ligar_nova(e)
    chave = re.search(rb'Id="NFe(\d+)"', saida(3, nov))[1].decode()
    chave7 = re.search(rb'Id="CTe(\d+)"', frete(7))[1].decode()
    sem_pdf = cte_sem_dados("55444333000122", OUTRO, 8, data=f"{nov}-05", cnpj_rem=CNPJ, ie_rem=IE)
    alheia = nfe("77666555000144", OUTRO, 9, data=f"{nov}-05")
    t = e.pedir(
        A, nov, nfe_saida=[zipar(saida(2, nov), saida(3, nov), evento(CNPJ, chave))], nfe_entrada=[gzip.compress(entrada(4, nov))],
        nfce=[zipar(nfe(CNPJ, "", 5, data=f"{nov}-05", modelo="65", ie_emit=IE), alheia)],
        cte_rem=[zipar(frete(6), frete(7), evento_cte("11222333000181", chave7), sem_pdf)], cte_dest=[],
        faturas=[b"%PDF-fatura"], extrato=[b"<html>extrato</html>"], omissao=[b"\x89PNG omissao"], certidao=[b"%PDF-certidao"], cartao=[b"%PDF-cartao"],
        mei={"saidas": 100, "entradas": 1, "qtd_saidas": 1, "qtd_entradas": 1, "sem_movimento": False, "simei": True, "linhas": [["Tabela"]],
             "inicio_atividade": "2026-01-01"})
    e.entregar()
    fim = e.tarefa(t)
    assert (fim["status"], fim["detalhes"]["cte_dest"]["situacao"]) == ("erro", "sem_movimento"), "o arquivo estragado continua avisado no pedido"
    assert fim["detalhes"]["cte_rem"]["mensagem"].endswith("Veja o Aviso do Sistema.txt na pasta da competência.")
    mes = f"{NOVA}/112026"
    na_pasta = {
        f"{ANTIGA}/112026/NF-e Saida 2026-11.zip": "1=100.00",
        f"{mes}/Aviso do Sistema.txt": "ARQUIVOS QUE NÃO ABRIRAM: NF-e Saida 2026-11.zip CT-e SEM PDF: 8",
        f"{mes}/NF-e Saida 2026-11 (2).zip": "2=100.00 3=100.00 cancelamento da 3",
        f"{mes}/NF-e Entrada 2026-11.gz": "4=100.00",
        f"{mes}/NFC-e 2026-11.xml": "5=100.00",  # veio num ZIP com nota de outra empresa: só a dela entra
        f"{mes}/CT-e Remetente 2026-11.zip": "6=80.00 7=80.00 8=50.00 cancelamento da 7",
        f"{mes}/PDF CT-e/25261111222333000181570010000000061000000062.pdf": "PDF do CT-e 6: 80,00",  # cancelado (7) não tem PDF
        f"{mes}/Documentos/Faturas 2026-11.pdf": "%PDF-fatura",
        f"{mes}/Documentos/Extrato de Pagamentos 2026-11.html": "<html>extrato</html>",
        f"{mes}/Documentos/Omissão e Inadimplência 2026-11.png": "\ufffdPNG omissao",
        f"{mes}/Documentos/Certidão de Débitos 2026-11.pdf": "%PDF-certidao",
        f"{mes}/Documentos/Conferência Cartão de Crédito 2026-11.pdf": "%PDF-cartao",
        f"{NOVA}/Dossiê MEI/Faturamento MEI 2026.xlsx": "planilha com 100",
    }
    e.conferir("E4", na_pasta)
    so_na_vps = {"não abre": (1, "sem registro"), "9=100.00": (1, "_nao_identificados")}
    assert e.so_na_vps() == so_na_vps

    # o mesmo CT-e com outro valor: a pasta fica com a versão entregue, sem PDF, até a LotiVisse escolher
    e.pedir(A, nov, cte_rem=[zipar(frete(6, b"90.00"))], cte_dest=[])
    e.entregar()
    del na_pasta[f"{mes}/PDF CT-e/25261111222333000181570010000000061000000062.pdf"]
    na_pasta[f"{mes}/Aviso do Sistema.txt"] = ("NOTAS EM DUAS VERSÕES: 6 " + na_pasta[f"{mes}/Aviso do Sistema.txt"]
                                                  + " NOTAS QUE NÃO VIERAM NA ÚLTIMA COLETA: CT-e Remetente: 2")
    e.conferir("E4 CT-e em duas versões", na_pasta, lixeira=["25261111222333000181570010000000061000000062.pdf"])
    assert e.so_na_vps() == {**so_na_vps, "6=90.00": (2, "so_na_vps"), "PDF do CT-e 6: 80,00": (1, "sem registro")}


def test_pausar_a_pasta_nova_segura_a_entrega_e_nao_volta_a_antiga(ensaio):
    e, out = ensaio, "2026-10"
    ligar_nova(e)
    e.pedir(A, out, nfe_saida=[zipar(saida(1, out))])
    e.entregar()
    na_pasta = {f"{NOVA}/102026/NF-e Saida 2026-10.zip": "1=100.00"}
    e.conferir("antes da pausa", na_pasta)
    # pausa com a coleta pronta
    t = e.pedir(A, out, nfe_saida=[zipar(saida(1, out), saida(2, out))])
    e.rota("pausada")
    e.entregar()
    e.conferir("pausada", na_pasta)
    assert e.fim(t) == "entregando" and e.como(ESCRITORIO, f"select mensagem from xml_tarefas where id='{t}'") == entrega_drive.PAUSADA
    for volta in ("preparando", None):
        with pytest.raises(RuntimeError):
            e.rota(volta)
    e.rota("nova")
    e.entregar()
    na_pasta = {f"{NOVA}/102026/NF-e Saida 2026-10.zip": "1=100.00 2=100.00"}
    e.conferir("retomada", na_pasta)
    assert e.fim(t) == "concluido"
    # pausa no meio da troca de arquivos: a pasta fica como estava e termina na retomada
    e.inter.depois["xml_pasta_decidir"] = f"""update organizacoes set drive_rotas='{{"sefaz_pb":"pausada"}}' where id='{A}'"""
    t = e.pedir(A, out, nfe_saida=[zipar(*(saida(n, out) for n in (1, 2, 3)))], certidao=[b"%PDF-certidao"])
    e.entregar()
    e.entregar()
    assert e.lab("select count(*) from xml_publicacoes where estado='criar'") == "2", "a troca começou"
    e.conferir("pausada no meio", na_pasta, em_troca=True)
    e.rota("nova")
    e.entregar()
    na_pasta = {f"{NOVA}/102026/NF-e Saida 2026-10.zip": "1=100.00 2=100.00 3=100.00", f"{NOVA}/102026/Documentos/Certidão de Débitos 2026-10.pdf": "%PDF-certidao"}
    e.conferir("retomada no meio", na_pasta)
    assert e.fim(t) == "concluido"
    assert e.so_na_vps() == {}




# ------------------------------------------------------------------------------------------------ E7: suspensão e cancelamento
def test_suspender_e_cancelar_em_cada_ponto(ensaio):
    e, out, sete = ensaio, "2026-10", "2026-09"
    ligar_nova(e)
    # a. durante a coleta: cancela, e só um pedido novo coleta de novo (PO-78-38)
    t = e.pedir(A, out, ao_consultar=lambda: e.lab(SUSPENDER), nfe_saida=[zipar(saida(1, out))], faturas=[b"%PDF-fatura"])
    e.entregar()
    e.conferir("E7a suspenso", {}, suspenso=True)
    e.lab(LIBERAR)
    e.entregar()
    e.conferir("E7a liberado", {})
    assert e.fim(t) == "cancelado" and e.robo.portal.pegar_lote("r1", "", 4) == []

    # b. com a coleta pronta: nada sai enquanto suspenso, e na liberação sai sem pedido novo (PO-78-27)
    t = e.pedir(A, out, nfe_saida=[zipar(saida(1, out))])
    e.lab(SUSPENDER)
    e.entregar()
    e.conferir("E7b suspenso", {}, suspenso=True)
    e.lab(LIBERAR)
    e.entregar()
    nova = {f"{NOVA}/102026/NF-e Saida 2026-10.zip": "1=100.00"}
    e.conferir("E7b liberado", nova)
    assert e.fim(t) == "concluido"

    # c. depois da decisão e antes do primeiro envio: a pasta fica como estava, e na liberação a troca termina
    e.inter.depois["xml_pasta_decidir"] = SUSPENDER
    t = e.pedir(A, out, nfe_saida=[zipar(saida(1, out), saida(2, out))], certidao=[b"%PDF-certidao"])
    e.entregar()
    assert e.lab("select count(*) from xml_publicacoes where estado='criar'") == "2", "a troca começou"
    e.conferir("E7c suspenso", nova, suspenso=True)
    e.lab(LIBERAR)
    e.entregar()
    nova = {f"{NOVA}/102026/NF-e Saida 2026-10.zip": "1=100.00 2=100.00", f"{NOVA}/102026/Documentos/Certidão de Débitos 2026-10.pdf": "%PDF-certidao"}
    e.conferir("E7c liberado", nova)
    assert e.fim(t) == "concluido"

    # d. cancelado antes do envio: nada do pedido entra na pasta, e só o próprio escritório cancela
    t = e.pedir(A, sete, nfe_saida=[zipar(saida(9, sete))])
    cancelar = f"select xml_cancelar_agendamento('{e.tarefa(t)['agendamento_id']}')"
    assert e.como(VIZINHO, cancelar) == "0" and e.fim(t) == "entregando"
    assert e.como(ESCRITORIO, cancelar) == "1"
    e.entregar()
    e.conferir("E7d cancelado", nova)
    assert e.fim(t) == "cancelado"
    assert e.so_na_vps() == {"9=100.00": (1, "cancelada: pedido_cancelado")}


# ------------------------------------------------------------------------------------------------ o ensaio reprova o erro
def _timer_sem_exclusao(m):
    linhas = test_spec01_s6_c._linhas_da_unidade
    m.setattr(test_spec01_s6_c, "_linhas_da_unidade", lambda: [(d, re.sub(r"--exclude-from \S+", "", c)) for d, c in linhas()])


def _perde_documento(m):
    m.setattr(robo_xml.Executor, "_salvar_documentos", lambda self, t, tipo, baixados: None)


def _outra(c):
    return next((v["versao"] for v in c["versoes"] if c["vale"] and v["versao"] != c["vale"]), c["vale"])


def _pasta_com_a_preterida(m):
    certa = PublicadorPasta._escolhidas

    def trocada(self, mes):
        for c in mes.d["conferencias"].values():
            c["vale"] = c["vale"] if c["aplicada"] else _outra(c)
        return certa(self, mes)
    m.setattr(PublicadorPasta, "_escolhidas", trocada)


def _coleta_com_a_preterida(m):
    certa = selecao.Conferencia.do_banco.__func__
    m.setattr(selecao.Conferencia, "do_banco", classmethod(lambda cls, c: certa(cls, {**c, "vale": _outra(c)})))


def _deixa_arquivo_a_mais(m):
    m.setattr(PublicadorPasta, "_retirar", lambda self, mes, a: mes.rpc("xml_publicacao_retirada", p_id=a["id"], p_motivo=""))


@pytest.mark.parametrize("quebra, onde", [
    (_timer_sem_exclusao, "E2 cedo demais.*sefaz_pb"), (_perde_documento, "E1 antes.*Certidão"),
    (_pasta_com_a_preterida, "E6 escolhida.*11=100"),
    (_coleta_com_a_preterida, "a coleta conta a versão escolhida"), (_deixa_arquivo_a_mais, "E6 escolhida.*Aviso do Sistema"),
], ids=["timer sem exclusão", "documento perdido", "pasta com a preterida", "coleta com a preterida", "arquivo a mais"])
def test_o_ensaio_reprova_o_erro(ensaio, monkeypatch, quebra, onde):
    quebra(monkeypatch)
    with pytest.raises(AssertionError, match=re.compile(onde, re.S)):
        percurso(ensaio)
