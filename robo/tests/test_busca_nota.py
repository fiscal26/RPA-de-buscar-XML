"""PO-78-47: a nota que o escritório manda procurar, pelo número (NFC-e e NF-e emitidas) ou pela chave (recebidas). Dados fictícios, sem rede."""
from datetime import date

import pytest

import nfce
import nfe
import nfe_emitidas
import robo_xml
import test_nfe_emitidas as emit
from nfe_exemplo import chave as chave_recebida, contexto_recebidas, doczip, proc_nfe, res_nfe, ret_dist
from test_nfce import CNPJ, ORG, SvrsFalsa, chave
from test_nfe import AmbienteFalso, _cliente as _cliente_nfe, _pfx, certificado, chaves  # noqa: F401
from test_spec05_repro import SvrsSeries, _cliente

DE, ATE = 2150, 2500


def _pedido(numero, serie="001", i="b1"):
    return {"id": i, "serie": serie, "numero": numero, "chave": None}


def _notas(*soltas, serie="001"):
    """A numeração do mês, de 2150 a 2500, e as notas soltas em outros pontos dela."""
    return {(serie, n): chave(n, "2601" if n < 1000 else "2611", serie) for n in [*range(DE, ATE + 1), *soltas]}


class Banco:
    """O que o portal guarda entre as rodadas, com a regra das avulsas da migração 20261231180000."""

    def __init__(self, notas, ref=2400):
        self.svrs, self.notas, self.procuradas = SvrsSeries(notas), {}, set()
        self.serie = {"serie": "001", "chave_referencia": chave(ref), "maior_numero": None, "menor_consultado": None, "vagos": [], "vagos_estado": {}}

    def avulsas(self):
        s = self.serie
        return {n for n in self.procuradas if not (s["maior_numero"] and (s["menor_consultado"] or int(s["chave_referencia"][25:34])) <= n <= s["maior_numero"])}

    def rodada(self, tmp_path, *buscas, limite=5000):
        ref = self.serie["chave_referencia"]
        conhecidas = {n: c for n, c in self.notas.items() if n not in self.avulsas()}
        self.serie["mes_anterior"] = any(n <= int(ref[25:34]) and c[2:6] < ref[2:6] for n, c in conhecidas.items())
        r = nfce.monitorar(_cliente(self.svrs, limite), {"nome": "Loja", "cnpj": CNPJ, "danfe": False, "series": [dict(self.serie)], "conhecidos": {"001": list(conhecidas)},
                                                         "buscas": [_pedido(n) for n in buscas]}, tmp_path, {}).para_portal()
        self.procuradas |= set(buscas)
        self.notas.update((n["numero"], n["chave"]) for n in r["notas"])
        self.serie.update(r["series"][0])
        return r


@pytest.mark.parametrize("solta", [5, 1700, 2600, 9000])
def test_a_nota_procurada_fora_da_faixa_nao_muda_a_busca_do_robo(tmp_path, solta):
    """O mesmo acervo, com e sem a busca: as consultas seguintes, os vagos e os cursores são os mesmos, e nada fica para trás."""
    com, sem = (Banco(_notas(solta)) for _ in range(2))
    for banco in (com, sem):
        banco.rodada(tmp_path)
        assert solta not in banco.notas
    antes, faixa = len(com.svrs.pedidos), dict(sem.serie)
    r = com.rodada(tmp_path, solta)
    sem.rodada(tmp_path)
    assert com.notas[solta] == com.svrs.notas["001", solta]
    achada = next(n for n in r["notas"] if n["numero"] == solta)
    assert (achada["situacao"], achada["reaproveitada"], r["buscas"]) == ("autorizada", False, [])
    assert "1 NFC-e nova(s)" in r["mensagem"]
    for _ in range(3):
        com.rodada(tmp_path), sem.rodada(tmp_path)
    assert {k: com.serie[k] for k in ("maior_numero", "menor_consultado", "vagos")} == {k: sem.serie[k] for k in ("maior_numero", "menor_consultado", "vagos")}
    assert com.serie["maior_numero"] == faixa["maior_numero"] == ATE
    assert len(com.svrs.pedidos) - antes == len(sem.svrs.pedidos) - antes + 2, "a busca custa duas consultas: a chave e a situação"
    # a numeração chega até ela: as do meio aparecem, e ela passa a contar como as outras
    if solta == 2600:
        for n in range(ATE + 1, 2611):
            com.svrs.notas["001", n] = chave(n)
        com.rodada(tmp_path)
        assert set(range(ATE + 1, 2611)) <= set(com.notas) and com.serie["maior_numero"] == 2610 and not com.avulsas()


def test_a_nota_num_numero_vago_da_faixa_deixa_de_ser_vaga(tmp_path):
    notas = _notas()
    del notas["001", 2300]
    banco = Banco(notas)
    banco.rodada(tmp_path)
    assert banco.serie["vagos"] == [2300]
    banco.svrs.notas["001", 2300] = chave(2300)
    r = banco.rodada(tmp_path, 2300)
    nota = next(n for n in r["notas"] if n["numero"] == 2300)
    assert (nota["situacao"], nota["reaproveitada"]) == ("autorizada", True)
    assert banco.serie["vagos"] == [] and "2300" not in banco.serie["vagos_estado"]
    assert len([c for c in banco.svrs.pedidos if c == chave(2300)]) == 1, "a situação é consultada uma vez só"


def test_a_nota_achada_dentro_de_um_salto_reabre_as_vizinhas(tmp_path):
    notas = _notas()
    for n in range(2160, 2460):  # cada lado que sobra ainda é um salto: sem reabrir, as vizinhas não voltariam
        del notas["001", n]
    banco = Banco(notas, ref=2480)
    for _ in range(3):
        banco.rodada(tmp_path)
    assert banco.serie["vagos_estado"]["2301"] == {"salto": True}
    for n in (2300, 2301):
        banco.svrs.notas["001", n] = chave(n)
    banco.rodada(tmp_path, 2300)
    assert 2301 in banco.notas


@pytest.mark.parametrize("cstat,desfecho", [("217", "nao_existe"), ("613", "sem_chave"), ("562", "sem_chave"), ("526", "recusada"), ("999", "inconclusiva"), ("108", "inconclusiva")])
def test_o_que_a_sefaz_respondeu_da_nota_que_nao_veio(tmp_path, cstat, desfecho):
    banco = Banco(_notas())
    banco.rodada(tmp_path)
    banco.svrs.forcado["001", 7000] = cstat
    r = banco.rodada(tmp_path, 7000)
    assert [(b["id"], b["desfecho"]) for b in r["buscas"]] == [("b1", desfecho)]
    assert r["buscas"][0]["motivo"].startswith(cstat)
    assert r["status"] == "ok" and 7000 not in banco.notas and 7000 not in banco.serie["vagos"]


def test_servico_fora_do_ar_nao_conta_como_tentativa_sem_resposta(tmp_path):
    """Duas buscas sem resposta, e o serviço para de vez: só o que a SEFAZ respondeu antes vale."""
    class Cai(SvrsSeries):
        def post(self, *a, **k):
            if len(self.pedidos) >= 3:
                self.forcado = {(s, n): "999" for s in ("001", "009") for n in (2400, 7000, 7001, 7002, 7003, 8000)}
            return super().post(*a, **k)
    empresa = {"nome": "Loja", "cnpj": CNPJ, "danfe": False, "series": [{"serie": "001", "chave_referencia": chave(2400)}],
               "buscas": [_pedido(8000, serie="009", i="b0"), *(_pedido(n, i=f"b{n}") for n in (7000, 7001, 7002, 7003))]}
    r = nfce.monitorar(_cliente(Cai({("001", 7000): chave(7000)}), 500), empresa, tmp_path, {}).para_portal()
    assert r["status"] == "erro" and r["espera_minutos"] == 61
    assert [(b["id"], b["desfecho"]) for b in r["buscas"]] == [("b0", "nao_existe")]
    assert [n["numero"] for n in r["notas"]] == [7000], "o que já foi achado não se perde"


@pytest.mark.parametrize("quantas", [1, 2, 5])
@pytest.mark.parametrize("modulo", ["nfce", "nfe_emitidas"])
def test_a_queda_da_sefaz_nao_gasta_tentativa_nem_com_uma_busca_so(tmp_path, modulo, quantas):
    class Fora(SvrsSeries):
        def post(self, *a, **k):
            self.forcado = {("001", n): "999" for n in range(1, 9999)}
            return super().post(*a, **k)
    buscas = [_pedido(7000 + n, i=f"b{n}") for n in range(quantas)]
    if modulo == "nfce":
        r = nfce.monitorar(_cliente(Fora({}), 500), {"nome": "Loja", "cnpj": CNPJ, "danfe": False, "series": [{"serie": "001", "chave_referencia": chave(2400)}], "buscas": buscas}, tmp_path, {})
    else:
        r = nfe_emitidas.monitorar(nfe_emitidas.ClienteSvrsNfe(Fora({}), intervalo=0, limite=500, dormir=lambda s: None), emit._empresa(buscas=buscas), tmp_path, {"pdf": False}, portal=emit.PortalFalso())
    assert (r.status, r.espera_minutos, r.buscas) == ("erro", 61, [])


def test_serie_que_o_monitor_nao_acompanha_tambem_e_procurada(tmp_path):
    banco = Banco({**_notas(), ("007", 12): chave(12, "2608", "007")})
    banco.rodada(tmp_path)
    r = nfce.monitorar(_cliente(banco.svrs, 500), {"nome": "Loja", "cnpj": CNPJ, "danfe": False, "series": [dict(banco.serie)], "conhecidos": {"001": list(banco.notas)},
                                                   "buscas": [_pedido(12, "007")]}, tmp_path, {}).para_portal()
    assert [(n["serie"], n["numero"], n["situacao"]) for n in r["notas"]] == [("007", 12, "autorizada")]
    assert [s["serie"] for s in r["series"]] == ["001"]


def test_a_procurada_mais_a_frente_nao_marca_as_do_dia_como_fora_da_sequencia(tmp_path):
    notas = {n: {"chave": chave(n), "receb": f"2026-11-{20 if n <= 2500 else 21}T10:00:00-03:00"} for n in [*range(2490, 2505)]}
    notas[2600] = {"chave": chave(2600), "receb": "2026-11-19T10:00:00-03:00"}
    empresa = {"nome": "Loja", "cnpj": CNPJ, "danfe": False, "series": [{"serie": "001", "chave_referencia": chave(2495), "maior_numero": 2500, "menor_consultado": 2195}],
               "conhecidos": {"001": list(range(2490, 2501))}, "buscas": [_pedido(2600)]}
    r = nfce.monitorar(nfce.ClienteSvrs(SvrsFalsa(notas), intervalo=0, limite=500, dormir=lambda s: None), empresa, tmp_path, {}).para_portal()
    assert {n["numero"] for n in r["notas"]} == {2501, 2502, 2503, 2504, 2600}
    assert not [n["numero"] for n in r["notas"] if n["reaproveitada"]]


def test_o_limite_da_rodada_deixa_as_buscas_seguintes_abertas(tmp_path):
    banco = Banco(_notas())
    banco.rodada(tmp_path)
    r = banco.rodada(tmp_path, 7000, 7001, 7002, limite=2)
    assert len(r["buscas"]) == 2 and (r["status"], r["espera_minutos"]) == ("ok", 15)


def test_a_achada_recebe_o_documento_como_qualquer_nota_nova(tmp_path, monkeypatch):
    lidas = []
    monkeypatch.setattr(nfce, "baixar_documentos", lambda nota, *a, **k: lidas.append(nota.numero) or "")
    empresa = {"nome": "Loja", "cnpj": CNPJ, "org_id": ORG, "danfe": True, "series": [{"serie": "001", "chave_referencia": chave(ATE), "maior_numero": ATE, "menor_consultado": 2200}],
               "conhecidos": {"001": [*range(DE, ATE + 1)]}, "buscas": [_pedido(9000)]}
    nfce.monitorar(_cliente(SvrsSeries(_notas(9000)), 500), empresa, tmp_path, {}, captcha=object())
    assert lidas == [9000]


def test_emitidas_procuram_pelo_numero_e_baixam_o_xml(tmp_path):
    notas = {("001", n): emit.chave(n) for n in (6990, *range(6995, 6999), 7300)}
    svrs, portal = SvrsSeries(notas), emit.PortalFalso()
    empresa = emit._empresa(conhecidos={"001": [6995, 6996, 6997, 6998]}, buscas=[_pedido(7300), _pedido(8000, i="b2")])
    empresa["series"][0].update(maior_numero=6998, menor_consultado=6898)
    r = nfe_emitidas.monitorar(nfe_emitidas.ClienteSvrsNfe(svrs, intervalo=0, limite=500, dormir=lambda s: None), empresa, tmp_path, {"pdf": False}, portal=portal).para_portal()
    achada = next(n for n in r["notas"] if n["numero"] == 7300)
    assert achada["situacao"] == "autorizada" and achada["arquivos"] and portal.pedidos == [emit.chave(7300)]
    assert r["series"][0]["maior_numero"] == 6998 and [(b["id"], b["desfecho"]) for b in r["buscas"]] == [("b2", "nao_existe")]
    assert "1 NF-e nova(s)" in r["mensagem"]


def _serie(**k):
    return nfce.EstadoSerie("001", chave(2400), **{"maior_numero": 2500, "menor_consultado": 2200, **k})


def _procurar(s, *buscas, notas=None):
    svrs = SvrsSeries(notas or {(b["serie"], b["numero"]): chave(b["numero"], serie=b["serie"]) for b in buscas})
    return list(nfce.procurar_pedidas(_cliente(svrs, 500), [s], list(buscas), [], 5))


@pytest.mark.parametrize("numero,dentro", [(2199, False), (2200, True), (2350, True), (2500, True), (2501, False)])
def test_a_faixa_da_serie_inclui_as_pontas(numero, dentro):
    s = _serie()
    assert _procurar(s, _pedido(numero)) == [chave(numero)]
    assert (numero in s.achadas, numero in s.conhecidos) == (dentro, dentro)


def test_o_vago_visto_agora_nao_e_numero_reaproveitado():
    """O vago novo é o que o robô ainda vai procurar: a nota pode ter chegado atrasada, e não fora da sequência."""
    s = _serie(vagos=[2300, 2301], vagos_estado={"2300": {"novo": True}, "2301": {}})
    _procurar(s, _pedido(2300), _pedido(2301))
    assert s.reaproveitadas == {2301} and s.vagos == []


def test_reabre_as_vizinhas_dos_dois_lados_ate_a_tolerancia():
    s = _serie(vagos_estado={str(n): {"salto": True} for n in range(2290, 2311)})
    _procurar(s, _pedido(2300))
    assert {int(n) for n, e in s.vagos_estado.items() if e.get("novo")} == {*range(2295, 2306)} - {2300}


def test_a_achada_sem_situacao_ainda_entra_no_acervo_como_pendente(tmp_path):
    class SemSituacao(SvrsSeries):
        def post(self, url, data, headers, timeout):
            if chave(9000) in data.decode():
                self.forcado["001", 9000] = "999"
            return super().post(url, data, headers, timeout)
    banco = Banco(_notas(9000))
    banco.rodada(tmp_path)
    banco.svrs = SemSituacao(_notas(9000))
    r = banco.rodada(tmp_path, 9000)
    assert [(n["numero"], n["situacao"]) for n in r["notas"] if n["numero"] == 9000] == [(9000, "pendente")] and r["buscas"] == []


def test_a_serie_nao_acompanhada_se_compara_so_com_ela_mesma():
    notas = [nfce.NotaNfce(chave(n, serie="007"), autorizacao=f"2026-11-{dia}T10:00:00-03:00") for n, dia in ((20, 10), (10, 11))]
    nfce.marcar_fora_da_sequencia(notas, [_serie()])
    assert [n.reaproveitada for n in notas] == [False, True]


def test_emitidas_nao_consultam_duas_vezes_nem_marcam_as_do_dia(tmp_path):
    class Dia(SvrsSeries):
        def post(self, url, data, headers, timeout):
            self.receb = f"2026-11-{19 if emit.chave(7300) in data.decode() else 20}T10:00:00-03:00"
            return super().post(url, data, headers, timeout)
    svrs = Dia({("001", n): emit.chave(n) for n in (6990, *range(6995, 7001), 7300)})
    empresa = emit._empresa(conhecidos={"001": [6995, 6996, 6997]}, buscas=[_pedido(6998), _pedido(7300)])
    empresa["series"][0].update(maior_numero=6998, menor_consultado=6898, vagos=[6998])
    r = nfe_emitidas.monitorar(nfe_emitidas.ClienteSvrsNfe(svrs, intervalo=0, limite=500, dormir=lambda s: None), empresa, tmp_path, {"pdf": False}, portal=emit.PortalFalso()).para_portal()
    assert {6998, 6999, 7000, 7300} <= {n["numero"] for n in r["notas"]}
    assert [svrs.pedidos.count(emit.chave(n)) for n in (6998, 7300)] == [1, 1]
    assert [n["numero"] for n in r["notas"] if n["reaproveitada"]] == [6998], "só a do número vago"


# ---------------------------------------------------------------- recebidas, pela chave
class Ambiente(AmbienteFalso):
    """Consulta pela chave com o código escolhido, ou com o documento em `resumos`."""

    def __init__(self, codigos=None, resumos=None, **k):
        super().__init__({}, **k)
        self.codigos, self.resumos = codigos or {}, resumos or {}

    def post(self, url, data, headers, timeout):
        from test_nfe import Resposta
        for ch, cstat in self.codigos.items():
            if f"<consChNFe><chNFe>{ch}<" in data.decode():
                self.pedidos.append((url, data.decode()))
                return Resposta(ret_dist(cstat, 0, 0, motivo="motivo da SEFAZ"))
        for ch, xml in self.resumos.items():
            if f"<consChNFe><chNFe>{ch}<" in data.decode() and not self.eventos:
                self.pedidos.append((url, data.decode()))
                return Resposta(ret_dist("138", 0, 0, [doczip(0, "resNFe_v1.01.xsd", xml)]))
        return super().post(url, data, headers, timeout)

    def consultas(self):
        return sum("<consChNFe>" in corpo for _, corpo in self.pedidos)


def _receber(amb, pasta, *chaves, pfx=None, **k):
    return nfe.monitorar(_cliente_nfe(amb, pfx), 0, pasta, contexto_recebidas(), buscas=[{"id": f"b{i}", "chave": c} for i, c in enumerate(chaves)], hoje=date(2026, 11, 20), **k)


def test_recebida_procurada_pela_chave_chega_com_o_xml(tmp_path):
    amb = Ambiente(por_chave={chave_recebida(7): proc_nfe(7)})
    r = _receber(amb, tmp_path, chave_recebida(7))
    assert r.notas[chave_recebida(7)].completa and r.buscas == [] and r.novas_completas == 1
    assert len(list(tmp_path.rglob("*.xml"))) == 1


def test_recebida_que_vem_so_em_resumo_segue_o_caminho_da_ciencia(tmp_path, certificado):  # noqa: F811
    amb = Ambiente(resumos={chave_recebida(7): res_nfe(7)}, por_chave={chave_recebida(7): proc_nfe(7)})
    r = _receber(amb, tmp_path, chave_recebida(7), pfx=certificado[0])
    assert len(amb.eventos) == 1 and r.notas[chave_recebida(7)].completa
    sem = _receber(Ambiente(resumos={chave_recebida(7): res_nfe(7)}), tmp_path / "b", chave_recebida(7), ciencia=False)
    assert not sem.notas[chave_recebida(7)].completa and sem.buscas == []


@pytest.mark.parametrize("cstat,desfecho", [("137", "nao_existe"), ("217", "nao_existe"), ("632", "prazo"), ("640", "sem_acesso"), ("653", "cancelada"), ("654", "denegada"),
                                            ("236", "recusada"), ("138", "ilegivel"), ("999", "inconclusiva"), ("", "inconclusiva")])
def test_a_recusada_pela_sefaz_nao_vira_nota_no_acervo(tmp_path, cstat, desfecho):
    r = _receber(Ambiente({chave_recebida(7): cstat}), tmp_path, chave_recebida(7))
    assert r.notas == {} and [(b["id"], b["desfecho"]) for b in r.buscas] == [("b0", desfecho)]
    assert not r.parcial and not r.espera_minutos


def test_a_que_chegou_pela_distribuicao_nao_e_consultada(tmp_path):
    amb = Ambiente()
    amb.lotes = {0: ret_dist("138", 1, 1, [doczip(1, "procNFe_v4.00.xsd", proc_nfe(7))])}
    r = _receber(amb, tmp_path, chave_recebida(7))
    assert r.notas[chave_recebida(7)].completa and (amb.consultas(), r.buscas) == (0, [])


def test_com_a_sefaz_em_espera_a_busca_nem_consulta(tmp_path):
    amb, res = Ambiente(), nfe.ResultadoMonitor()
    res.espera_minutos = 61
    assert nfe._procurar_pedidas(_cliente_nfe(amb), [{"id": "b0", "chave": chave_recebida(7)}], 0, res, {}, tmp_path, contexto_recebidas(), False, None) == 0
    assert (amb.consultas(), res.buscas, res.espera_minutos) == (0, [], 61)


def test_a_busca_das_recebidas_passa_pela_tarefa_inteira_do_robo(tmp_path, chaves):  # noqa: F811
    """Do que o portal entrega ao que volta para ele, com o certificado de verdade: sem trocar a tarefa por uma falsa."""
    import cripto
    from nfe_exemplo import DEST
    privada, publica = chaves
    m = {"id": "m1", "cnpj": DEST, "nome": "Padaria", "codigo": "15", "ciencia": True, "ultimo_nsu": 0, "org_nome": "Escritório", "pendentes": [], "org_id": ORG,
         "pfx_cifrado": cripto.cifrar_arquivo(_pfx(f"PADARIA:{DEST}"), publica), "senha_cifrada": cripto.cifrar("1234", publica),
         "buscas": [{"id": "b1", "chave": chave_recebida(7)}, {"id": "b2", "chave": chave_recebida(8)}]}
    amb = Ambiente({chave_recebida(8): "217"}, por_chave={chave_recebida(7): proc_nfe(7)})
    r = robo_xml.executar_monitor({"pastas": {"destino": str(tmp_path), "por_escritorio": True}, "monitor_nfe": {"uf_autor": "25"}}, m, privada, sessao_falsa=amb)
    assert [n["chave"] for n in r["notas"]] == [chave_recebida(7)] and [(b["id"], b["desfecho"]) for b in r["buscas"]] == [("b2", "nao_existe")]


def test_656_na_busca_para_as_consultas_e_deixa_todas_abertas(tmp_path):
    amb = Ambiente({chave_recebida(7): "656"})
    r = _receber(amb, tmp_path, chave_recebida(7), chave_recebida(8), pendentes=[{"chave": chave_recebida(9), "manifestada": True}])
    assert (r.notas, r.buscas, r.espera_minutos, amb.consultas()) == ({}, [], 61, 1)


def test_a_busca_divide_a_cota_por_hora_com_as_outras_consultas(tmp_path):
    amb = Ambiente()
    r = _receber(amb, tmp_path, *(chave_recebida(n) for n in range(100, 115)), pendentes=[{"chave": chave_recebida(n), "manifestada": True} for n in range(200, 230)])
    assert r.espera_minutos == nfe.ESPERA_SEFAZ_MINUTOS, "as cinco que não couberam vão na próxima hora"
    assert len(r.buscas) == nfe.BUSCAS_POR_RODADA and amb.consultas() == nfe.LIMITE_CONSULTAS_PONTUAIS


def test_as_buscas_que_nao_couberam_vao_na_hora_seguinte(tmp_path):
    r = _receber(Ambiente(), tmp_path, *(chave_recebida(n) for n in range(100, 100 + nfe.BUSCAS_POR_RODADA + 1)))
    assert (len(r.buscas), r.espera_minutos) == (nfe.BUSCAS_POR_RODADA, nfe.ESPERA_SEFAZ_MINUTOS)


def test_sem_contato_na_busca_volta_em_uma_hora_e_guarda_o_resto(tmp_path, monkeypatch):
    tentadas = []

    def cai(self, ch):
        tentadas.append(ch)
        raise nfe.ErroSefaz("sem contato")
    monkeypatch.setattr(nfe.ClienteNfe, "por_chave", cai)
    r = _receber(Ambiente(), tmp_path, chave_recebida(7), chave_recebida(8))
    assert tentadas == [chave_recebida(7)], "caiu na primeira: não insiste na segunda"
    assert (r.notas, r.buscas, r.espera_minutos) == ({}, [], nfe.ESPERA_SEFAZ_MINUTOS) and "sem contato" in r.aviso


@pytest.mark.parametrize("erro,respostas,espera", [(OSError("disco cheio"), [], 61), (nfe.IdentidadeArmazenamentoInvalida("caminho"), [("b0", "ilegivel")], 0)])
def test_a_nota_que_veio_e_nao_foi_guardada_nao_e_dada_como_sem_resposta(tmp_path, monkeypatch, erro, respostas, espera):
    def falha(*a, **k):
        raise erro
    monkeypatch.setattr(nfe, "salvar_nota", falha)
    r = _receber(Ambiente(por_chave={chave_recebida(7): proc_nfe(7)}), tmp_path, chave_recebida(7))
    assert r.notas == {} and [(b["id"], b["desfecho"]) for b in r.buscas] == respostas
    assert r.espera_minutos == espera and r.aviso


def test_a_que_nao_grava_nao_prende_as_outras_buscas(tmp_path, monkeypatch):
    gravar = nfe.salvar_nota

    def so_a_primeira_falha(*a, **k):
        if any(chave_recebida(7) in str(x) for x in (*a, *k.values())):
            raise OSError("sem permissão nesta pasta")
        return gravar(*a, **k)
    monkeypatch.setattr(nfe, "salvar_nota", so_a_primeira_falha)
    r = _receber(Ambiente({chave_recebida(9): "217"}, por_chave={chave_recebida(n): proc_nfe(n) for n in (7, 8)}), tmp_path, *(chave_recebida(n) for n in (7, 8, 9)))
    assert list(r.notas) == [chave_recebida(8)] and [(b["id"], b["desfecho"]) for b in r.buscas] == [("b2", "nao_existe")]
    assert r.espera_minutos == 61 and r.aviso.count("não gravada") == 1


# ---------------------------------------------------------------- a linha do robô
@pytest.mark.parametrize("origem,linha,executar,concluir", [
    ("nfe_recebidas", "_um_monitor", "executar_monitor", "xml_nfe_concluir"),
    ("nfe_emitidas", "_um_emitidas", "executar_nfe_emitidas", "xml_nfe_emit_concluir"),
    ("nfce_monitor", "_um_nfce", "executar_nfce", "xml_nfce_concluir")])
@pytest.mark.parametrize("falha", [None, "xml_monitor_buscas_abertas", "xml_monitor_buscas_responder"])
def test_o_robo_le_responde_antes_de_concluir_e_segue_se_a_busca_falhar(monkeypatch, origem, linha, executar, concluir, falha):
    chamadas, pedido = [], [{"id": "b1", "serie": "001", "numero": 5, "chave": None}]

    class Resposta:
        def __init__(self, valor):
            self.valor = valor

        def json(self):
            return self.valor

    def _r(self, metodo, caminho, json):
        nome = caminho.rsplit("/", 1)[-1]
        chamadas.append((nome, json))
        if nome == falha:
            raise robo_xml.ContratoPortalIndisponivel("sem a função")
        return Resposta(True if nome.endswith("_confirmar") else pedido if nome == "xml_monitor_buscas_abertas" else {} if nome == "xml_nfe_lacunas" else 0)
    monkeypatch.setattr(robo_xml.Portal, "_r", _r)
    monkeypatch.setattr(robo_xml, executar, lambda cfg, m, privada, **k: {
        "status": "ok", "notas": [], "series": [], "buscas": [{"id": b["id"], "desfecho": "nao_existe", "motivo": "217"} for b in m["buscas"]]})
    robo = object.__new__(robo_xml.Robo)
    robo.portal, robo.cfg, robo.privada, robo.parar = object.__new__(robo_xml.Portal), {}, None, False
    getattr(robo, linha)({"id": "m", "tentativa_id": "t", "org_id": ORG, "cnpj": CNPJ, "nome": "Padaria"})
    nomes = [n for n, _ in chamadas if "lacunas" not in n and not n.endswith("_confirmar")]
    assert nomes == ["xml_monitor_buscas_abertas", *(["xml_monitor_buscas_responder"] if falha != "xml_monitor_buscas_abertas" else []), concluir]
    assert dict(chamadas)["xml_monitor_buscas_abertas"] == {"p_origem": origem, "p_id": "m", "p_tentativa": "t"}
    if falha != "xml_monitor_buscas_abertas":
        assert dict(chamadas)["xml_monitor_buscas_responder"] == {"p_origem": origem, "p_id": "m", "p_tentativa": "t",
                                                                  "p_respostas": [{"id": "b1", "desfecho": "nao_existe", "motivo": "217"}]}
    assert not robo.parar
