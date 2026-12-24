"""Spec 02 / D2 (revisor C, 1d5583d): queda entre o registro no banco e a mudança do pedido para entregas-v2.

O banco de papel segue o SQL da migração 20261223100000: `xml_entrega_travar` devolve nulo com o escritório
inativo antes de olhar a tarefa, e `xml_entrega_registrar` devolve falso; já registrada e com o escritório ativo,
devolve verdadeiro (idempotente). Dados fictícios."""
from test_spec02_entrega_registrada import amb  # noqa: F401  (fixture)


class Queda(Exception):
    pass


def test_c_d2_queda_depois_do_registro_e_suspensao_nao_perde_o_pedido(amb):  # noqa: F811
    banco, ativo, registrada = amb.banco, {"v": True}, {"v": False}

    def registrar(t, campos, lista):
        banco.chamadas.append(("registrar", [a["caminho"] for a in lista]))
        if not ativo["v"]:
            return False  # xml_entrega_travar: escritório inativo -> nulo -> falso, mesmo já registrada
        if not registrada["v"]:
            registrada["v"] = True
            raise Queda("o banco gravou, a resposta se perdeu")
        return True

    banco.entrega_registrar = registrar
    banco.entrega_autorizar = lambda t: ativo["v"]
    motivo = lambda t: None if ativo["v"] else "escritorio_inativo"  # noqa: E731  (xml_tarefa_motivo_recusa)
    amb.passar(motivo)          # registro feito no banco; a resposta se perdeu
    ativo["v"] = False          # o escritório é suspenso antes da passada seguinte
    amb.passar(motivo)
    ativo["v"] = True           # liberado
    for _ in range(3):
        amb.passar(motivo)
    enviados = sorted(p.name for p in (amb.drive / "portal/e").glob("*")) if (amb.drive / "portal/e").is_dir() else []
    assert enviados == ["n0.xml", "n1.xml", "n2.xml"], (enviados, amb.fila("entregas-atf/suspensas"), banco.chamadas)
