# Aceite da V1.1 para os primeiros clientes

**100% funcional** significa que os impeditivos para uso real no escopo acordado foram resolvidos. A avaliação se refere a um candidato identificado por SHA e configuração. Não exige backlog vazio.

| Grau | Exemplo | Consequência |
|---|---|---|
| P0 · Crítico | Perda ou corrupção, acesso indevido, documento de outro escritório ou publicação sem autorização | Interromper a operação afetada. Bloqueia liberação. |
| P1 · Impeditivo | Documento necessário não chega, importação inviável, fila presa ou sucesso falso sem alternativa segura | Corrigir e demonstrar a resolução antes da entrega. |
| P2 · Relevante | Há alternativa operacional segura e compreensível | Postergar somente com impacto, alternativa, responsável e aceite de produto registrados. |
| P3 · Melhoria | Ajuste que não impede o uso nem compromete dados | Registrar no backlog e priorizar por uso real. |

A classificação depende do impacto. Um P2 sem alternativa segura vira impeditivo. Uma capacidade só sai do escopo com decisão explícita da PO e isolamento demonstrado.

## Verificação do candidato

- [ ] Todos os P0/P1 aplicáveis encerrados com evidência após a última mudança relevante.
- [ ] Todos os serviços e documentos contratados chegam à empresa e competência corretas, sem duplicação ou substituição indevida. Importação conferida no Domínio.
- [ ] A rota nova funciona com o mecanismo antigo desligado no escopo migrado. Reativação, substituição e manutenção manual não oferecem atalhos de escrita.
- [ ] Cancelamento, suspensão, retomada e repetição cumprem o [registro vigente](PO-DECISIONS.md). Nenhuma tentativa antiga altera o novo resultado.
- [ ] Queda do destino e reinício recuperam o trabalho sem consulta fiscal adicional. Falha de PDF não oculta XML válido. Recibo, conflito e retenção conferidos.
- [ ] Usuário entende pendências e consegue agir. P2 e P3 remanescentes têm tratamento documentado.
- [ ] Homologação V08 autorizada e executada no escopo real, revisão independente e aceite humano registrados para o candidato.

## Resultado

**Em desenvolvimento** quando há impeditivo, dependência do legado ou prova essencial ausente. **Apto para homologação** quando há evidência local integrada e faltam verificações reais. **Apto para cliente** somente com os itens acima atendidos. Registrar separadamente a autorização de publicação, a versão efetivamente implantada e o plano de recuperação.
