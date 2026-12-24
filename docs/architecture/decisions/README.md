# Decisões de arquitetura · V1.1

Registro de 24/12/2026. Responsável pela manutenção técnica deste conjunto — coordenação de engenharia. O estado de uma decisão descreve a direção escolhida. A implementação e as provas ficam em [STATE](../../../STATE.md). Para alterar uma decisão, registre o motivo, o impacto e o ID que a substitui. Preserve a versão anterior no histórico.

## ADR-001 · Separar coleta, armazenamento e entrega

**Direção aprovada para piloto pela PO, PO-78-31.** Uma falha no Drive não deve ocupar a fila fiscal. Em vez de manter a conexão fiscal aberta durante o envio, terminar a coleta com registro durável e retomar a entrega separadamente. A engenharia responde pela integração. Aceite em M02 com o destino indisponível e sem segunda consulta fiscal.

## ADR-002 · Um publicador por pasta

**Direção técnica acordada.** O timer consegue entregar um pedido cancelado. A alternativa de espalhar filtros pelos dois mecanismos mantém duas autoridades. A rota de cada escritório e origem designa um único publicador. O autor da entrega deve provar em M03 que os demais caminhos não escrevem na pasta, mesmo após reativação.

## ADR-003 · Migrar antes de retirar

**Direção técnica acordada.** Desligar o timer para todo o escritório deixaria documentos sem entrega. Migrar por origem com ambiente de teste isolado, preservar o legado fora dela e impedir retorno automático. A coordenação agenda a remoção em M09, após homologação e confirmação de cobertura.

## ADR-004 · Registro persistente por documento

**Direção técnica acordada.** Uma pasta não explica qual pedido autorizou um arquivo. Aproveitar o banco e registrar identidade, versão, vínculos, destino e recibo. O autor de M02 evita uma segunda fila e prova a retomada após queda entre escrita e confirmação.

## ADR-005 · Recuperar sem recapturar

**Direção técnica acordada.** Repetir uma coleta fiscal para corrigir falha de transporte custa tempo e pode mudar o resultado. Reenviar os dados preservados, conferir o conteúdo existente e pedir intervenção quando houver conflito. A equipe da fila valida em M05 que o reenvio não entra na repetição fiscal das 22h.

## ADR-006 · Validar por risco

**Direção técnica acordada.** A suíte completa a cada edição custa tempo e não mede por si só a integridade de uma entrega. Autor executa os casos ligados ao contrato alterado e revisor faz uma contraprova consolidada. Usar regressão mais ampla no candidato integrado. Critérios e exceções na [estratégia](../../engineering/TEST-STRATEGY.md).

## ADR-007 · Aceitar pela utilização real

**Critério definido pelo responsável do projeto.** A meta de 100% é entregar com os impeditivos resolvidos. Não exigir backlog vazio. Engenharia demonstra a operação, PO decide o impacto aceitável no produto e a equipe responsável autoriza a liberação. Aplicar os [critérios](../../engineering/RELEASE-CRITERIA.md) em M07 e M08.

## Próxima decisão

Usar o próximo ID livre. Registrar contexto, opção escolhida, alternativas, custo, responsável, estado, prova e vínculos ao PR e à decisão de produto quando aplicável. Uma recomendação da IA continua proposta até aceite.
