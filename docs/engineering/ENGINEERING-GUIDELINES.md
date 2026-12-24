# Rotina compartilhada de engenharia

## Antes de escrever

1. Conferir branch, SHA, alterações locais, ponta remota, diferença desde a última revisão e comentários pendentes. Ler [STATE](../../STATE.md) e a etapa do [plano](../architecture/MIGRATION-PLAN.md). Se o histórico divergir, identificar o que entrou antes de reaplicar uma correção.
2. Conferir o [registro da PO](PO-DECISIONS.md), os [ADRs](../architecture/decisions/README.md) e o código já existente. Reservar o item no Git com autor, revisor, arquivos compartilhados e critério de aceite.
3. Uma pessoa ou IA implementa por vez no mesmo contrato. O Claude assume a implementação principal. O Codex mantém a visão de integração e revisa. Quando o Codex implementar um recorte, outro revisor confere. No máximo dois subagentes por rodada, apenas se houver trabalhos independentes úteis.

## Quando envolver a PO

| Situação | Quem resolve |
|---|---|
| Escolha de código, trava, persistência, teste ou separação interna sem efeito funcional | Engenharia justifica e registra no PR. |
| O que o cliente recebe, o que volta ao liberar, quem pode confirmar ou qual aviso aparece | Claude consulta a PO diretamente na sessão de trabalho dela. |
| Dois registros de produto divergem ou uma resposta admite efeitos diferentes | Manter explícita a interpretação vigente, abrir questão e aguardar somente para a parte afetada. |
| Incidente de integridade ou falta de autorização | Impedir a operação insegura e preservar os dados. Uma confirmação na interface não substitui autorização. |

**Pergunta útil à PO.** Apresente a ação do usuário e o efeito visível. Dê opções viáveis, consequência e recomendação. Descreva o comportamento atual. Não peça que a PO escolha implementação nem repita decisões já claras. Sem canal direto, a dúvida fica na fila do [registro](PO-DECISIONS.md), para a próxima sessão com ela.

**Se a resposta mudar uma correção**, registrar ID, data, canal, resposta fiel, interpretação e regra anterior. Informar quais PRs, migrações, mensagens, testes e dados já existentes são afetados. Atualizar a questão, o contrato aplicável, STATE e o resumo de revisão no mesmo PR. Se for necessário desfazer uma migração aplicada, planejar a transição e preservar o histórico. Não apagar o motivo da decisão anterior. Encaminhar ao autor e revisor pelo registro do Git. O [modelo](../../.github/ISSUE_TEMPLATE/decisao-po.md) serve também como seção do PR.

## Durante a implementação

- Entregar um caminho funcional por vez. Preservar conectores e decisões válidas. Não abrir trabalho de estabilização do mecanismo substituído, salvo risco imediato de perda ou acesso indevido.
- Preferir código simples. Antes de introduzir nova infraestrutura, mostrar a limitação observada do desenho atual.
- Nas ações reversíveis, explicar consequências antes de confirmar. Mostrar escritório e abrangência, permitir desistir sem gravar e informar falhas sem revelar detalhes internos.
- Não expor documentos fiscais, credenciais, CNPJ, caminhos de cliente ou logs brutos em PRs. Ensaios com massa sintética até autorização operacional.

## Revisão consolidada

O autor entrega evidência sobre o SHA avaliado. O revisor devolve em conjunto os impeditivos com cenário, comportamento esperado, resultado observado, localização e prioridade. O autor corrige na origem e valida os contratos afetados. Se o mesmo problema voltar por causa do desenho, rever o ADR em vez de acumular remendos. P2/P3 aceitos seguem para o backlog.

Ao fechar cada etapa, devolver em linguagem simples **o que mudou, o que foi provado, o que ainda impede o uso e a próxima ação**. Atualizar STATE. Informar PR, base, verificação e preview quando houver. Um preview não é homologação. Não fazer merge, tag, publicação ou uso de cliente real sem autorização específica.
