"""Spec 03, seleção pura: casos 03-A, 03-B e 03-F, contraexemplos do revisor C (P1-01 a P1-06) e sequências aleatórias.
Cada caso monta a pasta com os bytes reais e conta as chaves abrindo os arquivos, sem confiar na decisão."""
import gzip
import io
import random
import time
import zipfile
from collections import Counter

import pytest

import arquivos
import selecao as s
from util import IE_EMPRESA, chave, cte, evento, nfe

E, CLI, COMP = "11222333000181", "99888777000166", "2026-09"


def n(i, valor=100.0, data="2026-09-15", **k):
    return nfe(E, CLI, i, ie_emit=IE_EMPRESA, valor=valor, data=data, **k)


def sem_protocolo(xml):
    return xml[:xml.index(b"<protNFe>")] + b"</nfeProc>"


def situacao(xml, codigo, em=""):
    return xml.replace(b"<cStat>100<", (f"<dhRecbto>{em}</dhRecbto>" if em else "").encode() + f"<cStat>{codigo}<".encode())


def montado(xml):
    return xml.replace(b"<infProt>", b"<infProt><verAplic>LOTIVISSE-CONSULTA</verAplic>").replace(b"EMITENTE", b"EMITENTE MONTADO")


def z(*xmls, nomes=None, dia=1):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w") as f:
        for i, x in enumerate(xmls):
            f.writestr(zipfile.ZipInfo((nomes or {}).get(i, f"{i}.xml"), (2026, 10, dia, 0, 0, 0)), x)
    return b.getvalue()


class Pasta:
    """O acervo guarda tudo; a pasta é refeita da decisão, com bytes, como o publicador fará."""

    def __init__(self):
        self.acervo, self.publicados, self.conferencias = {}, (), {}

    def chega(self, dados, servico="nfe_saida"):
        lido = s.ler(dados, "a.zip", servico, COMP, lambda info: E in (info.cnpj_emit, info.cnpj_dest, info.cnpj_rem))
        self.acervo[lido.sha256] = (dados, lido)
        self.decisao = s.receber(self.publicados, lido, self.conferencias)
        self.conferencias |= {i: s.Conferencia(versoes) for i, versoes in self.decisao.em_conferencia.items()}  # como o banco
        self.publicados = self.decisao.publicados
        return self

    def escolher(self, numero, qual):
        """LotiVisse: vale a versão `qual` das que estão em conferência."""
        versoes = self.decisao.em_conferencia[i := f"nota:{chave(E, numero=numero)}"]
        self.conferencias[i] = s.Conferencia(versoes, versoes[qual])
        return self

    def escolher_entre(self, situacoes_vistas):
        """A escolha feita sobre a conferência antiga: a segunda versão vale, e a cancelada não estava na lista."""
        (i, c), = self.conferencias.items()
        vistas = tuple(v for v in c.vistas if v.situacao == "100")
        self.conferencias[i] = s.Conferencia(vistas, vistas[situacoes_vistas[0]])
        return self

    def bytes_na_pasta(self):
        return [lido.xml(p.itens[0]) if p.solto else dados
                for p in self.publicados for dados, lido in (self.acervo[p.origem],)]

    def notas(self):
        """[(número, valor, situação)] de tudo o que o escritório vê."""
        infos = [arquivos.ler_xml(x) for dados in self.bytes_na_pasta() for _, x in arquivos.extrair(dados, "x")]
        return sorted((int(i.chave[25:34]), i.valor, i.situacao) for i in infos if i and not i.evento)

    def numeros(self):
        return [numero for numero, _, _ in self.notas()]

    def formas(self):
        return sorted(("solto" if p.solto else "inteiro", len(p.itens)) for p in self.publicados)


# ---------------------------------------------------------------------------------------------------- 03-A
@pytest.mark.parametrize("modelo", ["55", "65"])
def test_03a_identico_regravado_e_nota_tardia(modelo):
    um, dois, tres = (n(i, modelo=modelo) for i in (1, 2, 3))
    p = Pasta().chega(z(um, dois))
    antes = p.publicados
    assert p.chega(z(um, dois)).publicados == antes
    assert p.chega(z(um, dois, dia=2)).publicados == antes, "mesmas notas em ZIP regravado não trocam o arquivo entregue"
    novo = z(um, dois, tres)
    p.chega(novo)
    assert p.numeros() == [1, 2, 3] and p.bytes_na_pasta() == [novo] and p.decisao.aposentados == antes


# ---------------------------------------------------------------------------------------------------- 03-B
def test_03b_cobertura_parcial_nao_perde_nem_repete_e_avisa_a_que_nao_veio():
    p = Pasta().chega(z(n(1), n(2))).chega(z(n(2), n(3)))
    assert p.numeros() == [1, 2, 3] and p.formas() == [("inteiro", 2), ("solto", 1)]
    assert p.decisao.ausentes == (f"nota:{chave(E, numero=1)}",)
    completo = z(n(1), n(2), n(3))
    assert p.chega(completo).bytes_na_pasta() == [completo], "o lote completo, mesmo sem nota nova, junta os pedaços"


def test_03b_lote_menor_mantem_o_anterior():
    p = Pasta().chega(z(n(1), n(2)))
    antes = p.publicados
    assert p.chega(z(n(1))).publicados == antes and len(p.decisao.ausentes) == 1


def test_03b_divergencia_vai_para_conferencia_e_a_escolha_libera():
    p = Pasta().chega(z(n(1), n(2)))
    outro = z(n(1, 999), n(2), n(3))
    p.chega(outro)
    nota = f"nota:{chave(E, numero=1)}"
    assert p.notas() == [(1, 100.0, "100"), (2, 100.0, "100"), (3, 100.0, "100")]
    assert [i.id for i in p.decisao.em_conferencia[nota]] == [nota, nota]
    assert p.escolher(1, 1).chega(outro).bytes_na_pasta() == [outro] and not p.decisao.em_conferencia
    assert p.chega(z(n(1), n(2), n(4))).notas()[0] == (1, 999.0, "100"), "a versão recusada não volta"


def test_versao_que_ninguem_viu_volta_para_conferencia_com_todas():
    p = Pasta().chega(z(n(1))).chega(z(n(1, 999))).escolher(1, 0).chega(z(n(1, 999)))
    assert not p.decisao.em_conferencia
    p.chega(z(n(1, 555)))
    assert p.notas() == [(1, 100.0, "100")]
    assert len(p.decisao.em_conferencia[f"nota:{chave(E, numero=1)}"]) == 3


def test_a_versao_escolhida_que_chega_com_protocolo_e_aceita():
    p = Pasta().chega(z(n(1))).chega(z(sem_protocolo(n(1, 999)))).escolher(1, 1).chega(z(n(1, 999)))
    assert p.notas() == [(1, 999.0, "100")] and not p.decisao.em_conferencia


def test_a_mesma_divergencia_repetida_continua_em_conferencia_ate_a_escolha():
    p = Pasta().chega(z(n(1))).chega(z(n(1, 999))).chega(z(n(1, 999)))
    assert p.notas() == [(1, 100.0, "100")] and len(p.decisao.em_conferencia) == 1


def test_terceira_versao_antes_da_escolha_nao_tira_a_segunda_da_conferencia():
    p = Pasta().chega(z(n(1))).chega(z(n(1, 999))).chega(z(n(1, 555)))
    assert len(p.decisao.em_conferencia[f"nota:{chave(E, numero=1)}"]) == 3


@pytest.mark.parametrize("cancelada_na_pasta", [False, True])
def test_cancelamento_que_ninguem_viu_nao_some_por_causa_da_escolha(cancelada_na_pasta):
    a, b, a_cancelada = z(n(1)), z(n(1, 999)), z(situacao(n(1), "101"))
    p = Pasta().chega(a).chega(b)
    if cancelada_na_pasta:  # a cancelada entrou no lugar da autorizada; depois a LotiVisse escolhe sem tê-la visto
        p.chega(a_cancelada).escolher_entre((1, 0)).chega(b)
        esperado = (1, 100.0, "101")
    else:
        p.escolher(1, 1).chega(b).chega(a_cancelada)
        esperado = (1, 999.0, "100")
    assert p.notas() == [esperado] and len(p.decisao.em_conferencia) == 1


def test_a_escolha_vence_a_data_do_protocolo_e_a_conferencia_resolvida_nao_volta():
    cedo, tarde = z(situacao(n(1), "110", "2026-09-16T10:00:00")), z(situacao(n(1, 999), "100"))
    depois = z(situacao(n(1), "301", "2026-09-17T10:00:00"))
    p = Pasta().chega(cedo).chega(tarde).chega(depois)
    versoes = p.decisao.em_conferencia.get(f"nota:{chave(E, numero=1)}") or p.conferencias[f"nota:{chave(E, numero=1)}"].vistas
    primeira = next(v for v in versoes if v.situacao == "110")
    p.conferencias[primeira.id] = s.Conferencia((*versoes, *(i for i in p.publicados[0].itens if i not in versoes)), primeira)
    p.chega(cedo)
    assert p.notas() == [(1, 100.0, "110")]
    for outra in (tarde, depois):
        assert p.chega(outra).notas() == [(1, 100.0, "110")] and not p.decisao.em_conferencia


def test_versao_nova_so_na_situacao_ou_dentro_de_um_zip_tambem_volta_para_conferencia():
    nota = f"nota:{chave(E, numero=1)}"
    p = Pasta().chega(z(situacao(n(1), "110"))).chega(z(situacao(n(1), "301"))).escolher(1, 0)
    assert len(p.chega(z(situacao(n(1), "302"))).decisao.em_conferencia[nota]) == 3
    p = Pasta().chega(z(n(1))).chega(z(n(1, 999))).escolher(1, 1)
    assert len(p.chega(z(n(1, 999), n(1, 555))).decisao.em_conferencia[nota]) == 3
    assert p.notas() == [(1, 100.0, "100")], "ninguém conferiu a terceira: a pasta espera"


@pytest.mark.parametrize("qual", [0, 1])
def test_escolha_entre_versoes_que_so_diferem_na_situacao(qual):
    versoes = [z(situacao(n(1), c)) for c in ("110", "301")]
    p = Pasta().chega(versoes[0]).chega(versoes[1])
    assert len(p.decisao.em_conferencia) == 1
    p.escolher(1, qual).chega(versoes[1]).chega(versoes[0])
    assert p.notas() == [(1, 100.0, ("110", "301")[qual])] and not p.decisao.em_conferencia


@pytest.mark.parametrize("qual", [0, 1])
def test_escolha_entre_duas_versoes_do_mesmo_zip_publica_a_escolhida_solta(qual):
    lote = z(n(1), n(1, 999), n(2))
    p = Pasta().chega(lote)
    assert p.numeros() == [2]
    p.escolher(1, qual).chega(lote)
    assert p.notas() == [(1, (100.0, 999.0)[qual], "100"), (2, 100.0, "100")] and not p.decisao.em_conferencia
    antes = p.publicados
    assert p.chega(lote).publicados == antes


def test_03b_arquivo_que_nao_abre():
    inteiro = z(n(1), n(2), n(3))
    for ruim in (inteiro[:-60], b"PK\x03\x04lixo", gzip.compress(inteiro)[:-20]):
        with pytest.raises(s.Ilegivel):
            s.ler(ruim, "a.zip", "nfe_saida", COMP, lambda i: True)


def test_zip_com_membro_danificado_e_ilegivel():
    dados = bytearray(z(n(1), n(2)))
    dados[dados.index(b"<vNF>") + 6] ^= 1  # o conteúdo não confere com o CRC
    with pytest.raises(s.Ilegivel):
        s.ler(bytes(dados), "a.zip", "nfe_saida", COMP, lambda i: True)


# ---------------------------------------------------------------------------------------------------- 03-F
def test_03f_xml_solto_e_depois_zip_e_o_contrario():
    assert Pasta().chega(n(1)).chega(z(n(1), n(2))).numeros() == [1, 2]
    p = Pasta().chega(z(n(1), n(2))).chega(n(1))
    assert p.numeros() == [1, 2] and p.formas() == [("inteiro", 2)]


@pytest.mark.parametrize("ordem", [(0, 1), (1, 0)])
def test_03f_cancelamento_antes_ou_depois_da_nota(ordem):
    ev = evento(E, chave(E, numero=1)).replace(b"2026-09-20T", b"2026-10-02T")  # cancelada no mês seguinte
    lotes = (z(n(1), n(2)), z(ev))
    p = Pasta()
    for i in ordem:
        p.chega(lotes[i])
    assert p.numeros() == [1, 2] and sum(len(x.itens) for x in p.publicados) == 3 and not p.decisao.ausentes
    completo = z(n(1), n(2), ev.replace(b"\n", b""))  # o mesmo evento com outra formatação
    assert p.chega(completo).bytes_na_pasta() == [completo]


# ---------------------------------------------------------------------------------- contraexemplos do revisor C
def test_nota_que_ganha_protocolo_substitui_e_nunca_volta():
    p = Pasta().chega(z(sem_protocolo(n(1)))).chega(z(n(1)))
    assert p.notas() == [(1, 100.0, "100")]
    assert p.chega(z(sem_protocolo(n(1)))).notas() == [(1, 100.0, "100")]


def test_nota_melhor_presa_num_zip_desmonta_o_zip():
    p = Pasta().chega(z(sem_protocolo(n(1)), n(2))).chega(z(n(1), n(3)))
    assert p.notas() == [(1, 100.0, "100"), (2, 100.0, "100"), (3, 100.0, "100")]
    assert all(x.solto for x in p.publicados)
    assert sem_protocolo(n(1)) not in p.bytes_na_pasta() and n(2) in p.bytes_na_pasta(), "soltos com os bytes originais"


@pytest.mark.parametrize("antes, depois, fica", [
    (situacao(n(1), "100"), situacao(n(1), "101"), "101"),
    (situacao(n(1), "101"), situacao(n(1), "100"), "101"),
    (situacao(n(1), "110", "2026-09-15T10:00:00-03:00"), situacao(n(1), "100", "2026-09-15T11:00:00-03:00"), "100"),
])
def test_situacao_do_protocolo(antes, depois, fica):
    p = Pasta().chega(z(antes)).chega(z(depois))
    assert p.notas() == [(1, 100.0, fica)] and not p.decisao.em_conferencia


def test_situacoes_sem_como_decidir_vao_para_conferencia():
    p = Pasta().chega(z(situacao(n(1), "110"))).chega(z(n(1)))
    assert p.notas() == [(1, 100.0, "110")] and len(p.decisao.em_conferencia) == 1


def test_mesma_nota_em_dois_servicos_aparece_uma_vez():
    propria = nfe(E, E, 1, ie_emit=IE_EMPRESA, ie_dest=IE_EMPRESA)
    p = Pasta().chega(z(propria, n(2)), "nfe_saida").chega(z(propria, nfe(CLI, E, 7)), "nfe_entrada")
    assert p.numeros() == [1, 2, 7] and not p.decisao.ausentes, "saída não falta num lote de entrada"
    ct = cte("33444555000177", E, 9, cnpj_rem=E)
    assert Pasta().chega(z(ct), "cte_rem").chega(z(ct), "cte_dest").formas() == [("inteiro", 1)]


def test_lote_so_de_notas_novas_sai_inteiro():
    novos = z(*(n(i) for i in range(3, 43)))
    p = Pasta().chega(z(n(1), n(2))).chega(novos)
    assert p.formas() == [("inteiro", 2), ("inteiro", 40)] and novos in p.bytes_na_pasta()


def test_primeiro_zip_com_repeticao_ou_nota_de_outro_mes_nao_trava():
    p = Pasta().chega(z(z(n(1)), n(1), n(2), nomes={0: "sub.zip"}))
    assert p.numeros() == [1, 2]
    p = Pasta().chega(z(n(1), n(3, data="2026-08-31")))
    assert p.numeros() == [1], "nota de agosto não entra na pasta de setembro"


def test_duas_versoes_dentro_do_mesmo_zip():
    p = Pasta().chega(z(n(1), n(1, 999), n(2)))
    assert p.numeros() == [2] and len(p.decisao.em_conferencia) == 1
    versoes = p.decisao.em_conferencia[f"nota:{chave(E, numero=1)}"]
    assert len(versoes) == 2


def test_anexo_que_nao_e_xml_nao_impede_a_troca_e_xml_sem_chave_nao_some():
    inutilizacao = b'<?xml version="1.0"?><procInutNFe><inutNFe><infInut Id="ID1"/></inutNFe></procInutNFe>'
    p = Pasta().chega(z(n(1), inutilizacao, b"leia-me 1", nomes={2: "LEIAME.txt"}))
    completo = z(n(1), n(2), inutilizacao, b"leia-me 2", nomes={3: "LEIAME.txt"})
    assert p.chega(completo).bytes_na_pasta() == [completo]
    p.chega(z(n(1), n(2), n(3)))
    assert p.numeros() == [1, 2, 3] and any(inutilizacao in arquivos_do(d) for d in p.bytes_na_pasta())


def arquivos_do(dados):
    return [x for _, x in arquivos.extrair(dados, "x")]


def test_original_do_fisco_toma_o_lugar_do_xml_montado_sem_conferencia():
    p = Pasta().chega(montado(n(1, modelo="65")), "nfce_monitor").chega(z(n(1, modelo="65"), n(2, modelo="65")), "nfce")
    assert p.numeros() == [1, 2] and p.formas() == [("inteiro", 2)] and not p.decisao.em_conferencia
    antes = p.publicados
    assert p.chega(montado(n(1, modelo="65")), "nfce_monitor").publicados == antes


def test_nota_de_outra_empresa_no_mesmo_zip_nao_entra_na_pasta():
    p = Pasta().chega(z(n(1), nfe("33444555000177", CLI, 8)))
    assert p.numeros() == [1] and p.decisao.publicados[0].solto


def test_xml_montado_de_novo_vale_a_ultima_geracao_sem_conferencia():
    antes, depois = montado(n(1)), montado(n(1)).replace(b"EMITENTE MONTADO", b"EMITENTE MONTADO 2")
    p = Pasta().chega(antes, "nfce_monitor").chega(depois, "nfce_monitor")
    assert p.bytes_na_pasta() == [depois] and not p.decisao.em_conferencia


@pytest.mark.parametrize("ordem", [(0, 1), (1, 0)])
def test_repeticao_dentro_do_zip_fica_com_a_melhor_versao(ordem):
    versoes = (sem_protocolo(n(1)), n(1))
    assert Pasta().chega(z(*(versoes[i] for i in ordem))).notas() == [(1, 100.0, "100")]


def test_sequencia_do_evento_com_ou_sem_zero_a_esquerda_e_o_mesmo_evento():
    um = evento(E, chave(E, numero=1))
    um = um if b"<nSeqEvento>" in um else um.replace(b"</tpEvento>", b"</tpEvento><nSeqEvento>1</nSeqEvento>", 1)
    ids = [tuple(s.ler(z(x), "a.zip", "nfe_saida", COMP, lambda i: True).itens)
           for x in (um, um.replace(b"<nSeqEvento>1<", b"<nSeqEvento>01<"), um.replace(b"<nSeqEvento>1<", b"<nSeqEvento>2<"))]
    assert ids[0] == ids[1] != ids[2]


def test_limites_de_abertura(monkeypatch):
    fundo = n(1)
    for _ in range(8):
        fundo = z(fundo, nomes={0: "dentro.zip"})
    monkeypatch.setattr(arquivos, "_MAX_TAMANHO_XML", 2000)  # limite de 10.000 bytes por arquivo
    for dados in (fundo, z(b"<a>" + b"x" * 11_000 + b"</a>"), gzip.compress(b"<a>" + b"x" * 11_000 + b"</a>")):
        with pytest.raises(s.Ilegivel):
            s.ler(dados, "a.zip", "nfe_saida", COMP, lambda i: True)


def test_toda_decisao_passa_pela_conferencia_final(monkeypatch):
    p = Pasta().chega(z(n(1), n(2)))
    monkeypatch.setattr(s, "_completar_com_soltos", lambda *_: [])  # defeito futuro na regra
    with pytest.raises(s.SelecaoInconsistente):
        p.chega(z(n(2), n(3)))


# --------------------------------------------------------------------------------------------- qualquer sequência
def test_sequencias_aleatorias_nunca_repetem_perdem_nem_pioram():
    """Oráculo próprio: guarda a melhor versão vista de cada nota e compara com o que se lê dos arquivos da pasta."""
    r = random.Random(20261223)
    versoes = {i: (sem_protocolo(n(i)), n(i)) for i in range(1, 6)}
    for _ in range(400):
        p, melhor = Pasta(), {}
        for _ in range(r.randint(2, 6)):
            lote = {i: r.choice((0, 1, 1)) for i in r.sample(range(1, 6), r.randint(1, 5))}
            xmls = [versoes[i][v] for i, v in lote.items()]
            if r.random() < 0.15:
                xmls.append(xmls[0])  # repetição interna
            if r.random() < 0.15:
                xmls.append(n(9, data="2026-08-31"))
            p.chega(z(*xmls, dia=r.randint(1, 28)))
            for i, v in lote.items():
                melhor[i] = max(melhor.get(i, 0), v)
            assert Counter(p.numeros()) == Counter(melhor.keys())
            assert {i: int(sit == "100") for i, _, sit in p.notas()} == melhor


def test_conferencia_final_recusa_decisao_errada():
    a, b = s.Item("nota:1", "x"), s.Item("nota:2", "y")
    pub = lambda *itens: s.Publicado("o", "nfe_saida", False, itens)  # noqa: E731
    for antes, depois in (((pub(a, b),), (pub(a),)), ((pub(a),), (pub(a), pub(a, b))),
                          ((pub(a),), (pub(s.Item("nota:1", "x", s.SEM_PROTOCOLO)),))):
        with pytest.raises(s.SelecaoInconsistente):
            s._conferir(antes, s.Decisao(depois, (), {}, ()), {})


def test_conferencia_de_versoes_que_vieram_juntas_mostra_tambem_a_que_ja_estava_na_pasta():
    p = Pasta().chega(z(n(1))).chega(z(n(1, 200), n(1, 300)))
    [vistas] = p.decisao.em_conferencia.values()
    assert len(vistas) == 3 and p.numeros() == [1]


def test_so_a_nfce_guarda_o_valor_e_ele_nao_faz_versao_nova():
    com, sem = (s._item(x, arquivos.ler_xml(x)) for x in (nfe("11222333000181", "", 1, modelo="65"), nfe("11222333000181", "99888777000166", 1)))
    assert (com.valor, com.para_banco()["valor"]) == (100.0, 100.0) and sem.valor is None and "valor" not in sem.para_banco()
    assert s.do_banco({k: v for k, v in com.para_banco().items() if k != "valor"}) == com == s.do_banco(com.para_banco())


def test_mes_com_milhares_de_notas_soltas_ainda_e_calculado_na_hora():
    """O monitor traz uma nota por arquivo. Com buscas em lista, estas 50 levavam 15 segundos."""
    def solta(n):
        item = s.Item(f"nota:{n:044d}", f"{n:064x}", s.MONTADO, "100", "2026-09-10")
        return s.Lido(f"{n:064x}", "nfce", {item.id: item}, {}, {}, 0, 0, ())
    publicados = tuple(s.Publicado(x.sha256, x.servico, False, tuple(x.itens.values())) for x in map(solta, range(3000)))
    inicio = time.process_time()
    for n in range(3000, 3050):
        publicados = s.receber(publicados, solta(n)).publicados
    assert len(publicados) == 3050 and time.process_time() - inicio < 5
