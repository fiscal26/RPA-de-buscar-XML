"""Spec 03: o que o escritório deve ver na pasta de uma empresa e competência.

Funções puras: não leem disco, banco nem Drive. `ler` abre o que chegou do fisco; `receber` diz como fica a pasta. As
regras estão na seção 3 de docs/engineering/V1.0.0-SPEC03-DESENHO.md. Garantias, conferidas em `_conferir` a cada
decisão: cada nota ou evento aparece uma vez na pasta inteira, nada do que já estava nela some, e nenhuma nota é
trocada por uma versão pior. ZIP nunca é recomposto: sai inteiro, com os bytes originais, ou seus XMLs saem soltos."""
from __future__ import annotations

import gzip
import hashlib
import io
import lzma
import re
import xml.etree.ElementTree as ET
import zipfile
import zlib
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from itertools import combinations

import arquivos

MONTADO, SEM_PROTOCOLO, COM_PROTOCOLO = range(3)
AUTORIZADA, CANCELADA = ("100", "150"), ("101", "151", "155")
_APLICATIVO_DO_ROBO = "LOTIVISSE-CONSULTA"  # verAplic do XML que o robô monta para a importação da NFC-e
_PROFUNDIDADE = 5


class Ilegivel(ValueError):
    """O arquivo não abre por inteiro. Não é publicado nem substitui nada (PO-78-02)."""


class SelecaoInconsistente(RuntimeError):
    """A decisão perderia ou repetiria uma nota. Nada pode mudar no Drive."""


@dataclass(frozen=True)
class Item:
    id: str               # nota:<chave>, evento:<chave>:<tipo>:<sequência> ou xml:<sha256> (XML fiscal sem chave)
    conteudo: str         # sha256 do conteúdo fiscal, sem protocolo, assinatura e formatação
    qualidade: int = COM_PROTOCOLO
    situacao: str = ""
    recebido_em: str = ""
    valor: float | None = field(default=None, compare=False)  # só da NFC-e: o XML montado pode mudar de valor quando o PDF é lido de novo

    def para_banco(self) -> dict:
        return {k: v for k, v in asdict(self).items() if k != "valor" or v is not None}

    @property
    def versao(self) -> str:
        """Identifica a versão numa conferência: duas podem ter o mesmo conteúdo e situações diferentes."""
        return hashlib.sha256("|".join((self.conteudo, str(self.qualidade), self.situacao, self.recebido_em)).encode()).hexdigest()


def do_banco(v: Mapping) -> Item:
    """O item como o banco guarda, com ou sem o original de onde ele sai."""
    return Item(v["id"], v["conteudo"], v["qualidade"], v["situacao"], v["recebido_em"], v.get("valor"))


@dataclass(frozen=True)
class Conferencia:
    """Versões da mesma nota que a LotiVisse vê e, depois da escolha, a que vale. A escolha só alcança as que ela viu."""
    vistas: tuple[Item, ...]
    vale: Item | None = None

    @classmethod
    def do_banco(cls, c: Mapping) -> "Conferencia":
        """{"vale", "versoes"}, como o banco guarda."""
        itens = {v["versao"]: do_banco(v) for v in c["versoes"]}
        return cls(tuple(itens.values()), itens.get(c["vale"]))


@dataclass(frozen=True)
class Lido:
    """Um arquivo que chegou do fisco, já aberto."""
    sha256: str
    servico: str
    itens: Mapping[str, Item]
    xmls: Mapping[str, bytes] = field(repr=False)          # bytes originais de cada item
    divergentes: Mapping[str, tuple[Item, ...]]             # duas versões da mesma nota dentro do próprio arquivo
    de_fora: int                                            # XMLs de outra empresa ou competência
    repetidos: int
    nao_fiscais: tuple[str, ...]                            # anexos que não são XML legível: só geram aviso
    xmls_divergentes: Mapping[tuple[str, str], bytes] = field(default_factory=dict, repr=False)  # (item, versão)

    @property
    def limpo(self) -> bool:
        return bool(self.itens) and not (self.divergentes or self.de_fora or self.repetidos)

    def xml(self, item: Item) -> bytes:
        return self.xmls[item.id] if self.itens.get(item.id) == item else self.xmls_divergentes[item.id, item.versao]


@dataclass(frozen=True)
class Publicado:
    """Um arquivo da pasta do escritório: o original inteiro ou, se solto, um XML tirado dele."""
    origem: str           # sha256 do arquivo original no acervo
    servico: str
    solto: bool
    itens: tuple[Item, ...]


@dataclass(frozen=True)
class Decisao:
    publicados: tuple[Publicado, ...]
    aposentados: tuple[Publicado, ...]
    em_conferencia: Mapping[str, tuple[Item, ...]]
    ausentes: tuple[str, ...]                               # notas já entregues deste serviço que não vieram agora


# ------------------------------------------------------------------------------------------------------------ leitura
def _abrir(dados: bytes, nome: str, nivel: int = 0):
    """(nome, bytes) de cada arquivo final. Diferente de arquivos.extrair, separa "não abre" de "não é XML"."""
    if nivel > _PROFUNDIDADE:
        raise Ilegivel(f"{nome}: arquivos compactados demais, um dentro do outro.")
    limite = arquivos._MAX_TAMANHO_XML * 5
    if dados[:2] == b"\x1f\x8b":
        with gzip.GzipFile(fileobj=io.BytesIO(dados)) as g:
            conteudo = g.read(limite + 1)
        if len(conteudo) > limite:
            raise Ilegivel(f"{nome}: conteúdo grande demais.")
        yield from _abrir(conteudo, re.sub(r"\.gz$", "", nome), nivel + 1)
    elif dados[:4] == b"PK\x03\x04":
        with zipfile.ZipFile(io.BytesIO(dados)) as z:
            membros = [m for m in z.infolist() if not m.is_dir()]
            if len(membros) > arquivos._MAX_ARQUIVOS_ZIP or any(m.file_size > limite for m in membros):
                raise Ilegivel(f"{nome}: arquivos demais ou grandes demais.")
            for membro in membros:
                yield from _abrir(z.read(membro), membro.filename, nivel + 1)
    else:
        yield nome, dados


def _texto_do_protocolo(raiz: ET.Element, campo: str) -> str:
    prot = next((e for e in raiz.iter() if arquivos._local(e.tag) == "infProt"), None)
    return arquivos._texto(prot, campo) if prot is not None else ""


def _item(dados: bytes, info) -> Item:
    raiz = ET.fromstring(dados)
    if info is None:
        texto = ET.canonicalize(ET.tostring(raiz, encoding="unicode"), strip_text=True, rewrite_prefixes=True)
        resumo = hashlib.sha256(texto.encode()).hexdigest()
        return Item(f"xml:{resumo}", resumo)
    if info.evento:
        inf = next(e for e in raiz.iter() if arquivos._local(e.tag) == "infEvento")
        sequencia = arquivos._texto(inf, "nSeqEvento").lstrip("0") or "1"
        texto = ET.canonicalize(ET.tostring(inf, encoding="unicode"), strip_text=True, rewrite_prefixes=True)
        return Item(f"evento:{info.chave}:{info.tipo_evento}:{sequencia}", hashlib.sha256(texto.encode()).hexdigest(),
                    COM_PROTOCOLO if info.retorno_evento else SEM_PROTOCOLO, info.retorno_evento or "")
    qualidade = (MONTADO if _texto_do_protocolo(raiz, "verAplic") == _APLICATIVO_DO_ROBO
                 else COM_PROTOCOLO if info.situacao else SEM_PROTOCOLO)
    return Item(f"nota:{info.chave}", hashlib.sha256(arquivos._conteudo_fiscal(dados).encode()).hexdigest(), qualidade,
                info.situacao, _texto_do_protocolo(raiz, "dhRecbto"), info.valor if info.modelo == "65" else None)


def ler(dados: bytes, nome: str, servico: str, competencia: str, pertence: Callable[[arquivos.InfoXml], bool]) -> Lido:
    """Abre um arquivo do fisco. `pertence` diz se a nota ou o evento é da empresa. Ilegivel se não abrir por inteiro."""
    itens: dict[str, Item] = {}
    xmls: dict[str, bytes] = {}
    divergentes: dict[str, tuple[Item, ...]] = {}
    xmls_divergentes: dict[tuple[str, str], bytes] = {}
    de_fora = repetidos = 0
    nao_fiscais = []
    try:
        for nome_do_xml, conteudo in _abrir(dados, nome):
            try:
                info = arquivos.ler_xml(conteudo)
                item = _item(conteudo, info)
            except (ET.ParseError, ValueError):
                nao_fiscais.append(nome_do_xml)
                continue
            # O evento é da competência da nota, que está na chave; a data dele pode ser do mês seguinte
            mes = "" if info is None else f"20{info.chave[2:4]}-{info.chave[4:6]}" if info.evento else info.emissao[:7]
            if info is not None and (mes != competencia or not pertence(info)):
                de_fora += 1
                continue
            anterior = itens.get(item.id)
            if anterior is None and item.id not in divergentes:
                itens[item.id], xmls[item.id] = item, conteudo
                continue
            repetidos += 1
            relacao = "divergente" if anterior is None else comparar(anterior, item)
            if relacao == "divergente":
                if anterior is not None:
                    divergentes[item.id] = (itens.pop(item.id),)
                    xmls_divergentes[item.id, anterior.versao] = xmls.pop(item.id)
                versoes = divergentes[item.id]
                xmls_divergentes.setdefault((item.id, item.versao), conteudo)
                divergentes[item.id] = versoes if item in versoes else (*versoes, item)
            elif relacao == "melhor":
                itens[item.id], xmls[item.id] = item, conteudo
    except (zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError, OSError, RuntimeError, NotImplementedError) as erro:
        raise Ilegivel(f"{nome}: {type(erro).__name__}") from erro
    return Lido(hashlib.sha256(dados).hexdigest(), servico, itens, xmls, divergentes, de_fora, repetidos, tuple(nao_fiscais),
                xmls_divergentes)


# ------------------------------------------------------------------------------------------------------------ decisão
def comparar(atual: Item, novo: Item, conferencia: Conferencia | None = None) -> str:
    """O item novo diante do atual: igual, melhor, pior ou divergente."""
    if conferencia and (vale := conferencia.vale) and atual.versao != novo.versao:
        def e_a_escolhida(item: Item) -> bool:  # ou o mesmo conteúdo dela, com outro protocolo
            return item.versao == vale.versao or (atual.conteudo != novo.conteudo and item.conteudo == vale.conteudo)
        if e_a_escolhida(novo) and atual in conferencia.vistas:
            return "melhor"
        if e_a_escolhida(atual) and novo in conferencia.vistas:
            return "pior"
    if MONTADO in (atual.qualidade, novo.qualidade) and atual.qualidade != novo.qualidade:
        return "melhor" if novo.qualidade > atual.qualidade else "pior"  # XML montado só cede o lugar ao original
    if atual.conteudo != novo.conteudo:
        return "melhor" if novo.qualidade == MONTADO else "divergente"  # montado: vale a última geração
    if atual.qualidade != novo.qualidade:
        return "melhor" if novo.qualidade > atual.qualidade else "pior"
    if atual.situacao == novo.situacao:
        return "igual"
    if novo.situacao in CANCELADA and atual.situacao in AUTORIZADA:  # cancelamento não se desfaz
        return "melhor"
    if atual.situacao in CANCELADA and novo.situacao in AUTORIZADA:
        return "pior"
    if atual.recebido_em and novo.recebido_em and atual.recebido_em != novo.recebido_em:
        return "melhor" if novo.recebido_em > atual.recebido_em else "pior"
    return "divergente"


def vigente(versoes: Mapping[bytes, arquivos.InfoXml], conferencia: Conferencia) -> tuple[arquivos.InfoXml, bytes] | None:
    """Das versões de uma nota no acervo, a que vale depois da escolha da LotiVisse, pela mesma regra da pasta. Nula: há
    versão que ninguém conferiu, ou a escolhida não está aqui."""
    itens = [(_item(dados, info), info, dados) for dados, info in versoes.items()]
    vale = next((x for x in itens if conferencia.vale and x[0].versao == conferencia.vale.versao), None)
    if vale is None:
        return None
    for outra in itens:
        if comparar(vale[0], outra[0], conferencia) == "melhor":  # como o cancelamento da própria escolhida
            vale = outra
    if any(comparar(vale[0], outra[0], conferencia) not in ("igual", "pior") for outra in itens):
        return None
    return vale[1:]


def diferencas(xmls: Sequence[bytes | None], limite: int = 30) -> list[dict[str, str]]:
    """De cada versão da nota, os campos que não são iguais em todas, para quem vai escolher. Nulo: versão que não abriu."""
    lidas = [_campos(x) if x is not None else None for x in xmls]
    abertas = [c for c in lidas if c is not None]
    nomes = [n for n in dict.fromkeys(n for c in abertas for n in c) if len({c.get(n, "") for c in abertas}) > 1][:limite]
    return [{n: c.get(n, "")[:120] for n in nomes} if c is not None else {} for c in lidas]


def _campos(dados: bytes) -> dict[str, str]:
    """Caminho -> texto do corpo da nota ou do evento. O que se repete leva o número: det[2]/prod/vProd."""
    saida: dict[str, str] = {}

    def descer(e: ET.Element, caminho: str) -> None:
        vezes, vistos = Counter(arquivos._local(f.tag) for f in e), Counter()
        for f in e:
            nome = arquivos._local(f.tag)
            vistos[nome] += 1
            aqui = f"{caminho}{nome}{f'[{vistos[nome]}]' if vezes[nome] > 1 else ''}"
            if len(f):
                descer(f, f"{aqui}/")
            else:
                saida[aqui] = (f.text or "").strip()
    corpo = next((e for e in ET.fromstring(dados).iter() if arquivos._local(e.tag) in ("infNFe", "infCte", "infEvento")), None)
    if corpo is not None:
        descer(corpo, "")
    return saida


def cancela(item: Item) -> bool:
    """Evento de cancelamento de CT-e. O fisco só distribui o que registrou; a resposta dele não é lida no CT-e."""
    tipo, _, resto = item.id.partition(":")
    return tipo == "evento" and resto.split(":")[1] in arquivos._EVENTOS_CANCELAMENTO


def em_conflito(lidos: Sequence[Lido], conferencias: Mapping[str, Conferencia]) -> set[str]:
    """Itens que os arquivos de um mesmo pedido trazem em versões que só a LotiVisse pode escolher."""
    versoes: dict[str, set[Item]] = {}
    for lido in lidos:
        for i, vistas in (*((i, (item,)) for i, item in lido.itens.items()), *lido.divergentes.items()):
            versoes.setdefault(i, set()).update(vistas)
    return {i for i, v in versoes.items() if any(comparar(a, b, conferencias.get(i)) == "divergente" for a, b in combinations(v, 2))}


def segurar(lido: Lido, presos: set[str]) -> Lido:
    """O mesmo arquivo, com os itens presos fora da entrega: só entram na conferência (PO-78-33)."""
    seguros = {i: item for i, item in lido.itens.items() if i in presos}
    if not seguros:
        return lido
    return replace(lido, itens={i: item for i, item in lido.itens.items() if i not in seguros},
                   divergentes={**lido.divergentes, **{i: (item,) for i, item in seguros.items()}},
                   xmls_divergentes={**lido.xmls_divergentes, **{(i, item.versao): lido.xmls[i] for i, item in seguros.items()}})


def sem(lido: Lido, fora: Callable[[str], bool]) -> Lido:
    """O mesmo arquivo sem os itens que não podem ir à pasta. Se havia algum, ele vai desmontado: inteiro, levaria o item junto."""
    itens = {i: item for i, item in lido.itens.items() if not fora(i)}
    divergentes = {i: v for i, v in lido.divergentes.items() if not fora(i)}
    if len(itens) == len(lido.itens) and len(divergentes) == len(lido.divergentes):
        return lido
    return replace(lido, itens=itens, divergentes=divergentes, de_fora=lido.de_fora + 1)


def receber(publicados: Sequence[Publicado], novo: Lido, conferencias: Mapping[str, Conferencia] | None = None) -> Decisao:
    """Como fica a pasta com o arquivo novo. `conferencias`: as já abertas nesta pasta, por item, resolvidas ou não."""
    abertas = conferencias or {}
    # Versões da mesma nota dentro do próprio arquivo, todas já conferidas: entra a escolhida
    def resolvida(i: str, versoes: Sequence[Item]) -> bool:
        return i in abertas and abertas[i].vale is not None and set(versoes) <= set(abertas[i].vistas)
    conferidos = {i: next((v for v in versoes if v == abertas[i].vale), None) for i, versoes in novo.divergentes.items()
                  if resolvida(i, versoes)}
    itens = {**novo.itens, **{i: v for i, v in conferidos.items() if v}}
    na_pasta = {item.id: (publicado, item) for publicado in publicados for item in publicado.itens}
    relacao = {i: comparar(na_pasta[i][1], item, abertas.get(i)) if i in na_pasta else "novo" for i, item in itens.items()}
    conferencia = ({i: (*((na_pasta[i][1],) if i in na_pasta else ()), *versoes) for i, versoes in novo.divergentes.items()
                    if not resolvida(i, versoes)} | {i: (na_pasta[i][1], itens[i]) for i, r in relacao.items() if r == "divergente"})
    conferencia = {i: tuple(dict.fromkeys((*(abertas[i].vistas if i in abertas else ()), *versoes)))
                   for i, versoes in conferencia.items() if not resolvida(i, versoes)}
    so_eventos = not any(i.startswith("nota:") for i in (*novo.itens, *novo.divergentes))
    ausentes = () if so_eventos else tuple(sorted(
        i for i, (publicado, _) in na_pasta.items()
        if i.startswith("nota:") and publicado.servico == novo.servico and i not in novo.itens and i not in novo.divergentes))

    cobertos, restantes = [], []
    for p in publicados:
        (cobertos if all(relacao.get(item.id) in ("igual", "melhor") for item in p.itens) else restantes).append(p)
    ha_ganho = any(r in ("novo", "melhor") for r in relacao.values())
    colide = any(item.id in novo.itens for p in restantes for item in p.itens)
    if not ha_ganho and (len(cobertos) < 2 or colide or not novo.limpo):
        final = list(publicados)
    elif novo.limpo and not colide:
        final = [*restantes, Publicado(novo.sha256, novo.servico, False, tuple(novo.itens.values()))]
    else:
        final = _completar_com_soltos(publicados, novo, itens, relacao)
    ficam = set(final)  # o monitor traz uma nota por arquivo: são milhares no mês
    decisao = Decisao(tuple(final), tuple(p for p in publicados if p not in ficam), conferencia, ausentes)
    _conferir(publicados, decisao, abertas)
    return decisao


def _completar_com_soltos(publicados: Sequence[Publicado], novo: Lido, itens: Mapping[str, Item],
                          relacao: Mapping[str, str]) -> list[Publicado]:
    """O arquivo novo não pode sair inteiro: entram soltos só os itens que faltam. Nota que melhorou e está dentro de um
    ZIP publicado: o ZIP não pode ser recomposto, então ele sai e as notas dele ficam soltas (PO-78-22, D03)."""
    final = []
    for p in publicados:
        if not any(relacao.get(item.id) == "melhor" for item in p.itens):
            final.append(p)
            continue
        final += [Publicado(novo.sha256, novo.servico, True, (itens[item.id],)) if relacao.get(item.id) == "melhor"
                  else Publicado(p.origem, p.servico, True, (item,)) for item in p.itens]
    return final + [Publicado(novo.sha256, novo.servico, True, (itens[i],)) for i, r in relacao.items() if r == "novo"]


def _conferir(antes: Sequence[Publicado], decisao: Decisao, abertas: Mapping[str, Conferencia]) -> None:
    vezes = Counter(item.id for p in decisao.publicados for item in p.itens)
    if repetidos := [i for i, n in vezes.items() if n > 1]:
        raise SelecaoInconsistente(f"{len(repetidos)} nota(s) ficariam repetidas na pasta.")
    depois = {item.id: item for p in decisao.publicados for item in p.itens}
    for item in (item for p in antes for item in p.itens):
        if item.id not in depois:
            raise SelecaoInconsistente("Uma nota já entregue ficaria fora da pasta.")
        if depois[item.id] != item and comparar(item, depois[item.id], abertas.get(item.id)) not in ("igual", "melhor"):
            raise SelecaoInconsistente("Uma nota já entregue seria trocada por uma versão pior.")
