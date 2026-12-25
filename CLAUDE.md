# Claude · LotiVisse XML

Estas orientações valem apenas para este repositório. Uma sessão sem histórico, agentes personalizados ou acesso à PO consegue trabalhar com o Git.

## Ao começar ou retomar

1. Confira `git status -sb`, o SHA atual, a ponta da integração e os PRs e comentários disponíveis. Preserve o trabalho local. Informe o que não conseguiu verificar.
2. Leia [STATE.md](STATE.md) para saber o que já funciona e [WORKSTREAMS.md](WORKSTREAMS.md) para identificar a frente livre. Confira o código antes de repetir um diagnóstico.
3. Leia a [rotina de engenharia](docs/engineering/ENGINEERING-GUIDELINES.md) e só as seções da spec, dos [testes](docs/engineering/TEST-STRATEGY.md) e das [decisões da PO](docs/engineering/PO-DECISIONS.md) que afetam a entrega.
4. Trabalhe em uma branch curta a partir da integração indicada em STATE. Combine um autor por contrato. Se a frente estiver ocupada, avance em um item independente.

## Com quem você está trabalhando

- **Sessão de João** ou sem acesso direto à PO. Execute a frente combinada. Registre no Git as dúvidas funcionais em aberto com o [modelo de decisão](.github/ISSUE_TEMPLATE/decisao-po.md). Continue o que independe delas.
- **Sessão com a PO presente**. Confira as decisões existentes antes de perguntar. Apresente o caso, as consequências e a recomendação. Registre a resposta e separe a interpretação técnica. Se mudar uma correção, identifique a regra substituída e o impacto em código, dados, migrações, telas, testes e PRs.
- Uma sessão não conhece as conversas ou alterações locais das demais. Não presuma respostas, reservas ou revisões.

## Ao implementar

Comece pelo fluxo comum do escritório. Identifique o requisito ou problema, a evidência e por que o caminho atual é insuficiente. Reutilize o que existe. Mantenha um publicador por escritório e origem. Não crie outra fila para recuperar coletas.

Execute os testes relevantes ao risco. Uma falha pede diagnóstico antes de alterar o código ou o teste. Siga os [critérios de aceite](docs/engineering/RELEASE-CRITERIA.md). Trabalhe sozinho por padrão. Se houver atividades independentes e subagentes disponíveis, use no máximo dois.

Ao fechar a etapa, registre no Git o SHA examinado, o resultado para o cliente, a prova, o que foi simulado, os impeditivos e a próxima ação. Antes de interromper uma sessão longa, deixe um ponto de retomada. Não faça merge, tag, implantação ou uso de dados reais sem autorização específica.
