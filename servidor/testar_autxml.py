"""Teste local do autXML: com o A1 do ESCRITÓRIO, lê a Distribuição DF-e do Ambiente Nacional e mostra quais
NF-e emitidas por clientes chegaram porque o CNPJ do escritório está no grupo autXML da nota.

Não usa o portal nem o banco. Só lê: não manifesta nada e não mexe nas notas de ninguém.

Uso no Windows, na pasta do repositório:
    .venv\\Scripts\\python.exe servidor\\testar_autxml.py --pfx "C:\\caminho\\escritorio.pfx"
    .venv\\Scripts\\python.exe servidor\\testar_autxml.py --pfx "C:\\caminho\\escritorio.pfx" --clientes 09415886000290

--clientes: CNPJs (separados por vírgula) das empresas que você quer ver; sem ele, mostra todas as que vierem.
A senha do .pfx é pedida na tela (não aparece e não é gravada).

Regras do Ambiente Nacional: o histórico disponível é de cerca de 3 meses; se não houver nada novo (137), espere
1 hora antes de rodar de novo, senão vem a rejeição 656 e é preciso esperar mais 1 hora. O teste guarda onde parou
(NSU) e continua dali na próxima vez. Se o robô da VPS já consulta o CNPJ do escritório no Monitor Fiscal, o teste
não atrapalha as notas, mas conta para a regra de 1 hora.

Grava, FORA do Git (pasta teste_nfe_emitidas\\autxml\\ ao lado do repositório):
  - <CNPJ do cliente>\\<chave>.xml   as notas que vieram pelo autXML;
  - nsu_<CNPJ do escritório>.txt     onde a leitura parou.
Para eu ajustar o robô, basta copiar o que aparece na tela (só CNPJs, quantidades e situação; nada das notas).
"""
from __future__ import annotations

import argparse
import getpass
import sys
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent / "robo"))

import nfe  # noqa: E402
import nfe_autxml  # noqa: E402
import nfe_svrs_portal  # noqa: E402
import nfse  # noqa: E402
from testar_nfe_completa_an import cadeia_do_site  # noqa: E402


def _cnpjs(texto: str) -> set[str]:
    return {nfse.so_digitos(c) for c in (texto or "").split(",") if len(nfse.so_digitos(c)) == 14}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pfx", required=True, help="certificado A1 do escritório (.pfx/.p12)")
    ap.add_argument("--clientes", default="", help="CNPJs dos clientes, separados por vírgula (opcional)")
    ap.add_argument("--cpf", default="",
                    help="consultar como este CPF (o que aparece no autXML das notas), em vez do CNPJ do certificado")
    ap.add_argument("--uf", default="24", help="código da UF do escritório (padrão 24 = RN)")
    ap.add_argument("--nsu", type=int, default=None, help="começar deste NSU (padrão: onde parou, ou 0)")
    ap.add_argument("--max", type=int, default=nfe_autxml.MAX_CONSULTAS, help="máximo de consultas nesta rodada")
    a = ap.parse_args()

    pfx = Path(a.pfx).read_bytes()
    senha = getpass.getpass("Senha do certificado (não aparece na tela): ")
    info = nfse.dados_do_certificado(pfx, senha)
    doc_cert = nfse.so_digitos(info.get("cnpj") or info.get("cpf") or "")
    print(f"Certificado: {info.get('nome', '')} · {'CNPJ' if len(doc_cert) == 14 else 'CPF'} {doc_cert} · "
          f"validade {info.get('validade')}")
    cpf = nfse.so_digitos(a.cpf)
    if a.cpf and len(cpf) != 11:
        sys.exit("O --cpf precisa de 11 dígitos.")
    if cpf:
        responsavel = _responsavel(pfx, senha)
        print(f"   CPF do responsável gravado no certificado: {_mascara(responsavel) if responsavel else 'nenhum'}"
              f" · é o mesmo do --cpf: {'SIM' if responsavel == cpf else 'NÃO'}")
    escritorio = cpf or doc_cert
    if len(escritorio) not in (11, 14):
        sys.exit("Não achei o CNPJ/CPF no certificado.")

    saida = AQUI.parent.parent / "teste_nfe_emitidas" / "autxml"
    saida.mkdir(parents=True, exist_ok=True)
    arquivo_nsu = saida / f"nsu_{escritorio}.txt"
    inicio = a.nsu if a.nsu is not None else int(arquivo_nsu.read_text().strip() or 0) if arquivo_nsu.exists() else 0
    clientes = _cnpjs(a.clientes)

    cadeia = cadeia_do_site(saida.parent, nfe.DISTRIBUICAO["1"])
    with nfse.contexto_tls(pfx, senha) as ctx:
        if cadeia:
            ctx.load_verify_locations(str(cadeia))
        cliente = nfe.ClienteNfe(nfse.sessao_com_certificado(ctx), escritorio, uf=a.uf)
        quem = f"do CPF {_mascara(escritorio)}" if len(escritorio) == 11 else "do escritório"
        print(f"\nDistribuição DF-e {quem} a partir do NSU {inicio} (até {a.max} consultas)")
        try:
            r = nfe_autxml.rodada(cliente, inicio, max_consultas=a.max)
        except nfe.ErroSefaz as e:
            print(f"   -> o Ambiente Nacional recusou: {e}")
            return 1

    arquivo_nsu.write_text(str(r.ult_nsu))
    print(f"   documentos recebidos: {len(r.documentos)} · NSU agora {r.ult_nsu} de {r.max_nsu}")
    if r.aviso:
        print(f"   aviso: {r.aviso}")
    emitentes = clientes or {n.emitente_cnpj for d in r.documentos if (n := _emitente(d))}
    s = nfe_autxml.separar(r.documentos, escritorio, emitentes)
    if not s.por_cliente:
        print("\n   Nenhuma nota com este CNPJ/CPF no autXML nesta leitura.")
    for cnpj, notas in sorted(s.por_cliente.items()):
        pasta = saida / cnpj
        pasta.mkdir(exist_ok=True)
        ok = 0
        for n in notas:
            (pasta / f"{n.chave}.xml").write_bytes(n.xml)
            ok += not nfe_svrs_portal.xml_valido(n.xml, n.chave)
        print(f"\n   cliente {cnpj}: {len(notas)} nota(s) pelo autXML, {ok} com XML autorizado conferido")
        for n in notas[:5]:
            print(f"      nº {int(n.chave[25:34])} série {n.chave[22:25]} emitida em 20{n.chave[2:4]}/{n.chave[4:6]}")
    for cnpj, qtd in sorted(s.de_outras_empresas.items()):
        print(f"   outra empresa {cnpj}: {qtd} nota(s) com o escritório no autXML (fora da lista --clientes)")
    print(f"\nArquivos em {saida} (ficam só no seu computador)")
    return 0


def _responsavel(pfx: bytes, senha: str) -> str:
    from cryptography.hazmat.primitives.serialization import pkcs12

    _, cert, _ = pkcs12.load_key_and_certificates(pfx, senha.encode() if senha else None)
    return nfe_autxml.cpf_do_responsavel(cert)


def _mascara(cpf: str) -> str:
    return f"***.{cpf[3:6]}.{cpf[6:9]}-**" if len(cpf) == 11 else cpf


def _emitente(doc):
    if not doc.esquema.lower().startswith(("procnfe", "nfe")):
        return None
    return nfe.ler_nota(doc.xml)


if __name__ == "__main__":
    raise SystemExit(main())
