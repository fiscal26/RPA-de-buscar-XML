"""Spec 06, R48: evento de cancelamento conhecido que chega ANTES da nota. Acervo do servidor (salvar_originais) e
distribuição por empresa. Oráculo próprio: abre os bytes da pasta e conta notas, eventos e totais. Dados fictícios."""
import io
import zipfile
from pathlib import Path

import pytest

import arquivos
import atf_pb
import robo_xml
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
    sem_cnpj = arquivos.Alvo(IE_EMPRESA, "", ["nfe_entrada"])
    assert not arquivos.distribuir_por_empresa([("e.xml", _cancelada(1, dest))], [sem_cnpj])[0], "sem o CNPJ, não há como saber"


def test_evento_sozinho_so_vira_entrada_quando_se_sabe_de_quem_e_a_resposta():
    ev = [("e.xml", _cancelada(1))]
    um, dois = (arquivos.Alvo(ie, cnpj, ["nfe_entrada"]) for ie, cnpj in ((IE_EMPRESA, EMPRESA), ("160999999", "11444777000161")))
    assert arquivos.distribuir(ev, [um]) == ({}, ev), "sem saber de quem é a resposta, ninguém recebe"
    assert arquivos.distribuir(ev, [um, dois], da_empresa=True) == ({}, ev), "com duas empresas possíveis, ninguém recebe"
    so_saida = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_saida"])
    assert arquivos.distribuir(ev, [so_saida], da_empresa=True) == ({}, ev), "a consulta de saída não traz nota recebida"
    assert arquivos.distribuir(ev, [um], da_empresa=True) == ({(IE_EMPRESA, "nfe_entrada"): ev}, [])
    propria = [("e.xml", evento(EMPRESA, arquivos.ler_xml(saida(1, 1.0)).chave))]
    assert arquivos.distribuir(propria, [um], da_empresa=True) == ({}, propria), "de nota que ela mesma emitiu, não é entrada"
    k = arquivos.ler_xml(entrada(1, 1.0)).chave
    nfce = [("e.xml", evento(OUTRA, k[:20] + "65" + k[22:]))]
    assert arquivos.distribuir(nfce, [um], da_empresa=True) == ({}, nfce), "cancelamento de NFC-e não é de NF-e de entrada"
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


def test_pedido_novo_nao_leva_o_arquivo_antigo_que_tem_a_mesma_nota(tmp_path):
    alvo = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_entrada"])
    with abrir_empresa(tmp_path, CTX) as empresa:
        antigo = arquivos.salvar_originais([("a.zip", z(entrada(1, 1.0), entrada(3, 3.0)))], empresa, alvo, "nfe_entrada", MES)["guardados"]
        novo = arquivos.salvar_originais([("n.zip", z(entrada(1, 1.0), entrada(2, 2.0)))], empresa, alvo, "nfe_entrada", MES)["guardados"]
    assert len(antigo) == len(novo) == 1 and antigo != novo


def test_nota_cancelada_nao_volta_a_contar_quando_a_lotivisse_escolhe_a_versao(tmp_path):
    """As duas versões estão só em conferência; o cancelamento está sozinho na pasta da empresa."""
    alvo, v1, v2 = arquivos.Alvo(IE_EMPRESA, EMPRESA, ["nfe_entrada"]), entrada(1, 111.11), entrada(1, 99.0)
    chave = arquivos.ler_xml(v1).chave
    with abrir_empresa(tmp_path, CTX) as empresa:
        r = arquivos.salvar_originais([("e.xml", evento(OUTRA, chave))], empresa, alvo, "nfe_entrada", MES,
                                      versoes_a_conferir=[("1.xml", v1), ("2.xml", v2)],
                                      ja_decididas=lambda d: {c: (arquivos.ler_xml(v1), v1) for c in d})
    assert (r["notas"], r["valor"]) == (0, 0.0), r


COM_IE = f"Tarefa executada. Inscrição Estadual: {IE_EMPRESA}"


def _pela_caixa(cfg, monkeypatch, tipos, *leituras, cnpj=DONO):
    """Roda o pedido com a caixa do ATF simulada: `leituras` são as mensagens que cada leitura encontra a mais."""
    caixa, atualizacoes = CaixaSimulada(cfg), {}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    fila = [list(m) for m in leituras]
    listar, n = caixa.listar_mensagens, iter(range(100))

    def ler(**k):
        for anexo, texto in (fila.pop(0) if fila and caixa.consultas else []):  # só depois do pedido
            caixa.publicar(f"m{next(n)}", [anexo], texto=texto)
        return listar(**k)
    caixa.listar_mensagens = ler
    robo.processar([{**linha("A", ORG_A, tipos=[tipos] if isinstance(tipos, str) else tipos), "cnpj": cnpj}])
    try:
        robo._repescar()
    except SystemExit:
        pass  # como hoje: faltando resposta do ATF na última leitura, o robô para e a VPS o religa
    pasta = Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS
    portal = pasta / "portal"
    na_empresa = sorted(arquivos.ler_xml(x).evento for p in portal.rglob("092026/*") if p.is_file()
                        for _, x in arquivos.extrair(p.read_bytes(), p.name))
    fora = [p.name for area in ("_nao_identificados", "_sem_empresa") for p in (pasta / area).rglob("*") if p.is_file()]
    return atualizacoes["A"], na_empresa, fora


def _mensagens(tipo):
    a, b = (DONO, CLIENTE) if tipo == "nfe_saida" else (CLIENTE, DONO)
    ies = {"ie_emit": IE_EMPRESA} if tipo == "nfe_saida" else {"ie_dest": IE_EMPRESA}
    n1, n2 = nfe(a, b, 1, valor=100, **ies), nfe(a, b, 2, valor=50, **ies)
    return (("e.xml", evento(a, arquivos.ler_xml(n1).chave)), COM_IE), (("n.zip", z(n1, n2)), COM_IE)


@pytest.mark.parametrize("tipo", ["nfe_saida", "nfe_entrada"])
@pytest.mark.parametrize("ordem", ["evento e depois notas", "mesma leitura, evento primeiro", "mesma leitura, notas primeiro"])
def test_cancelamento_em_mensagem_propria_nao_encerra_a_consulta(cfg, monkeypatch, tipo, ordem):
    ev, notas = _mensagens(tipo)
    leituras = {"evento e depois notas": ([ev], [notas]), "mesma leitura, evento primeiro": ([ev, notas],),
                "mesma leitura, notas primeiro": ([notas, ev],)}[ordem]
    tarefa, na_empresa, fora = _pela_caixa(cfg, monkeypatch, tipo, *leituras)
    assert (tarefa["status"], tarefa["detalhes"][tipo]["notas"], tarefa["detalhes"][tipo]["valor"]) == ("concluido", 1, 50.0), tarefa
    assert na_empresa == [False, False, True] and not fora


@pytest.mark.parametrize("tipo", ["nfe_saida", "nfe_entrada"])
def test_so_o_cancelamento_fica_guardado_e_o_pedido_diz_que_faltam_as_notas(cfg, monkeypatch, tipo):
    ev, _ = _mensagens(tipo)
    tarefa, na_empresa, fora = _pela_caixa(cfg, monkeypatch, tipo, [ev])
    assert tarefa["status"] == "erro" and "sem as notas; o arquivo ficou guardado" in tarefa["detalhes"][tipo]["mensagem"], tarefa
    assert na_empresa == [True] and not fora


SEM_DONO = "Tarefa executada."


@pytest.mark.parametrize("texto", [COM_IE, SEM_DONO])
@pytest.mark.parametrize("cnpj", [DONO, ""])
@pytest.mark.parametrize("ordem", ["evento antes", "juntos", "evento por último"])
def test_com_entrada_e_saida_no_mesmo_pedido_o_cancelamento_segue_a_nota(cfg, monkeypatch, texto, cnpj, ordem):
    """Os dois tipos usam a mesma tela do ATF: a mensagem só com o evento pode não dizer de qual consulta é."""
    (evento_1, _), (notas, _) = _mensagens("nfe_entrada")
    de_saida = ("s.xml", nfe(DONO, CLIENTE, 7, valor=30, ie_emit=IE_EMPRESA))
    ev, *resto = (evento_1, texto), (notas, COM_IE), (de_saida, COM_IE)
    leituras = {"evento antes": ([ev], resto), "juntos": ([ev, *resto],), "evento por último": ([*resto, ev],)}[ordem]
    tarefa, na_empresa, _ = _pela_caixa(cfg, monkeypatch, ["nfe_saida", "nfe_entrada"], *leituras, cnpj=cnpj)
    d = tarefa["detalhes"]
    assert tarefa["status"] == "concluido", tarefa
    assert [(d[t]["notas"], d[t]["valor"]) for t in ("nfe_entrada", "nfe_saida")] == [(1, 50.0), (1, 30.0)], d
    assert na_empresa == [False, False, False, True]


@pytest.mark.parametrize("cnpj, texto", [(DONO, SEM_DONO), ("", COM_IE), ("", SEM_DONO)])
def test_cancelamento_sem_dono_e_sem_a_nota_vai_para_conferencia(cfg, monkeypatch, cnpj, texto):
    (anexo, _), _ = _mensagens("nfe_entrada")
    tarefa, na_empresa, fora = _pela_caixa(cfg, monkeypatch, "nfe_entrada", [(anexo, texto)], cnpj=cnpj)
    assert tarefa["status"] == "erro" and na_empresa == [] and len(fora) == 1


def test_zip_so_com_cancelamentos_de_donos_diferentes(cfg, monkeypatch):
    """Só o que casa com uma nota entra na empresa. O arquivo inteiro fica para conferência."""
    (_, ev), _ = _mensagens("nfe_entrada")[0]
    alheio = evento(CLIENTE, arquivos.ler_xml(nfe(CLIENTE, "99999999000191", 88)).chave)
    leituras = ([(("e.zip", z(ev, alheio)), SEM_DONO)], [_mensagens("nfe_entrada")[1]])
    tarefa, na_empresa, fora = _pela_caixa(cfg, monkeypatch, "nfe_entrada", *leituras)
    assert (tarefa["status"], tarefa["detalhes"]["nfe_entrada"]["valor"]) == ("concluido", 50.0), tarefa
    assert na_empresa == [False, False, True] and len(fora) == 1


def test_cancelamento_de_nota_de_outro_mes_nao_entra_no_mes_pedido(cfg, monkeypatch):
    k = arquivos.ler_xml(nfe(CLIENTE, DONO, 1, ie_dest=IE_EMPRESA)).chave
    agosto = evento(CLIENTE, k[:4] + "08" + k[6:])
    tarefa, na_empresa, fora = _pela_caixa(cfg, monkeypatch, "nfe_entrada", [(("e.xml", agosto), COM_IE)])
    assert tarefa["status"] == "erro" and na_empresa == [] and len(fora) == 1


def _interromper(cfg, monkeypatch, onde):
    """Para o robô depois de ler o evento: `onde` é o que falha a seguir."""
    ev, _ = _mensagens("nfe_entrada")
    caixa, atualizacoes = CaixaSimulada(cfg), {}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    listar, vez = caixa.listar_mensagens, iter(range(100))
    cfg["atf"]["leituras_mensagens"] = 2

    def ler(**k):
        if caixa.consultas and next(vez) == 1 and onde != "queda":
            raise onde("interrompido de propósito")
        return listar(**k)
    caixa.listar_mensagens = ler
    caixa.ao_consultar = lambda: caixa.publicar("m0", [ev[0]], texto=ev[1])
    try:
        robo.processar([{**linha("A", ORG_A, tipos=["nfe_entrada"]), "cnpj": DONO}])
    except (SystemExit, Exception) as e:  # noqa: BLE001
        assert "interrompido" in str(e) or isinstance(e, SystemExit), e
    pasta = Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS
    return [arquivos.ler_xml(p.read_bytes()).evento for p in pasta.rglob("*") if p.is_file() and p.suffix == ".xml"]


@pytest.mark.parametrize("onde", ["queda", atf_pb.SessaoExpirada, atf_pb.MensagensIndisponiveis])
def test_interrompido_depois_do_cancelamento_ele_ja_esta_em_disco(cfg, monkeypatch, onde):
    """"queda": a primeira passada termina e o robô não chega à releitura final."""
    assert _interromper(cfg, monkeypatch, onde) == [True]


def test_reserva_perdida_depois_do_cancelamento_guarda_para_conferencia(cfg, monkeypatch):
    (ev, texto), _ = _mensagens("nfe_entrada")
    caixa = CaixaSimulada(cfg)
    robo = robo_com_caixa(cfg, monkeypatch, caixa, {})
    caixa.ao_consultar = lambda: caixa.publicar("m0", [ev], texto=texto)
    ler, valida = caixa.ler_consulta, [True]

    def perder(*a):
        valida[0] = False
        return ler(*a)
    caixa.ler_consulta = perder
    monkeypatch.setattr(robo.portal, "atualizar_tarefa_reservada", lambda tarefa, dados: valida[0])
    robo.processar([{**linha("A", ORG_A, tipos=["nfe_entrada"]), "cnpj": DONO}])
    pasta = Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS
    assert [p for p in pasta.rglob("*.xml")] == [p for p in (pasta / "_nao_identificados").rglob("*.xml")] != []


def test_cancelamento_lido_numa_sessao_que_caiu_na_releitura_nao_entra_na_empresa(cfg, monkeypatch):
    """A sessão que cai pode ter trocado de login: o que veio nela só entra depois de alguém conferir."""
    (ev, texto), _ = _mensagens("nfe_entrada")
    caixa, atualizacoes = CaixaSimulada(cfg), {}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    robo.processar([{**linha("A", ORG_A, tipos=["nfe_entrada"]), "cnpj": DONO}])
    for m in ("m0", "m1"):
        caixa.publicar(m, [ev], texto=texto)
    ler, vez = caixa.ler_consulta, iter(range(9))

    def cair(*a):
        if next(vez):
            raise atf_pb.SessaoExpirada("caiu de propósito")
        return ler(*a)
    caixa.ler_consulta = cair
    with pytest.raises(SystemExit):
        robo._repescar()
    pasta = Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS
    assert atualizacoes["A"]["status"] == "erro"
    assert [p for p in pasta.rglob("*.xml")] == [p for p in (pasta / "_nao_identificados").rglob("*.xml")] != []


@pytest.mark.parametrize("texto", [SEM_DONO, "Inscrição Estadual: 160999995"])
def test_cancelamento_que_so_chega_na_releitura_de_empresa_ja_terminada_fica_para_conferencia(cfg, monkeypatch, texto):
    outra_ie, outra = "160999995", "11444777000161"
    notas_b = [nfe(CLIENTE, outra, n, valor=v, ie_dest=outra_ie) for n, v in ((11, 30), (12, 7))]
    ev = evento(CLIENTE, arquivos.ler_xml(notas_b[0]).chave)
    caixa, atualizacoes = CaixaSimulada(cfg), {}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    caixa.ao_consultar = lambda: len(caixa.consultas) == 2 and caixa.publicar("b", [("b.zip", z(*notas_b))], texto=f"Inscrição Estadual: {outra_ie}")
    base = {"tipos": ["nfe_entrada"]}
    robo.processar([{**linha("A", ORG_A, **base), "cnpj": DONO}, {**linha("B", ORG_A, **base), "ie": outra_ie, "cnpj": outra}])
    assert atualizacoes["B"]["status"] == "concluido" and "status" not in atualizacoes["A"]
    caixa.publicar("e", [("e.xml", ev)], texto=texto)
    caixa.publicar("a", [_mensagens("nfe_entrada")[1][0]], texto=COM_IE)
    robo._repescar()
    assert atualizacoes["A"]["status"] == "concluido"
    conferir = Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS / "_nao_identificados"
    assert [p.read_bytes() for p in conferir.rglob("*.xml")] == [ev]


def test_cancelamento_repetido_de_empresa_ja_terminada_nao_vai_para_conferencia(cfg, monkeypatch):
    outra_ie, outra = "160999995", "11444777000161"
    notas_b = [nfe(CLIENTE, outra, n, valor=v, ie_dest=outra_ie) for n, v in ((11, 30), (12, 7))]
    ev = evento(CLIENTE, arquivos.ler_xml(notas_b[0]).chave)
    caixa, atualizacoes = CaixaSimulada(cfg), {}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    caixa.ao_consultar = lambda: len(caixa.consultas) == 2 and caixa.publicar("b", [("b.zip", z(*notas_b, ev))], texto=f"Inscrição Estadual: {outra_ie}")
    base = {"tipos": ["nfe_entrada"]}
    robo.processar([{**linha("A", ORG_A, **base), "cnpj": DONO}, {**linha("B", ORG_A, **base), "ie": outra_ie, "cnpj": outra}])
    caixa.publicar("e", [("e.xml", ev)], texto=SEM_DONO)
    caixa.publicar("a", [_mensagens("nfe_entrada")[1][0]], texto=COM_IE)
    robo._repescar()
    assert atualizacoes["B"]["detalhes"]["nfe_entrada"]["valor"] == 7.0 and atualizacoes["A"]["status"] == "concluido"
    assert not list((Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS / "_nao_identificados").rglob("*.xml"))


def test_trava_ocupada_ao_guardar_o_cancelamento_espera_a_releitura(cfg, monkeypatch):
    original, recusas = robo_xml.Executor._salvar_originais, []

    def ocupada(self, t, tipo, baixados, **k):
        if not recusas:
            recusas.append(tipo)
            raise robo_xml.entrega_drive.PublicacaoOcupada("ocupada de propósito")
        return original(self, t, tipo, baixados, **k)
    monkeypatch.setattr(robo_xml.Executor, "_salvar_originais", ocupada)
    ev, notas = _mensagens("nfe_entrada")
    tarefa, na_empresa, _ = _pela_caixa(cfg, monkeypatch, "nfe_entrada", [ev], [notas])
    assert recusas and tarefa["status"] == "concluido" and tarefa["detalhes"]["nfe_entrada"]["valor"] == 50.0, tarefa
    assert na_empresa == [False, False, True]


def test_cancelamento_em_mensagem_com_anexo_que_nao_baixou_vai_para_conferencia(cfg, monkeypatch):
    """O anexo que faltou pode ser justamente o das notas: a mensagem não é tomada como só cancelamento."""
    (ev, texto), _ = _mensagens("nfe_entrada")
    caixa, atualizacoes = CaixaSimulada(cfg), {}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    caixa.ao_consultar = lambda: caixa.publicar("m0", [ev], texto=texto, faltou_anexo=True)
    robo.processar([{**linha("A", ORG_A, tipos=["nfe_entrada"]), "cnpj": DONO}])
    with pytest.raises(SystemExit):
        robo._repescar()
    pasta = Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS
    assert atualizacoes["A"]["status"] == "erro"
    assert [p for p in pasta.rglob("*.xml")] == [p for p in (pasta / "_nao_identificados").rglob("*.xml")] != []


def test_cancelamento_que_serve_a_duas_inscricoes_do_mesmo_cnpj_nao_vai_para_nenhuma(cfg, monkeypatch):
    (ev, _), _ = _mensagens("nfe_saida")
    caixa, atualizacoes = CaixaSimulada(cfg), {}
    robo = robo_com_caixa(cfg, monkeypatch, caixa, atualizacoes)
    caixa.ao_consultar = lambda: len(caixa.consultas) == 2 and caixa.publicar("m0", [ev], texto=SEM_DONO)
    base = {**linha("A", ORG_A, tipos=["nfe_saida"]), "cnpj": DONO}
    robo.processar([base, {**linha("B", ORG_A, tipos=["nfe_saida"]), "cnpj": DONO, "ie": "160999995", "codigo": "8"}])
    with pytest.raises(SystemExit):
        robo._repescar()
    pasta = Path(cfg["pastas"]["destino"]) / PASTA_CONTEXTOS
    assert [t["status"] for t in atualizacoes.values()] == ["erro", "erro"]
    assert [p for p in pasta.rglob("*.xml")] == [p for p in (pasta / "_nao_identificados").rglob("*.xml")] != []
