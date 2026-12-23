"""Teste local das NF-e (55) EMITIDAS, com o A1 da empresa emitente (RN, SVRS). Não usa o portal nem o banco.

Responde, nesta ordem:
  1. controle    - a SVRS NF-e devolve 100 (autorizada) para a chave verdadeira da nota de referência?
  2. cNF errado  - com outro código numérico, a SVRS devolve a chave verdadeira na rejeição 613/562?
                   (é o que permite descobrir as notas pela numeração, como na NFC-e)
  3. varredura   - olha --historico números antes da referência e segue para a frente até --varrer números
                   seguidos sem nota (padrão 10 e 10);
  4. XML (--xml) - tenta baixar o XML autorizado pela consulta completa do Portal DF-e da SVRS, com o mesmo A1,
                   e mostra cada passo do percurso (endereço, formulários, botões), sem o conteúdo das notas.

Uso no Windows (na pasta do repositório, com o robô já instalado: py -m pip install -r robo\\requirements.txt):
    py servidor\\testar_nfe_emitidas.py --pfx C:\\certificados\\empresa.pfx --chave <44 dígitos de uma NF-e emitida>
    py servidor\\testar_nfe_emitidas.py --pfx C:\\certificados\\empresa.pfx --chave <chave> --xml

A senha do .pfx é pedida na tela (não aparece e não é gravada). Uma consulta a cada 2 segundos; para na hora
na rejeição 656 (consumo indevido). Grava, FORA do Git (pasta teste_nfe_emitidas\\ ao lado do repositório):
  - respostas.txt          o que a SVRS respondeu em cada consulta (sem nada do certificado);
  - xml\\<chave>.xml        os XML baixados;
  - diagnostico\\<chave>\\   as páginas do portal em cada passo (têm dados da nota: não mande para ninguém).
Para eu ajustar o percurso do portal, basta copiar o que aparece na tela (o resumo dos passos).
"""
from __future__ import annotations

import argparse
import getpass
import sys
import time
from pathlib import Path

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent / "robo"))

import nfce  # noqa: E402
import nfe  # noqa: E402
import nfe_emitidas  # noqa: E402
import nfe_svrs_portal  # noqa: E402
import nfse  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pfx", required=True, help="certificado A1 da empresa emitente (.pfx/.p12)")
    ap.add_argument("--chave", required=True, help="chave de uma NF-e (modelo 55) autorizada emitida pela empresa")
    ap.add_argument("--varrer", type=int, default=10, metavar="N", help="para a frente: para depois de N números seguidos sem nota (padrão 10)")
    ap.add_argument("--historico", type=int, default=10, metavar="N", help="números antes da referência (padrão 10)")
    ap.add_argument("--xml", action="store_true", help="tenta baixar o XML pelo Portal DF-e da SVRS")
    ap.add_argument("--so-xml", action="store_true", help="só o passo 4, para a chave informada")
    ap.add_argument("--intervalo", type=float, default=2.0, metavar="SEG")
    ap.add_argument("--homologacao", action="store_true")
    a = ap.parse_args()

    chave = "".join(c for c in a.chave if c.isdigit())
    if not nfce.chave_valida(chave):
        sys.exit("A chave precisa de 44 dígitos com o dígito verificador certo.")
    if chave[20:22] != "55":
        sys.exit(f"A chave é do modelo {chave[20:22]}; aqui é NF-e (55). Para NFC-e use testar_chave_nfce.py.")
    if chave[:2] not in nfe_emitidas.UFS_ATENDIDAS:
        print(f"Aviso: a UF de código {chave[:2]} ainda não foi preparada; o teste segue pela SVRS mesmo assim.")
    pfx = Path(a.pfx).read_bytes()
    senha = getpass.getpass("Senha do certificado (não aparece na tela): ")
    saida = AQUI.parent.parent / "teste_nfe_emitidas"
    saida.mkdir(exist_ok=True)
    respostas = (saida / "respostas.txt").open("a", encoding="utf-8")
    amb = "2" if a.homologacao else "1"

    info = nfse.dados_do_certificado(pfx, senha)
    print(f"Certificado: {info.get('nome', '')} · validade {info.get('validade')}")
    if info.get("cnpj") and info["cnpj"][:8] != chave[6:14]:
        print(f"Aviso: o certificado é do CNPJ {info['cnpj']} e a nota é do CNPJ {chave[6:20]} (raiz diferente).")

    with nfse.contexto_tls(pfx, senha) as ctx:
        cadeia = nfe.cadeia_icp_brasil(saida)
        if cadeia:
            ctx.load_verify_locations(str(cadeia))
        sessao = nfse.sessao_com_certificado(ctx)
        sessao.headers["Accept"] = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
        sessao.headers["User-Agent"] = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) LotiVisse-teste"
        cliente = nfe_emitidas.ClienteSvrsNfe(sessao, ambiente=amb, intervalo=a.intervalo, limite=400)
        achadas = [chave]
        if not a.so_xml:
            try:
                r = cliente.situacao(chave)
                print(f"\n1. controle: {r.cstat} {r.motivo}  protocolo {r.protocolo or '-'}")
                respostas.write(f"{time.strftime('%d/%m/%Y %H:%M:%S')} controle {chave} -> {r.cstat} {r.motivo}\n")
                errada = nfce.montar(chave, chave[22:25], int(chave[25:34]))
                r2 = cliente.consultar(errada)
                print(f"2. cNF errado: {r2.cstat} {r2.motivo[:120]}")
                print("   -> chave verdadeira devolvida: " + ("SIM" if r2.chave == chave else "NÃO"))
                respostas.write(f"cnf-errado {errada} -> {r2.cstat} {r2.motivo} [{r2.chave}]\n")
                if r2.chave != chave:
                    print("   Sem a chave verdadeira, a descoberta pela numeração não funciona para NF-e neste estado.")
                else:
                    s = nfce.EstadoSerie(chave[22:25], chave)
                    nfce.descobrir(cliente, s, historico=a.historico, tolerancia=max(1, a.varrer))
                    print(f"3. varredura da série {s.serie}: {len(s.achadas)} nota(s) achada(s), "
                          f"maior nº {s.maior_numero}, vagos {s.vagos[:20] or 'nenhum'}")
                    for numero, ch in sorted(s.achadas.items()):
                        sit = cliente.situacao(ch)
                        print(f"   nº {numero}: {sit.cstat} {sit.motivo[:60]}  emitida em 20{ch[2:4]}/{ch[4:6]}")
                        respostas.write(f"nota {ch} -> {sit.cstat} {sit.motivo}\n")
                        if sit.cstat in nfce.AUTORIZADA and ch != chave:
                            achadas.append(ch)
            except nfce.Pausa as e:
                print(f"A SVRS pediu para parar: {e}")
            except nfce.ErroNfce as e:
                print(f"Erro: {e}")
                return 1
        if a.xml or a.so_xml:
            print("\n4. XML pelo Portal DF-e da SVRS")
            for ch in achadas[:3]:
                r = nfe_svrs_portal.baixar_xml(sessao, ch, diagnostico=saida / "diagnostico" / ch)
                for i, p in enumerate(r.passos, 1):
                    print(f"   passo {i}: {p.resumo()}")
                if r.xml:
                    (saida / "xml").mkdir(exist_ok=True)
                    (saida / "xml" / f"{ch}.xml").write_bytes(r.xml)
                    print(f"   -> XML BAIXADO: {saida / 'xml' / (ch + '.xml')}")
                else:
                    print(f"   -> sem XML: {r.problema}")
                respostas.write(f"xml {ch} -> {'ok' if r.xml else r.problema}\n")
    respostas.close()
    print(f"\nRegistro em {saida}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
