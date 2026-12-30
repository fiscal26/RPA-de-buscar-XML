"""Spec 06, R49: a ciência falha (Erro 9), a rodada não volta como 'ok'; quando o serviço volta, a rodada seguinte
continua do NSU guardado, manda a ciência uma vez e não repete consulta já feita. Oráculo: os pedidos ao Ambiente de mentira."""
import tempfile

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

import cripto
import robo_xml
from nfe_exemplo import chave, proc_nfe
from test_nfse import _pfx
from test_spec05_repro import AmbienteNsu


@pytest.mark.parametrize("quebrada", [True, False], ids=["erro9", "controle"])
def test_ciencia_falha_e_volta_sem_repetir(tmp_path, quebrada):
    privada = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    publica = cripto.publica_de(privada)
    m = {"org_id": "00000000-0000-4000-8000-0000000000a1", "id": "m1", "cnpj": "11222333000181", "nome": "Padaria", "codigo": "15",
         "ciencia": True, "ultimo_nsu": 0, "org_nome": "E", "pfx_cifrado": cripto.cifrar_arquivo(_pfx("PADARIA:11222333000181"), publica),
         "senha_cifrada": cripto.cifrar("1234", publica), "pendentes": [{"chave": chave(5), "manifestada": False}]}
    amb = AmbienteNsu({1: ("procNFe_v4.00.xsd", proc_nfe(1)), 2: ("procNFe_v4.00.xsd", proc_nfe(2))}, max_nsu=2, ciencia_ilegivel=quebrada)
    cfg = {"pastas": {"destino": str(tmp_path), "por_escritorio": True}, "monitor_nfe": {"uf_autor": "25"}}
    r1 = robo_xml.executar_monitor(cfg, m, privada, sessao_falsa=amb)
    p1 = list(amb.pedidos)
    assert r1["ultimo_nsu"] == 2 and {chave(1), chave(2)} <= {n["chave"] for n in r1["notas"]}, r1
    if quebrada:
        assert r1["status"] != "ok" and "ciência" in r1["mensagem"], r1
    else:
        assert r1["status"] == "ok", r1
    amb.pedidos.clear()
    amb.ciencia_ilegivel = False
    manifestada = any(n.get("manifestada") for n in r1["notas"])
    r2 = robo_xml.executar_monitor(cfg, dict(m, ultimo_nsu=r1["ultimo_nsu"],
                                             pendentes=[{"chave": chave(5), "manifestada": manifestada}]), privada, sessao_falsa=amb)
    p2 = list(amb.pedidos)
    assert r2["status"] == "ok", r2
    assert "dist:0" not in p2 and not any(p.startswith("nsu:") for p in p2), f"repetiu a distribuição: {p2}"
    assert p2.count("ciencia") == (1 if quebrada else 0), (p1, p2)
    assert p2.count(f"chave:{chave(5)}") <= 1, p2
    amb.pedidos.clear()
    r3 = robo_xml.executar_monitor(cfg, dict(m, ultimo_nsu=r2["ultimo_nsu"], pendentes=[{"chave": chave(5), "manifestada": True}]),
                                   privada, sessao_falsa=amb)
    assert "ciencia" not in amb.pedidos and "dist:0" not in amb.pedidos, amb.pedidos
    print(f"\n{'erro9' if quebrada else 'controle'}: r1 {r1['status']} {p1} | r2 {r2['status']} esp {r2['espera_minutos']} {p2} | r3 {r3['status']} {amb.pedidos}")
    # nenhum XML repetido no disco
    xmls = [p.name for p in tmp_path.rglob("*.xml")]
    assert len(xmls) == len(set(xmls)), xmls
