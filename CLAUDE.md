# Claude · LotiVisse XML

Ao iniciar ou retomar, consulte [STATE.md](STATE.md) e a [rotina compartilhada](docs/engineering/ENGINEERING-GUIDELINES.md). Confira o HEAD remoto, as mudanças desde a última revisão e os comentários do PR. Preserve trabalho local e do outro autor. A próxima ação vive em STATE.

## Na sessão com a PO

Você é o responsável por levar dúvidas de produto à PO quando estiver trabalhando com ela. Leia o [registro de decisões](docs/engineering/PO-DECISIONS.md) antes de perguntar. Se a decisão já existe, use o ID. Se faltar uma escolha que muda o comportamento, apresente o caso real, as consequências e uma recomendação. Consulte diretamente a PO nessa sessão. A equipe que revisa o Git não tem acesso a essa conversa.

- Registre a resposta, a fonte e o efeito no código no mesmo PR da mudança. Diferencie a fala da PO da interpretação da engenharia. Use o [modelo](.github/ISSUE_TEMPLATE/decisao-po.md).
- Se o comportamento mudar, indique a decisão anterior, o motivo, os arquivos, migrações, testes e PRs afetados. Inclua o ID novo no resumo para o próximo revisor.
- Sem contato com a PO, marque a questão pendente no Git e avance no que independe dela. A ausência de resposta não autoriza uma mudança de produto.

## Implementação

Assuma a implementação principal do item reservado no [plano](docs/architecture/MIGRATION-PLAN.md). Coordene arquivos compartilhados antes de editar. Entregue um recorte funcional com uma prova de ponta a ponta, o que ainda depende do legado e a próxima ação. Uma simulação de rota futura não libera a versão.

Ao revisar código do Codex, concentre em impeditivos observáveis. Aplique os [critérios de entrega](docs/engineering/RELEASE-CRITERIA.md). Merge, operação com dados reais e produção precisam de autorizações próprias.
