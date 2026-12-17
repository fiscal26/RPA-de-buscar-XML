from datetime import date
from io import BytesIO
from zipfile import ZipFile

import pytest

import arquivos
from util import IE_EMPRESA, chave, evento, nfe


def _zip(*xmls):
    buffer = BytesIO()
    with ZipFile(buffer, 'w') as zip_:
        for indice, xml in enumerate(xmls):
            zip_.writestr(f'{indice}.xml', xml)
    return buffer.getvalue()


@pytest.mark.parametrize('na_raiz', [False, True])
def test_cancelamento_de_nota_de_entrada_no_zip_legado(tmp_path_factory, monkeypatch, na_raiz):
    monkeypatch.setattr(arquivos, 'GERAR_PDF', False)
    empresa = tmp_path_factory.mktemp('legado')
    mes = empresa / '112026'
    pasta = mes if na_raiz else mes / 'NF-e Entrada - R$ 100,00'
    pasta.mkdir(parents=True)
    emitente, destinatario = '22334455000199', '11222333000181'
    primeira = nfe(emitente, destinatario, data='2026-11-15', ie_dest=IE_EMPRESA, valor=100)
    segunda = nfe(emitente, destinatario, numero=2, data='2026-11-16', ie_dest=IE_EMPRESA, valor=200)
    cancelamento = evento(emitente, chave(emitente, '2611')).replace(b'2026-09-20', b'2026-12-01')
    legado = _zip(primeira, cancelamento)
    nome = 'NF-e Entrada 2026-11.zip'
    (pasta / nome).write_bytes(legado)
    alvo = arquivos.Alvo(IE_EMPRESA, destinatario, ['nfe_entrada'])
    anexo = ('novo.zip', _zip(primeira, segunda))
    for _ in range(2):
        resultado = arquivos.salvar_originais([anexo], empresa, alvo, 'nfe_entrada', '2026-11',
                                               periodo=(date(2026, 11, 1), date(2026, 11, 30)))
        assert (resultado['notas'], resultado['valor']) == (1, 200.0)
        assert (mes / nome).read_bytes() == legado


@pytest.mark.parametrize('mistura', ['mes', 'empresa', 'evento'])
def test_zip_legado_de_entrada_exige_vinculo_de_todos_os_documentos(tmp_path, mistura):
    emitente, destinatario = '22334455000199', '11222333000181'
    primeira = nfe(emitente, destinatario, data='2026-11-15', ie_dest=IE_EMPRESA)
    extras = {
        'mes': nfe(emitente, destinatario, numero=2, data='2026-10-16', ie_dest=IE_EMPRESA),
        'empresa': nfe(emitente, '99887766000109', numero=2, data='2026-11-16'),
        'evento': evento(emitente, chave(emitente, '2611', numero=2)),
    }
    legado = tmp_path / 'NF-e Entrada 2026-11.zip'
    legado.write_bytes(_zip(primeira, extras[mistura]))
    alvo = arquivos.Alvo(IE_EMPRESA, destinatario, ['nfe_entrada'])
    assert not arquivos._legado_atribuido(legado, alvo, 'nfe_entrada', '2026-11')
