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
          ausentes: Mapping[str, int], sem_pdf: Iterable[str]) -> str:
    """`conferencias`: item -> se há uma versão dele na pasta. Vazio: não há o que avisar."""
    blocos = []

    def bloco(titulo: str, explicacao: str, linhas: Iterable[str]) -> None:
        if linhas := sorted(linhas):
            blocos.append("\n".join((titulo, explicacao, *(f"- {linha}" for linha in linhas))))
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


def _descrever(item: str) -> str:
    tipo, chave, *_ = item.split(":")
    return f"chave {chave}" if tipo == "nota" else f"evento da chave {chave}"
