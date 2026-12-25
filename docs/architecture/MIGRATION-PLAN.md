# Migração V1.1 · Primeiros clientes

[Estado atual](../../STATE.md) · [Contratos](ARCHITECTURE-V1.1.md) · [Aceite](../engineering/RELEASE-CRITERIA.md) · [Como revisar](../engineering/ENGINEERING-GUIDELINES.md)

A prioridade é construir um caminho funcional completo e substituir o antigo com prova. Não há uma etapa separada para estabilizar o legado. A V1.1 reaproveita as specs 01–06 e a [matriz de pendências](../engineering/V1.0.0-ESTABILIZACAO-PLANO.md). Os IDs M01–M09 indicam a sequência nova.

## Marcos da migração

Referência de código em `61ade39`. Consulte [STATE](../../STATE.md) para a próxima ação e [WORKSTREAMS](../../WORKSTREAMS.md) para a divisão de trabalho.

| Item | Situação | Responsável sugerido | Saída verificável |
|---|---|---|---|
| M01 · Direção e contratos | Plano integrado no [#81](https://github.com/fiscal26/RPA-de-buscar-XML/pull/81) | Codex e Claude | Uma base comum, decisões rastreáveis e responsáveis definidos. |
| M02 · Fluxo mínimo | Implementado no laboratório, revisão parcial | Autor da entrega | Uma coleta fiscal sintética chega ao destino uma vez, com registro e retomada, em ambiente isolado. |
| M03 · Documentos do ATF | Parcial, conferir inventário e portal | Autores por frente | Cada saída tem destino ou motivo explícito de retenção. Nenhum documento do piloto exige o timer antigo. |
| M04 · Demais origens | A fazer | Autor por origem | NFS-e, CT-e, monitores e MEI integrados e conferidos na estrutura do Domínio. |
| M05 · Operações | Parcial, PO-78-38 implementada no código | Autor da fila | Pausa, retomada, cancelamento, suspensão, liberação, janela de 30 minutos e repetição das 22h verificados no fluxo novo. |
| M06 · Comunicação | Parcial | Autor do portal | Usuário vê consequências, primeira falha, recuperação, pendências e ação disponível. |
| M07 · Estabilização | A fazer | Codex revisa, autor corrige | Impeditivos da versão integrada resolvidos. Pendências aceitas com dono, impacto e alternativa. |
| M08 · Homologação | Aguarda V08 | Equipe e PO | Mesmo candidato validado no ambiente autorizado com evidências e aceite humano. |
| M09 · Retirada | Após M08 | Autor e revisor independente | Uso do legado zerado no escopo, desligamento demonstrado e remoção revisada em PR próprio. |

## M02 fluxo mínimo

**Critérios para revisar o que já existe.** Um escritório fictício, uma empresa, uma competência e um pedido ATF. Conferir a implementação a partir do passo 2 do [desenho 03](../engineering/V1.0.0-SPEC03-DESENHO.md). Reutilizar os conectores que funcionam e a seleção de `robo/selecao.py`.

- Definir a identidade de pasta, item e versão. Persistir a intenção antes de gravar no destino.
- Integrar seleção, registro, publicador e confirmação. Provar a retomada se o destino falhar e se faltar apenas o recibo.
- Executar o percurso em destino isolado, com cópia antiga fora da origem. Incluir XML e PDF de CT-e e um ZIP com chave repetida.
- Registrar resultados por arquivo. Diferenciar teste de componente, ensaio isolado e ativação suportada pelo banco.

A prova local de M02 cobre o núcleo em isolamento. A pasta real do piloto só muda de rota depois de M03. A frente de entrega continua aberta até a exclusividade ser demonstrada no conjunto integrado.

## M03 inventário e corte

| Saída | Regra para aceitar |
|---|---|
| XML, ZIP e eventos | Uma versão importável por chave. Nada se perde entre lotes parciais. Conflitos seguem PO-78-33. |
| PDF de CT-e e XML | Entrega independente. Falha do DACTE não retém o XML (N7). DANFE agrupado da NF-e do ATF continua fora da V1. |
| Certidões, faturas, extrato, omissão e cartão | Cada arquivo pertence à empresa, serviço, competência e pedido corretos. Repetição não gera cópia indevida. |
| Dossiê MEI | Planilha atualizada com segurança. Manter o JSON interno fora do Drive. |
| Avisos, anexos ilegíveis e conferência | Destinar avisos ao canal previsto. Preservar o material de conferência internamente. Não publicar versões divergentes nem documentos ilegíveis como válidos. |
| Outros arquivos encontrados | Classificar origem, dono, regra de substituição e destino. Resolver qualquer saída necessária sem responsável antes do corte. |

Usar `robo/observar_entregas.py` no laboratório. Comparar inventário local, registro e Drive. Conferir os cinco caminhos de escrita da [arquitetura](ARCHITECTURE-V1.1.md) e repetir a [prova](../engineering/TEST-STRATEGY.md). Um arquivo ausente não se resolve removendo-o da amostra. A cobertura vale por origem. Não excluir todas as pastas do escritório de uma vez.

## M04 a M09 · Pendências a transportar

- **M04** · R32 e PO-78-34/35. NFS-e com lote importável e notas individuais à parte. Código único e apelido. Validar as pastas por origem e o cadastro da filial. R41–R47 têm prova local, manter os contratos dos monitores.
- **M05** · N1, N2, N3, N5 e T05. Diferenciar pedido cancelado de nota fiscal cancelada. Q-V11-01 respondida: a suspensão cancela as coletas e a liberação exige novo pedido (PO-78-38).
- **M06** · R35/T08, R49 e PO-78-36/37. Conferir erro de ciência na tela mesmo com correção local no robô. Verificar a ciência de saltos por usuário do escritório.
- **M07** · R09, R11/N4, N7 e N8. Sem sucesso falso, duplicação ou descarte de pendências. Rever os limites da busca por número sem reabrir o motor inteiro.
- **M08** · Matriz 06 e V08. Homologar ATF, SEFAZ/SVRS, Supabase, VPS, agendador, Drive e importação no Domínio conforme o escopo autorizado. Conferir duas filas reais, cancelamento, retenção, resposta 526 e recuperação. P3/P4 do registro da PO permanecem identificadas até decisão.
- **M09** · Identificar chamadores, rotinas agendadas, configurações, permissões e testes obsoletos. Preservar o histórico e os documentos do cliente. Remover somente após a prova de independência e revisão do plano de recuperação.

A cada marco, atualizar STATE e a tarefa correspondente. A implantação para clientes e a remoção do legado exigem decisões próprias. A [organização no GitHub](../engineering/GITHUB.md) mostra como acompanhar a execução.
