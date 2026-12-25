# LotiVisse XML · Frentes de trabalho

[Estado e base](STATE.md) · [Plano M01–M09](docs/architecture/MIGRATION-PLAN.md) · [Rotina de engenharia](docs/engineering/ENGINEERING-GUIDELINES.md)

Use este quadro para dividir trabalhos simultâneos. O próximo passo do produto fica em STATE. As sugestões abaixo não atribuem trabalho nem confirmam disponibilidade de outra sessão.

| Frente | Sessão sugerida | Situação na base `61ade39` | Resultado esperado |
|---|---|---|---|
| M03 · Inventário da rota ATF | Claude de João | Proposta, verificar trabalho concorrente | Cada saída tem um destino ou uma razão explícita para permanecer interna. Identificar dependências da cópia antiga. |
| Spec 03, passo 5 · Portal | Claude da PO | A confirmar com quem assumir | Apelido da pasta, bloqueios por empresa e conferência de versões com as permissões corretas. |
| M02/M03 · Revisão integrada | Codex ou outro revisor independente | Revisão parcial | Conferir contratos e impeditivos no SHA entregue. Separar evidência local de homologação. |
| M04 · Outras origens | A definir por origem | Planejada | Migrar com o mesmo publicador, sem interferir nas demais origens. |

## Como coordenar

- Consulte a ponta remota, os PRs e a tarefa vinculada. Registre a reserva na issue ou no PR da frente, com autorização de publicação. Use uma linha com frente, autor, branch, base, arquivos compartilhados, resultado esperado e revisor. Sem canal de publicação, indique que o trabalho é local e que a reserva não está confirmada.
- Uma reserva visível e atual prevalece sobre esta sugestão. Combine alterações em SQL, no contrato do publicador e nos arquivos compartilhados antes de modificar o mesmo trecho. Leitura e revisão podem ocorrer em paralelo.
- Mantenha o andamento no PR da frente. Atualize este quadro ao mudar a divisão de responsabilidades e STATE ao fechar um marco. Evite editar ambos a cada commit.
- Para uma divergência, registre no PR a regra atual, a evidência, a alternativa e o impacto. Encaminhe à PO apenas a escolha que muda o produto. Se ela não estiver presente, deixe a pergunta pendente e siga com a parte independente.

## Primeira entrega sugerida para a sessão de João

Parta do [inventário existente da Spec 03](docs/engineering/V1.0.0-SPEC03-DESENHO.md#7-ordem-de-implementação) e dos [critérios da M03](docs/architecture/MIGRATION-PLAN.md#m03-inventário-e-corte). Não recrie a tabela.

1. Siga um pedido normal de `sefaz_pb` em laboratório, com uma empresa, uma competência e destino isolado. Confira a saída na VPS, o registro do banco e os arquivos vistos pelo escritório.
2. Compare o percurso de XML, ZIP, eventos, DACTE, certidões, faturas, extrato, omissão, cartão, Dossiê MEI e avisos. Confira o material que deve ficar interno. Use evidências existentes quando ainda cobrirem o código. Marque o que foi apenas inspecionado.
3. Se uma saída contratada ainda depender do mecanismo antigo, identifique onde se perde e demonstre o efeito antes de corrigir. Comece pela menor mudança no fluxo novo. Confira o resultado com a cópia antiga excluída só na origem migrada.
4. Sem lacuna demonstrada, registre a evidência e encerre o recorte. Não invente um defeito para justificar um commit. O piloto e a retirada do legado continuam sujeitos aos [critérios de liberação](docs/engineering/RELEASE-CRITERIA.md).
