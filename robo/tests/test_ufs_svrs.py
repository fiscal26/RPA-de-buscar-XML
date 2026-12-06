"""Ampliação das emitidas para as demais UFs da SVRS: desligada por padrão (só o RN), liberada por UF na configuração."""
import json

import pytest

import config
import nfce
from test_nfce import SvrsFalsa, _cliente, chave
from test_nfse import _pfx, chaves  # noqa: F401 (fixture)

CNPJ = "11222333000181"


def test_sem_nada_liberado_so_o_rn():
    assert nfce.ufs_atendidas(nfce.SVRS_NFE, None) == {"24": "RN"}
    assert nfce.ufs_atendidas(nfce.SVRS_NFCE, []) == {"24": "RN"}


def test_libera_as_ufs_da_svrs_informadas():
    assert nfce.ufs_atendidas(nfce.SVRS_NFE, [" pb", "CE"]) == {"24": "RN", "25": "PB", "23": "CE"}
    assert nfce.ufs_atendidas(nfce.SVRS_NFCE, "BA, pe") == {"24": "RN", "29": "BA", "26": "PE"}


def test_listas_da_svrs_sao_diferentes_para_nfe_e_nfce():
    assert len(nfce.SVRS_NFE) == 16 and len(nfce.SVRS_NFCE) == 19
    assert "29" not in nfce.SVRS_NFE and nfce.SVRS_NFCE["29"] == "BA"  # BA: NF-e própria, NFC-e na SVRS
    assert "21" not in nfce.SVRS_NFE and nfce.SVRS_NFCE["21"] == "MA"  # MA: NF-e na SVAN


@pytest.mark.parametrize(("lista", "sigla"), [(nfce.SVRS_NFE, "SP"), (nfce.SVRS_NFE, "BA"), (nfce.SVRS_NFCE, "MG")])
def test_uf_fora_da_svrs_e_recusada(lista, sigla):
    with pytest.raises(ValueError, match=f"{sigla}.*não usa a SVRS"):
        nfce.ufs_atendidas(lista, ["PB", sigla])


def test_config_recusa_uf_fora_da_svrs(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DESTINO_PADRAO", tmp_path / "padrao")
    arquivo = tmp_path / "config.json"
    monkeypatch.setattr(config, "ARQUIVO_CONFIG", arquivo)
    assert config.carregar()["monitor_nfe_emitidas"]["ufs_liberadas"] == []
    arquivo.write_text(json.dumps({"monitor_nfe_emitidas": {"ufs_liberadas": ["PB"]},
                                   "monitor_nfce": {"ufs_liberadas": ["BA"]}}), encoding="utf-8")
    config.carregar()
    arquivo.write_text(json.dumps({"monitor_nfe_emitidas": {"ufs_liberadas": ["BA"]}}), encoding="utf-8")
    with pytest.raises(config.ConfigInvalida, match="monitor_nfe_emitidas.*BA"):
        config.carregar()


def _tarefa(tmp_path, chaves, cuf, opc_nome, liberadas):  # noqa: F811
    import cripto
    privada, publica = chaves
    m = {"id": "e1", "org_id": "00000000-0000-4000-8000-000000000001", "cnpj": CNPJ, "nome": "Empresa", "codigo": "",
         "cuf": cuf, "baixar_xml": False, "danfe": False, "org_nome": "Contábil",
         "series": [{"serie": "001", "chave_referencia": chave(2581)}], "conhecidos": {},
         "pfx_cifrado": cripto.cifrar_arquivo(_pfx(f"EMPRESA:{CNPJ}"), publica), "senha_cifrada": cripto.cifrar("1234", publica)}
    cfg = {"pastas": {"destino": str(tmp_path), "por_escritorio": True}, "chaves": {"privada": str(tmp_path / "k.pem")},
           opc_nome: {"intervalo": 0, "historico": 0, "tolerancia": 1, "pdf": False, "ufs_liberadas": liberadas}}
    return cfg, m, privada


@pytest.mark.parametrize("tipo", ["nfce", "nfe_emitidas"])
def test_uf_liberada_entra_e_a_nao_liberada_diz_quais_funcionam(tmp_path, chaves, tipo):  # noqa: F811
    import robo_xml
    executar = robo_xml.executar_nfce if tipo == "nfce" else robo_xml.executar_nfe_emitidas
    cfg, m, privada = _tarefa(tmp_path, chaves, "25", f"monitor_{tipo}", ["PB"])
    r = executar(cfg, m, privada, sessao_falsa=SvrsFalsa({2581: {"chave": chave(2581)}}))
    assert r["status"] == "ok"
    cfg, m, privada = _tarefa(tmp_path, chaves, "23", f"monitor_{tipo}", ["PB"])
    r = executar(cfg, m, privada, sessao_falsa=SvrsFalsa({}))
    assert r["status"] == "erro" and "UF de código 23. Hoje ela funciona para PB e RN." in r["mensagem"]


def test_nfce_fora_do_rn_traz_chaves_e_nao_tenta_o_danfe_do_rn(tmp_path):
    empresa = {"nome": "Loja", "cnpj": CNPJ, "cuf": "25", "danfe": True,
               "series": [{"serie": "001", "chave_referencia": chave(2581)}]}
    p = nfce.monitorar(_cliente(SvrsFalsa({2581: {"chave": chave(2581)}})), empresa, tmp_path,
                       {"historico": 0, "tolerancia": 1}, captcha=object()).para_portal()
    assert [n["numero"] for n in p["notas"]] == [2581] and p["status"] == "ok"
    assert "o DANFE da consulta pública com captcha existe só para o RN" in p["mensagem"]
