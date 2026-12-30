"""Spec 06, R48: evento de cancelamento conhecido que chega ANTES da nota. Acervo do servidor (salvar_originais) e
distribuição por empresa. Oráculo próprio: abre os bytes da pasta e conta notas, eventos e totais. Dados fictícios."""
import io
import zipfile
from pathlib import Path

import pytest

import arquivos
from armazenamento import abrir_empresa
from test_arquivos import CTX, EMPRESA, OUTRA
from test_atf_contexto import CLIENTE, DONO, ORG_A, PASTA_CONTEXTOS, CaixaSimulada, cfg, linha, robo_com_caixa  # noqa: F401
from util import IE_EMPRESA, chave, evento, nfe

MES = "2026-09"


def z(*xmls):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as f:
        for i, x in enumerate(xmls):
            f.writestr(f"{i}.xml", x)
    return b.getvalue()


def saida(n, v):
    return nfe(EMPRESA, OUTRA, n, ie_emit=IE_EMPRESA, valor=v)


def entrada(n, v):
    return nfe(OUTRA, EMPRESA, n, ie_dest=IE_EMPRESA, valor=v)


def _ler_pasta(mes: Path):
    """Oráculo: abre cada original da competência e devolve (notas ativas, canceladas, valor)."""
    notas, eventos = {}, set()
    for a in mes.iterdir():
        if a.is_file() and a.suffix in (".zip", ".xml", ".gz"):
            for _, x in arquivos.extrair(a.read_bytes(), a.name):
                i = arquivos.ler_xml(x)
                if i.evento:
                    eventos.add(i.chave)
                else:
                    notas[i.chave] = i.valor
    ativas = {c: v for c, v in notas.items() if c not in eventos}
    return ativas, eventos, round(sum(ativas.values()), 2)


CASOS = {
    "zip-so-evento-depois-zip": lambda ev, n1, n2: [[("e.zip", z(ev))], [("n.zip", z(n1, n2))]],
    "xml-solto-evento-depois-zip": lambda ev, n1, n2: [[("e.xml", ev)], [("n.zip", z(n1, n2))]],
    "evento-antes-no-mesmo-zip": lambda ev, n1, n2: [[("t.zip", z(ev, n1, n2))]],
    "evento-com-outra-nota-depois-solta": lambda ev, n1, n2: [[("e.zip", z(ev, n2))], [("n1.xml", n1)]],
}


@pytest.mark.parametrize("tipo", ["nfe_saida", "nfe_entrada"])
@pytest.mark.parametrize("caso", list(CASOS))
def test_evento_antes_da_nota(tmp_path, tipo, caso):
    fazer = saida if tipo == "nfe_saida" else entrada
    n1, n2 = fazer(1, 111.11), fazer(2, 22.22)
    k1 = arquivos.ler_xml(n1).chave
    ev = evento(EMPRESA if tipo == "nfe_saida" else OUTRA, k1)
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, [tipo])
    with abrir_empresa(tmp_path, CTX) as empresa:
        r = None
        perdidos = []
        for rodada in CASOS[caso](ev, n1, n2):
            por, sem_empresa, conferir = arquivos.distribuir_por_empresa(rodada, [alvo])
            perdidos += [n for n, _ in sem_empresa]
            brutos = por.get((IE_EMPRESA, tipo), [])
            if brutos:
                r = arquivos.salvar_originais(brutos, empresa, alvo, tipo, MES) or r
        mes = empresa / "092026"
        ativas, eventos, valor = _ler_pasta(mes)
        assert k1 in eventos, f"o evento de cancelamento não ficou na pasta da empresa ({tipo}); foi para: {perdidos}"
        assert ativas == {arquivos.ler_xml(n2).chave: 22.22}, ativas
        assert (r["notas"], r["valor"]) == (1, 22.22), r
        assert Path(r["pasta"]).name == f"{arquivos.TIPOS[tipo]} - R$ 22,22", r["pasta"]
        assert k1 not in r["importaveis"], r["importaveis"]


@pytest.mark.parametrize("tipo", ["nfe_saida", "nfe_entrada"])
def test_controle_sem_evento(tmp_path, tipo):
    fazer = saida if tipo == "nfe_saida" else entrada
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, [tipo])
    with abrir_empresa(tmp_path, CTX) as empresa:
        r = arquivos.salvar_originais([("n.zip", z(fazer(1, 111.11), fazer(2, 22.22)))], empresa, alvo, tipo, MES)
        assert (r["notas"], r["valor"]) == (2, 133.33)


def _cancelada(numero, dest=""):
    """Cancelamento de nota recebida, com o destinatário na resposta da SEFAZ, como no documento autorizado."""
    k = arquivos.ler_xml(entrada(numero, 1.0)).chave
    retorno = (f"<retEvento><infEvento><cStat>135</cStat><chNFe>{k}</chNFe><tpEvento>110111</tpEvento>"
               f"{f'<CNPJDest>{dest}</CNPJDest>' if dest else ''}</infEvento></retEvento></procEventoNFe>")
    return evento(OUTRA, k).replace(b"</procEventoNFe>", retorno.encode())


@pytest.mark.parametrize("dest, fica", [("", True), (EMPRESA, True), ("99999999000191", False)])
def test_evento_com_outro_destinatario_nao_entra_na_empresa(dest, fica):
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_entrada"])
    por, fora, _ = arquivos.distribuir_por_empresa([("e.xml", _cancelada(1, dest))], [alvo])
    assert bool(por) is fica and bool(fora) is not fica


def test_evento_sozinho_so_vira_entrada_quando_se_sabe_de_quem_e_a_resposta():
    ev = [("e.xml", _cancelada(1))]
    um, dois = (arquivos.Alvo(ie, cnpj, ["nfe_entrada"]) for ie, cnpj in ((IE_EMPRESA, EMPRESA), ("160999999", "11444777000161")))
    assert arquivos.distribuir(ev, [um]) == ({}, ev), "sem saber de quem é a resposta, ninguém recebe"
    assert arquivos.distribuir(ev, [um, dois], da_empresa=True) == ({}, ev), "com duas empresas possíveis, ninguém recebe"
    so_saida = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    assert arquivos.distribuir(ev, [so_saida], da_empresa=True) == ({}, ev), "a consulta de saída não traz nota recebida"
    assert arquivos.distribuir(ev, [um], da_empresa=True) == ({(IE_EMPRESA, "nfe_entrada"): ev}, [])
    de_fora = [("n.xml", nfe(OUTRA, OUTRA, 9)), ("e.xml", evento(OUTRA, arquivos.ler_xml(nfe(OUTRA, OUTRA, 9)).chave))]
    assert arquivos.distribuir(de_fora, [um], da_empresa=True) == ({}, de_fora), "o evento segue a nota, que é de terceiro"


@pytest.mark.parametrize("tipo", ["nfe_saida", "nfe_entrada"])
def test_o_pedido_que_traz_a_nota_leva_o_evento_que_ja_estava_guardado(tmp_path, tipo):
    fazer = saida if tipo == "nfe_saida" else entrada
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, [tipo])
    eventos = [evento(EMPRESA if tipo == "nfe_saida" else OUTRA, arquivos.ler_xml(fazer(n, 1.0)).chave) for n in (1, 5)]
    with abrir_empresa(tmp_path, CTX) as empresa:
        do_1, do_5 = (arquivos.salvar_originais([("e.xml", e)], empresa, alvo, tipo, MES)["guardados"] for e in eventos)
        r = arquivos.salvar_originais([("n.zip", z(fazer(1, 1.0), fazer(2, 2.0)))], empresa, alvo, tipo, MES)
        assert len(r["guardados"]) == 2 and do_1[0] in r["guardados"] and do_5[0] not in r["guardados"]


@pytest.mark.parametrize("texto, guarda", [(f"Tarefa executada. Inscrição Estadual: {IE_EMPRESA}", True), ("Tarefa executada.", False)])
def test_mensagem_so_com_o_evento_de_entrada(cfg, monkeypatch, texto, guarda):
    """Pela caixa do ATF: a mensagem que diz a inscrição guarda o evento na empresa. Sem dizer, nada é dado como respondido."""
    caixa, atualizacoes = CaixaSimulada(cfg), {}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    ev = evento(CLIENTE, arquivos.ler_xml(nfe(CLIENTE, DONO, 1, ie_dest=IE_EMPRESA)).chave)
    caixa.ao_consultar = lambda: caixa.publicar("m1", [("e.xml", ev)], texto=texto)
    robo.processar([linha("A", ORG_A, tipos=["nfe_entrada"])])
    robo._repescar(ler=False)
    portal = Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS / "portal"
    assert [p.read_bytes() for p in portal.rglob("092026/*.xml")] == ([ev] if guarda else [])
    assert guarda or atualizacoes["A"]["status"] == "erro", atualizacoes
