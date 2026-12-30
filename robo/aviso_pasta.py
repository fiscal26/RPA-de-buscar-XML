"""Spec 03: o "Aviso do Sistema.txt" da competência, com tudo o que o escritório precisa saber antes de importar.

Sem data no texto: ele só muda quando o que há para avisar muda, e aí o arquivo é atualizado no mesmo lugar."""
from __future__ import annotations

from collections.abc import Iterable, Mapping

import arquivos

NOME = "Aviso do Sistema.txt"
# chave em `avisos` -> título e explicação
_ARQUIVOS = {
    "ilegiveis": ("ARQUIVOS QUE NÃO ABRIRAM",
                  "Não foi possível abrir estes arquivos recebidos da Secretaria da Fazenda. Eles não foram colocados nesta pasta. "
                  "Peça a coleta desta competência de novo."),
    "de_fora": ("ARQUIVOS COM NOTAS OU EVENTOS QUE NÃO SÃO DESTA PASTA",
                "Parte deles é de outra empresa ou de outro mês, ou é evento de uma nota que ainda não chegou. Só o que é desta "
                "empresa e desta competência foi colocado nesta pasta."),
    "nao_fiscais": ("ARQUIVOS COM ANEXOS QUE NÃO SÃO NOTAS", "Confira se todas as notas esperadas estão nesta pasta."),
}


def texto(empresa: str, competencia: str, conferencias: Mapping[str, bool], avisos: Mapping[str, Mapping[str, list[str]]],
          ausentes: Mapping[str, int], sem_pdf: Iterable[str], canceladas: Iterable[Mapping] = (), outra: Mapping[str, str] | None = None,
          valores: Mapping[str, tuple[float, float]] | None = None) -> str:
    """`conferencias`: item -> se há uma versão dele na pasta. `canceladas`: {"chave", "valor", "propria", "no_zip"}. `outra`: chave -> pasta
    para onde a nota foi. `valores`: chave da NFC-e -> valor que foi para a pasta e valor de agora. Vazio: não há o que avisar."""
    canceladas = list(canceladas)
    blocos = []

    def bloco(titulo: str, explicacao: str, linhas: Iterable[str]) -> None:
        if linhas := sorted(linhas):
            blocos.append("\n".join((titulo, explicacao, *(f"- {linha}" for linha in linhas))))
    onde = (f"O XML fica em Consulta Monitor Fiscal/{empresa}/{competencia[5:7]}{competencia[:4]}/Canceladas. Se ele não estiver lá, é porque o sistema não o "
            "encontrou.")
    bloco("NOTAS CANCELADAS EMITIDAS POR ESTA EMPRESA", f"Foram canceladas depois de autorizadas e não estão mais nesta pasta. {onde} Lance a "
          "nota como cancelada, sem valores. Se já importou, corrija o lançamento.",
          (_cancelada(c) for c in canceladas if c["propria"] and not c["no_zip"]))
    bloco("NOTAS CANCELADAS RECEBIDAS POR ESTA EMPRESA", f"O emitente cancelou estas notas, e elas não estão mais nesta pasta. {onde} Não importe. "
          "Se já importou, exclua o lançamento da entrada e o crédito do imposto.", (_cancelada(c) for c in canceladas if not c["propria"] and not c["no_zip"]))
    bloco("NOTAS CANCELADAS DENTRO DE UM ZIP JÁ ENTREGUE", "O ZIP não é alterado depois de entregue. Quem importar o ZIP vai lançar estas notas "
          "como válidas. Nas recebidas, exclua o lançamento da entrada e o crédito do imposto. Nas emitidas, corrija o lançamento: a nota fica como "
          f"cancelada, sem valores. {onde}",
          (f"{_cancelada(c)}, {'emitida' if c['propria'] else 'recebida'} por esta empresa" for c in canceladas if c["no_zip"]))
    bloco("NOTAS QUE ESTÃO NA PASTA DE OUTRA INSCRIÇÃO", "São de outra inscrição estadual do mesmo CNPJ e saíram desta pasta. Se já importou nesta empresa, exclua daqui.",
          (f"chave {chave}: pasta {pasta}" for chave, pasta in (outra or {}).items()))
    bloco("NFC-e QUE MUDARAM DE VALOR", "O valor destas notas foi corrigido depois que o XML entrou nesta pasta. O arquivo que está aqui já é o novo. Se já "
          "importou o anterior, exclua o lançamento e importe de novo.",
          (f"{_nota(chave)}, de {_reais(antes)} para {_reais(agora)}, chave {chave}" for chave, (antes, agora) in (valores or {}).items()))
    for entregue, situacao in ((False, "Nenhuma das versões foi colocada nesta pasta."),
                               (True, "Nesta pasta continua a versão que já tinha sido entregue.")):
        bloco("NOTAS EM DUAS VERSÕES", "A mesma nota chegou com conteúdos diferentes. A LotiVisse vai conferir qual delas vale. "
              f"{situacao} Antes de importar, consulte a nota pela chave no site da SEFAZ.",
              (_descrever(i) for i, na_pasta in conferencias.items() if na_pasta == entregue))
    for tipo, (titulo, explicacao) in _ARQUIVOS.items():
        bloco(titulo, explicacao, {nome for do_servico in avisos.values() for nome in do_servico.get(tipo, ())})
    bloco("NOTAS COM VERSÃO MAIS NOVA QUE AINDA NÃO ENTROU",
          "Chegou uma versão mais nova destas notas, como um cancelamento. Elas estão dentro de um ZIP que foi alterado no Drive, e o sistema "
          "não consegue trocar só essas notas. Nesta pasta continua a versão anterior. Peça a coleta desta competência de novo. Se este aviso "
          "continuar, consulte a nota pela chave no site da SEFAZ antes de importar.", {_descrever(i) for do_servico in avisos.values() for i in do_servico.get("presas", ())})
    bloco("CT-e SEM PDF", "O XML destes CT-e está nesta pasta, mas o PDF ainda não foi gerado.", (f"chave {c}" for c in sem_pdf))
    bloco("NOTAS QUE NÃO VIERAM NA ÚLTIMA COLETA",
          "Já tinham sido entregues e não vieram desta vez. Elas continuam nesta pasta. Consulte no site da SEFAZ se ainda valem.",
          (f"{arquivos.TIPOS.get(servico, servico)}: {n}" for servico, n in ausentes.items()))
    if not blocos:
        return ""
    mes = f"{competencia[5:7]}/{competencia[:4]}"
    return "\n\n".join(("AVISO DO SISTEMA", f"Empresa: {empresa}\nCompetência: {mes}", *blocos)) + "\n"


def _cancelada(c: Mapping) -> str:
    chave, valor = c["chave"], c["valor"]
    return f"{_nota(chave)}{'' if valor is None else f', {_reais(valor)}'}, chave {chave}"


def _nota(chave: str) -> str:
    return f"{'NFC-e' if chave[20:22] == '65' else 'NF-e'} número {int(chave[25:34])}, série {int(chave[22:25])}"


def _reais(valor: float) -> str:
    return "R$ " + f"{valor:,.2f}".translate(str.maketrans(",.", ".,"))


def _descrever(item: str) -> str:
    tipo, chave, *_ = item.split(":")
    return f"chave {chave}" if tipo == "nota" else f"evento da chave {chave}"
