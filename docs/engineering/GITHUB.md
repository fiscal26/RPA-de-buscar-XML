# GitHub · Coordenação da V1.1

## Onde trabalhar

A integração atual é a branch `release/v1.0.0-stabilization` do [PR #78](https://github.com/fiscal26/RPA-de-buscar-XML/pull/78). O nome V1.1 identifica a meta de produto. O PR #78 continua apontando para `homologacao`.

1. Compare a ponta remota com [STATE](../../STATE.md) e confira os PRs em andamento. Não reimporte `38af47a`, já incorporado por `2ce8643`.
2. A partir da mesma base, reserve um item e abra uma branch curta, por exemplo `claude/m02-registro` ou `codex/m02-contraprova`. Combine um único autor para alterações no mesmo contrato. O revisor pode trabalhar em leitura.
3. Abra o PR contra a base de integração. Use o [modelo](../../.github/pull_request_template.md). Registre resultado, risco e prova no Git. Se a base avançar, confira o impacto no recorte antes de integrar.
4. Se a equipe criar `migration/v1.1`, partir do código integrado conferido. Atualizar STATE e a base dos PRs coordenadamente antes de passar a usá-la. Evitar duas linhas concorrentes de migração.
5. A promoção para homologação e produção é separada. Não habilitar merge automático.

## Quadro de acompanhamento

Usar [o plano M01–M09](../architecture/MIGRATION-PLAN.md) como quadro versionado até a configuração do GitHub Projects. Evitar duplicar o mesmo item aberto.

- Projeto e marco propostos — **V1.1 — Primeiros clientes**.
- Uma issue por etapa, usando o [modelo de migração](../../.github/ISSUE_TEMPLATE/migracao.md). Criar subtarefas quando houver outro dono ou dependência independente.
- Colunas — Backlog → Pronto → Desenvolvimento → Revisão → Validação → Concluído. Impedido identifica uma dependência verificável, com responsável pelo desbloqueio e atividade que pode avançar em paralelo.
- Campos — etapa, prioridade, autor, revisor, origem, dependência, SHA avaliado, evidência e próxima ação.
- Etiquetas propostas — `P0-critical`, `P1-blocker`, `P2-improvement`, `P3-backlog`, `architecture`, `migration`, `po-decision`, `needs-review`, `legacy`.

Para dúvida funcional, usar o [modelo de consulta](../../.github/ISSUE_TEMPLATE/decisao-po.md). Registrar a decisão durável no [livro da PO](PO-DECISIONS.md), mesmo se a issue for encerrada. Os modelos deste PR podem ser usados diretamente pelos links da branch. Sua exibição automática depende da integração na branch padrão.

## Automação proposta

Separar os trabalhos por impacto. Executar com acesso de leitura, dados fictícios e sem segredos de clientes. Não instalar serviços na VPS em uma validação de PR.

| Evento | Seleção | Resultado esperado |
|---|---|---|
| Só documentação | Referências, links relativos, IDs, formato e escopo do diff | Nenhuma mudança de runtime |
| Portal | Tipagem, build e testes relacionados às telas e contratos alterados | Compilação e comportamento verificáveis |
| Banco | Migração sobre versão anterior, instalação limpa e permissões | Mesma regra nos dois caminhos |
| Robô e entrega | Casos por origem, PostgreSQL temporário e rclone com destino local | Arquivos, recibos e retomada conferidos |
| Candidato | Regressão integrada do escopo, relatório de pulados e pendências por SHA | Evidência para M08, sem implantação automática |

O [exemplo de workflow](WORKFLOW-EXAMPLE.md) é uma proposta para revisão separada. Este pacote documental não provisiona Projects, etiquetas, marcos, regras de proteção nem executores.

## Exemplo de revisão para a próxima sessão

**M03 · T05 · Alterações necessárias.** O publicador recusou o pedido cancelado. A cópia periódica enviou o XML e o PDF e os dois recibos continuaram cancelados. Ver [contraprova](TEST-STRATEGY.md). Aplicar ADR-002. Aceitar quando a rota suportada entregar apenas o autorizado e não houver dependência do timer para os documentos da origem.

## Início de sessão do Claude

> Leia CLAUDE.md e STATE.md na branch de integração. Confira commits e revisões posteriores à base registrada. Identifique a etapa, o resultado esperado e as decisões aplicáveis. Leve as perguntas de produto pendentes à PO nesta sessão, registre a resposta e o efeito sobre a implementação. Avance no fluxo novo sem duplicar o trabalho do outro autor. Entregue a prova do recorte, impeditivos reais e o próximo passo no Git.
