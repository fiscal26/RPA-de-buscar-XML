"""SPEC 05: valores exatos dos limites dos monitores, escritos por extenso: comparar com a constante do código não prova o
valor. Dados fictícios, sem rede."""
from datetime import datetime, timedelta

import pytest

import nfce
import nfe
import nfe_emitidas as ne
import robo_xml
import test_nfe_emitidas as emitidas
from nfe_exemplo import chave as chave_recebida, contexto_recebidas, ret_dist
from test_nfce import CNPJ, ORG, Resposta, _dados_pdf, chave
from test_spec05_continuidade import DIA, _docs, _rodada, _serie
from test_spec05_repro import AmbienteNsu, SvrsSeries, _cliente, _cliente_nfe, chaves, pfx_dest  # noqa: F401


def _antiga(dias, ultima="2026-08-01"):
    return {"desde": (DIA - timedelta(days=dias)).isoformat(), "ultima": ultima, "tentativas": 3}


def _pelo_nsu(amb):
    return [p for p in amb.pedidos if p.startswith("nsu:")]


# ---------------------------------------------------------------- documento que não abre (NF-e recebidas)
def test_ilegivel_segura_o_cursor_em_duas_rodadas_e_libera_na_terceira(tmp_path, pfx_dest):  # noqa: F811
    amb, cursor, lacunas, cursores = AmbienteNsu(_docs(5, ruins=[2]), max_nsu=5), 0, {}, []
    for _ in range(3):
        r = _rodada(amb, pfx_dest, tmp_path, cursor, lacunas)
        cursor, lacunas = r.ult_nsu, r.lacunas
        cursores.append(cursor)
        assert r.espera_minutos == (61 if cursor == 1 else 0)
    assert cursores == [1, 1, 5]


@pytest.mark.parametrize("dias,consulta,avisa", [(90, True, True), (91, False, True), (120, False, True), (121, False, False)])
def test_ilegivel_e_consultado_por_90_dias_e_avisado_por_120(tmp_path, pfx_dest, dias, consulta, avisa):  # noqa: F811
    amb = AmbienteNsu(_docs(3, ruins=[1]), max_nsu=3)
    r = _rodada(amb, pfx_dest, tmp_path, 3, {"1": _antiga(dias)})
    assert bool(_pelo_nsu(amb)) is consulta
    assert ("ilegível" in r.aviso) is avisa and bool(r.lacunas) is avisa


def test_documento_que_nao_gravou_antes_do_ilegivel_segura_o_cursor_nele(tmp_path, pfx_dest, monkeypatch):  # noqa: F811
    real = nfe._guardar_documento
    monkeypatch.setattr(nfe, "_guardar_documento", lambda doc, *a: doc.nsu != 2 and real(doc, *a))
    r = _rodada(AmbienteNsu(_docs(5, ruins=[4]), max_nsu=5), pfx_dest, tmp_path, 0, {})
    assert r.ult_nsu == 1, "o documento que não gravou ficou para trás"


def test_ilegivel_sem_numero_na_resposta_nao_libera_o_cursor(tmp_path, pfx_dest):  # noqa: F811
    amb = AmbienteNsu(_docs(3, ruins=[2]), max_nsu=3)
    normal = amb.post

    def sem_nsu(*a, **k):
        r = normal(*a, **k)
        r.content = r.content.replace(b'<docZip NSU="2"', b"<docZip")
        return r
    amb.post = sem_nsu
    cursor, lacunas = 0, {}
    for _ in range(5):
        r = _rodada(amb, pfx_dest, tmp_path, cursor, lacunas)
        cursor, lacunas = r.ult_nsu, r.lacunas
    assert cursor == 0 and lacunas == {}


def test_cinco_releituras_por_rodada_descontadas_das_vinte_consultas_por_hora(tmp_path, pfx_dest):  # noqa: F811
    amb = AmbienteNsu(_docs(8, ruins=range(1, 9)), max_nsu=8)
    pendentes = [{"chave": chave_recebida(n), "manifestada": True} for n in range(100, 130)]
    nfe.monitorar(_cliente_nfe(amb, pfx_dest), 8, tmp_path, contexto_recebidas(org=ORG), hoje=DIA, pendentes=pendentes,
                  lacunas={str(n): _antiga(10) for n in range(1, 9)})
    assert _pelo_nsu(amb) == [f"nsu:{n}" for n in range(1, 6)]
    assert sum(p.startswith("chave:") for p in amb.pedidos) == 15


def test_quando_a_sefaz_manda_esperar_nada_mais_e_consultado(tmp_path, pfx_dest):  # noqa: F811
    amb = AmbienteNsu(_docs(4, ruins=[1, 2]), max_nsu=4)
    normal = amb.post

    def bloqueia(url, data, headers, timeout):
        r = normal(url, data, headers, timeout)
        return Resposta(ret_dist("656", 0, 0)) if b"<NSU>" in data else r
    amb.post = bloqueia
    r = nfe.monitorar(_cliente_nfe(amb, pfx_dest), 4, tmp_path, contexto_recebidas(org=ORG), hoje=DIA,
                      pendentes=[{"chave": chave_recebida(50), "manifestada": True}],
                      lacunas={"1": _antiga(10), "2": _antiga(10)})
    assert _pelo_nsu(amb) == ["nsu:1"] and not [p for p in amb.pedidos if p.startswith("chave:")]
    assert r.espera_minutos == 61 and r.lacunas["1"]["ultima"] == "2026-08-01", "a consulta recusada não conta como feita"


def test_rodada_que_ja_tem_de_esperar_nao_rele_os_antigos(tmp_path, pfx_dest):  # noqa: F811
    amb = AmbienteNsu(_docs(4, ruins=[1, 4]), max_nsu=4)
    r = _rodada(amb, pfx_dest, tmp_path, 3, {"1": _antiga(10)})
    assert r.espera_minutos == 61 and not _pelo_nsu(amb)


def test_o_registro_lido_do_banco_chega_ao_monitor(tmp_path, chaves, pfx_dest, monkeypatch):  # noqa: F811
    import cripto
    privada, publica = chaves
    hoje = datetime.now(nfe._FUSO).date()  # o dia do robô é o de Brasília, não o da máquina
    registro = {"1": _antiga(1, (hoje - timedelta(days=1)).isoformat()) | {"desde": hoje.isoformat()}}
    m = {"org_id": ORG, "id": "m1", "cnpj": CNPJ, "nome": "Padaria", "codigo": "15", "ciencia": False, "ultimo_nsu": 3,
         "org_nome": "Escritório", "pendentes": [], "lacunas": registro,
         "pfx_cifrado": cripto.cifrar_arquivo(pfx_dest, publica), "senha_cifrada": cripto.cifrar("1234", publica)}
    amb = AmbienteNsu(_docs(3, ruins=[1]), max_nsu=3)
    r = robo_xml.executar_monitor({"pastas": {"destino": str(tmp_path), "por_escritorio": True},
                                   "monitor_nfe": {"uf_autor": "25"}}, m, privada, sessao_falsa=amb)
    assert _pelo_nsu(amb) == ["nsu:1"] and r["lacunas"]["1"]["tentativas"] == 4


# ---------------------------------------------------------------- busca para trás e números vagos
@pytest.mark.parametrize("menor,fim", [(451, False), (450, True)])
def test_busca_para_tras_acaba_depois_de_historico_numeros_sem_nota(menor, fim):
    assert nfce.historico_terminou(_serie(500, menor_consultado=menor, conhecidos={500}), 50) is fim


def test_busca_para_tras_acaba_no_numero_um():
    assert nfce.historico_terminou(_serie(30, menor_consultado=1, conhecidos=set(range(1, 31))), 300)


def test_busca_para_tras_para_na_janela_da_primeira_nota_do_mes_anterior():
    svrs = SvrsSeries({("001", n): chave(n, "2610" if n <= 220 else "2611") for n in range(1, 401)})
    s = _serie(400)
    nfce.descobrir(_cliente(svrs, 5000), s, historico=50, tolerancia=3, hoje=DIA)
    assert min(svrs.numeros("001")) == 200 and s.mes_anterior


def test_a_serie_menos_adiantada_amplia_primeiro():
    svrs = SvrsSeries({(s, n): chave(n, "2611", s) for s in ("001", "002") for n in range(1, 1001)})
    adiantada = _serie(1000, menor_consultado=500, conhecidos=set(range(500, 1001)))
    atrasada = nfce.EstadoSerie("002", chave(1000, "2611", "002"), menor_consultado=900, conhecidos=set(range(900, 1001)),
                                mes_anterior=False)
    with pytest.raises(nfce.Pausa):
        nfce.descobrir_series(_cliente(svrs, 60), [adiantada, atrasada], 100, 5)
    assert atrasada.menor_consultado < 900 and adiantada.menor_consultado == 500


@pytest.mark.parametrize("quantos", [5, 6])
def test_lacuna_de_ate_cinco_numeros_nao_e_intervalo(quantos):
    s = _serie(100, conhecidos={100 - quantos - 1, 100})
    achado = nfce.intervalo_abaixo_da_referencia(s, 5)
    assert sorted(achado) == ([] if quantos == 5 else list(range(94, 100)))


def test_numero_ainda_nao_consultado_nao_e_encerrado_pelo_prazo():
    """A cota acabou antes da primeira consulta e a competência em que ele foi visto já passou."""
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in range(1, 31)})
    s = _serie(30, menor_consultado=1, maior_numero=30, conhecidos=set(range(1, 31)) - {10}, vagos=[10],
               vagos_estado={"10": {"visto": "2026-08-10", "novo": True}})
    nfce.descobrir(_cliente(svrs, 50), s, 300, 5, hoje=DIA, etapas=("novas",))
    assert s.vagos_estado["10"] == {"visto": "2026-08-10", "novo": True}
    nfce.descobrir(_cliente(svrs, 50), s, 300, 5, hoje=DIA)
    assert 10 in s.conhecidos and s.vagos == []


@pytest.mark.parametrize("quantos", [3, 7])
def test_dois_numeros_sem_resposta_por_rodada(quantos):
    mudos = list(range(10, 10 + quantos))
    svrs = SvrsSeries({("001", n): chave(n, "2611") for n in range(1, 31)})
    svrs.forcado.update({("001", n): "999" for n in mudos})
    s = _serie(30, menor_consultado=1, maior_numero=30, conhecidos=set(range(1, 31)) - set(mudos), vagos=mudos,
               vagos_estado={str(n): {"visto": DIA.isoformat(), "inconclusiva": True} for n in mudos})
    nfce.descobrir(_cliente(svrs, 50), s, 300, 5, hoje=DIA)
    assert len(svrs.numeros("001") & set(mudos)) == 2


def test_notas_autorizadas_no_mesmo_instante_nao_ficam_fora_da_sequencia():
    notas = [nfce.NotaNfce(chave(n), autorizacao="2026-11-18T10:00:00-03:00") for n in (12, 10, 11)]
    nfce.marcar_fora_da_sequencia(notas)
    assert not any(n.reaproveitada for n in notas)


def test_pasta_e_a_do_mes_da_nota_mesmo_sem_a_data_de_emissao(tmp_path, monkeypatch):
    import nfce_rn_consulta as rn
    from armazenamento import ContextoArmazenamento, abrir_empresa
    ch = chave(2581, "2609")
    monkeypatch.setattr(rn, "abrir_por_chave", lambda *a, **k: (None, b"PDF", "ok"))
    monkeypatch.setattr(rn, "ler_pdf", lambda pdf: _dados_pdf(ch) | {"emissao": ""})
    monkeypatch.setattr(rn, "danfce_bobina", lambda dados: b"bobina")
    contexto = ContextoArmazenamento("portal", ORG, "nfce_monitor", "cnpj", CNPJ, "Loja", "7", "Esc")
    nota = nfce.NotaNfce(ch, situacao="autorizada")
    assert nfce.baixar_documentos(nota, object(), tmp_path, contexto, None) == "" and not nota.emissao
    with abrir_empresa(tmp_path, contexto, somente_leitura=True) as raiz:
        assert (raiz / "092026" / nfce.PASTA_EMITIDAS / f"{ch}_sefaz.pdf").is_file()


# ---------------------------------------------------------------- NF-e emitidas: o fim da rodada em silêncio
def _emitidas(svrs):
    ref = emitidas.chave(20)
    return ne.monitorar(emitidas._cliente(svrs), emitidas._empresa(baixar_xml=False, conhecidos={"001": list(range(1, 21))},
        series=[{"serie": "001", "chave_referencia": ref, "maior_numero": 20, "menor_consultado": 1, "vagos": []}]), "/tmp", {})


def test_emitidas_fim_em_silencio_confere_se_o_servico_esta_no_ar():
    svrs = SvrsSeries({("001", n): emitidas.chave(n) for n in range(1, 21)})
    normal = svrs.post

    def cai_na_quinta(url, data, headers, timeout):
        if len(svrs.pedidos) >= 4:
            svrs.forcado.update({("001", n): "108" for n in range(1, 30)})
        return normal(url, data, headers, timeout)
    svrs.post = cai_na_quinta
    r = _emitidas(svrs)
    assert r.status == "erro" and r.espera_minutos == 61
    svrs.post = normal
    svrs.forcado.clear()
    assert _emitidas(svrs).status == "ok"


def test_emitidas_numeros_que_nunca_respondem_nao_param_a_empresa():
    """A primeira consulta já vem sem resposta: só a nota de referência mostra que o serviço está no ar."""
    svrs = SvrsSeries({("001", n): emitidas.chave(n) for n in range(1, 21)})
    svrs.forcado.update({("001", n): "999" for n in range(21, 26)})
    assert _emitidas(svrs).status == "ok"
