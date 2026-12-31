"""Usar no checkout do PR. Só diretórios temporários e PostgREST fictício local."""
import pytest
import suspensos
from test_spec01_s6_c import _Banco,_novo,_casa,_rodar,_chegou,_porta_livre,_linha,A,B

@pytest.mark.parametrize("estado",["sem_lista","lista_recente","vencida"])
def test_sem_banco_nao_publica_e_recupera(tmp_path,monkeypatch,estado):
    from datetime import datetime,timezone,timedelta
    raiz,drive=tmp_path/"raiz",tmp_path/"drive"
    raiz.mkdir()
    drive.mkdir()
    config=tmp_path/"rclone.conf"
    config.touch()
    monkeypatch.setenv("RCLONE_CONFIG",str(config))
    if estado!="sem_lista":
        suspensos.gravar(raiz,[],agora=datetime.now(timezone.utc)-timedelta(seconds=20 if estado=="lista_recente" else 900))
    porta=_porta_livre()
    casa=_casa(tmp_path,porta)
    _Banco(tmp_path,[]).parar()
    a,b=_novo(raiz,A,"a.xml"),_novo(raiz,B,"b.xml")
    passos=_rodar(raiz,drive,casa,tmp_path/"cert.pem")
    antes=(_chegou(drive,raiz,a),_chegou(drive,raiz,b))
    print(estado, "banco indisponível", antes,"etapas",[(d,c) for d,c,_ in passos])
    assert antes==(False,False)
    banco=_Banco(tmp_path,[_linha(A,False),_linha(B,True)],porta=porta)
    try:
        _rodar(raiz,drive,casa,banco.cert)
        depois=(_chegou(drive,raiz,a),_chegou(drive,raiz,b))
        print(estado,"após retorno do banco",depois)
        assert depois==(False,True)
    finally:
        banco.parar()
