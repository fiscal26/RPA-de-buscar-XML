# Rotina compartilhada de engenharia

## Antes de escrever

1. Conferir branch, SHA, alterações locais, ponta remota, diferença desde a última revisão e comentários pendentes. Ler [STATE](../../STATE.md) e a etapa do [plano](../architecture/MIGRATION-PLAN.md). Se o histórico divergir, identificar o que entrou antes de reaplicar uma correção.
2. Conferir o [registro da PO](PO-DECISIONS.md), os [ADRs](../architecture/decisions/README.md) e o código já existente. Combinar o escopo conforme [frentes de trabalho](../../WORKSTREAMS.md).
3. Um autor por contrato. A sessão de João e a sessão com a PO podem implementar itens distintos. Codex revisa a integração e também pode assumir um item com revisão independente. Trabalho individual é o padrão. No máximo dois subagentes por rodada, somente se disponíveis e úteis.

## Decidir antes de implementar

Para uma correção, responda em poucas linhas no PR ou no registro da tarefa, sem criar outro documento.

- Qual operação do escritório falha e qual é o resultado esperado? Aponte a decisão, o contrato ou a garantia de integridade.
- Qual é a evidência no fluxo em uso? Mostre a reprodução, o trecho executável ou a diferença entre o arquivo esperado e o recebido. Identifique o ambiente. Uma simulação demonstra o comportamento naquele cenário, sem medir frequência em cliente.
- O que o caminho existente deixa de atender? Considere aviso, confirmação ou procedimento operacional disponível. Se bastar, evite criar uma nova automação.

Sem evidência, limite a investigação ao caminho relevante. Se não houver impacto demonstrável nem requisito em aberto, encerre o diagnóstico. Não promova hipóteses a P1. Um risco concreto de perda, publicação indevida ou acesso entre escritórios merece ação mesmo antes de um incidente em cliente. Classifique pelo [impacto e alternativa disponível](RELEASE-CRITERIA.md).

Para funcionalidade prevista, comece pela decisão e pela saída esperada. Não exija um defeito para avançar uma migração aprovada.

## Quando envolver a PO

| Situação | Quem resolve |
|---|---|
| Escolha de código, trava, persistência, teste ou separação interna sem efeito funcional | Engenharia justifica e registra no PR. |
| O que o cliente recebe, o que volta ao liberar, quem pode confirmar ou qual aviso aparece | A sessão com acesso direto consulta a PO. As demais registram a pergunta para essa sessão. |
| Dois registros de produto divergem ou uma resposta admite efeitos diferentes | Manter explícita a interpretação vigente, abrir questão e aguardar somente para a parte afetada. |
| Incidente de integridade ou falta de autorização | Impedir a operação insegura e preservar os dados. Uma confirmação na interface não substitui autorização. |

**Pergunta útil à PO.** Apresente a ação do usuário e o efeito visível. Dê opções viáveis, consequência e recomendação. Descreva o comportamento atual. Não peça que a PO escolha implementação nem repita decisões já claras. Sem canal direto, a dúvida fica na fila do [registro](PO-DECISIONS.md), para a próxima sessão com ela.

**Se a resposta mudar uma correção**, registrar ID, data, canal, resposta fiel, interpretação e regra anterior. Informar quais PRs, migrações, mensagens, testes e dados já existentes são afetados. Atualizar a questão, o contrato aplicável, STATE e o resumo de revisão no mesmo PR. Se for necessário desfazer uma migração aplicada, planejar a transição e preservar o histórico. Não apagar o motivo da decisão anterior. Encaminhar ao autor e revisor pelo registro do Git. O [modelo](../../.github/ISSUE_TEMPLATE/decisao-po.md) serve também como seção do PR.

## Durante a implementação

- Entregar um caminho funcional por vez. Preservar conectores e decisões válidas. Não abrir trabalho de estabilização do mecanismo substituído, salvo risco imediato de perda ou acesso indevido.
- Prefira a menor alteração que resolva a causa. Para propor uma tabela, fila, serviço ou abstração, mostre qual limitação exige isso. Reutilize registro e autorização do banco. Só o publicador escreve na pasta migrada. Não estabilize em paralelo uma cópia legada que será retirada.
- Se o usuário puder decidir com segurança, apresente a consequência e permita desistir. Na suspensão, explique o cancelamento das coletas, o destino do material pronto e a necessidade de novo pedido. Uma confirmação nunca permite ignorar isolamento ou sobrescrever documento sem autorização.
- Não expor documentos fiscais, credenciais, CNPJ, caminhos de cliente ou logs brutos em PRs. Ensaios com massa sintética até autorização operacional.

## Revisão consolidada

Use a [estratégia de testes](TEST-STRATEGY.md). O autor entrega evidência sobre o SHA avaliado. O revisor devolve em conjunto os impeditivos com cenário, comportamento esperado, resultado observado, localização e prioridade. O autor corrige na origem e valida os contratos afetados. Se o mesmo problema voltar por causa do desenho, rever o ADR em vez de acumular remendos. P2/P3 aceitos seguem para o backlog. Reabra um ponto encerrado com nova evidência, regressão ou mudança de contrato.

Ao fechar cada etapa, devolver em linguagem simples **o que mudou, o que foi provado, o que ainda impede o uso e a próxima ação**. Atualizar STATE. Informar PR, base, verificação e preview quando houver. Um preview não é homologação. Não fazer merge, tag, publicação ou uso de cliente real sem autorização específica.
