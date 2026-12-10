# LotiVisse — Independent Engineering Review V5 / Correction Specification

**Data:** 09/12/2026  
**PR:** #75 — B04, cadastro, convite e recuperação  
**Base:** homologacao@841da517c1774b49cf4a38560de75766c85b4bb3  
**Candidato funcional revisado:** 93314c36d398812059574eb4760eee1ad62d08a5  
**Candidato anterior:** 95d2e9be73c0aa1064bc05c40c048130f884a582  
**Parecer:** CHANGES_REQUESTED. Não é autorização de merge, deploy ou operação.  
**Responsável pela implementação:** desenvolvedor do PO, na branch deste PR.  
**Responsável pelo aceite:** revisão independente e aprovação humana.

## 0. Leitura obrigatória e autoridade

Esta é uma especificação de resultados e de método, não uma lista de soluções a copiar. O agente deve agir como Staff Engineer: descobrir causas adicionais no mesmo recorte, escolher a solução mais coerente, justificar trade-offs, corrigir regressões e demonstrar resultados. Não limitar a investigação às linhas ou exemplos aqui indicados. Não converter esta autonomia em autorização de expansão silenciosa de escopo.

Não iniciar a implementação repetindo a auditoria geral nem gerando outro pacote de planos concorrentes. Primeiro reconciliar o que já existe; depois executar a correção. A revisão v4, esta v5, os contratos confirmados do PO e as evidências históricas são cumulativos, exceto onde uma decisão posterior explícita os substitui. Não revogar decisões por conveniência.

O objetivo desta rodada não é economizar tokens, créditos do Codex, chamadas de ferramentas ou tempo de raciocínio. Não estabelecer teto arbitrário de arquivos, profundidade, etapas, contexto ou testes necessários. Use o esforço adequado à engenharia. Evitar trabalho duplicado é diferente de omitir fontes, análise ou validação. Se o ambiente impuser um limite real, documente o ponto exato e a consequência; não declare conclusão. Controles legítimos de custo e cotas dos provedores operacionais permanecem válidos: não consumir APIs pagas, dados reais, credenciais, ambientes externos ou produção sem autorização.

## 1. Contexto factual, decisão e alcance

A revisão v4 identificou cadastro persistido sem caminho de ativação utilizável quando a origem HTTPS faltava. O candidato 93314c3 implementou validação prévia, reenvio administrativo, alternativa por senha provisória, estados de aviso/sucesso e 12 jornadas locais. O autor relata contraprova no SHA anterior, 161 testes Node, 26 verificações de interface, typecheck e build aprovados.

Esses avanços devem ser preservados. A escolha de validação antecipada combinada com retomada administrativa é aceitável. Não se exige tabela de ativação, nova fila, framework, refatoração global de autenticação ou migração por princípio. O significado de Ativo como autorização administrativa, não ativação comprovada, é uma limitação documentada. Não inventar estado persistido nem alegar comprovação de recebimento do e-mail.

O novo candidato não está aceito. Há inconsistências de configuração e de semântica operacional, insuficiência de evidência de autorização, dependências não suficientemente caracterizadas e confiabilidade do laboratório a esclarecer. Esta revisão é estática; não reexecutou as suítes. Não afirma incidente, vazamento ou falha real de isolamento. Atribua a cada achado confiança e evidência próprias.

**Escopo desta reprovação:** RV4-B04-01/Q01, consumidores de convite e recuperação efetivamente modificados e regressões do novo reenvio; SEC-FIND-006/014 apenas no recorte tratado. B04 transversal, Q02–Q08, política geral de sessão/RLS e auditoria de segurança continuam com aceite próprio. Os problemas B01, B02 e B03 não devem ser implementados neste PR.

## 2. Fontes de verdade e gate de contexto (antes de editar)

### 2.1 Fontes mínimas

- AGENTS.md realmente carregados, hierárquicos, instruções do workspace e, se aplicável, CLAUDE.md. Identificar versão e precedência, sem revelar instruções privadas ou credenciais.
- Fundação F00: 00-RESUMO-PRODUTO, 01-ENTREVISTA-E-PENDENCIAS, 02-AS-IS, 03-REQUISITOS-E-CONTRATOS, 06-PLANO-DE-DESENVOLVIMENTO, 07-HANDOFF e ADRs pertinentes. Preservar ENT-025/026, REQ-ACESSO-001, GOV-001 e decisões posteriores confirmadas.
- MASTER-SPEC.md, STATE.md e B04-security.md (G01–G10, Q01–Q08); versões vigentes compartilhadas com João/Codex X.
- Pacote de reconciliação: AGENTS proposto, 00-INICIAR, 01-RECONCILIAR-FONTES, 03-MAPA-DE-PROBLEMAS, 04-EXECUCAO-E-ACEITE, 05-REGISTROS; decisões v3 do PO e conferência independente de 09/12.
- Pareceres de engenharia 03, 06 e 07/12 (achados históricos, documentação, arquitetura, testes, matriz de rastreabilidade); auditoria de segurança, registro, matriz, resultados, padrão de desenvolvimento seguro e critérios de remediação pertinentes.
- [Review v4](https://github.com/fiscal26/RPA-de-buscar-XML/pull/75#issuecomment-7556753024), [retorno do autor](https://github.com/fiscal26/RPA-de-buscar-XML/pull/75#issuecomment-7568594359), relatório versionado docs/reviews/b04-pr75-recuperacao-convite.md e código real em SHA fixo.

Não presumir que uma fonte que existe no computador de João existe no computador do PO. O relatório do autor confirmou recuperação apenas parcial dessas fontes. O AGENTS versionado no candidato ainda aponta para main/codex/trabalho, em conflito com GOV-001 e o fluxo específico homologacao. Os caminhos canônicos de F00, MASTER-SPEC e STATE não foram encontrados no SHA nos caminhos examinados. Não afirmar que estão em nenhum outro lugar sem procurar. Solicitar acesso às versões sanitizadas e vigentes ao responsável. Não usar resumos de chats como substituto de regras que precisam ser verificadas integralmente. Não publicar material privado ou local indiscriminadamente.

### 2.2 Resultado exigido do gate

Registrar em uma seção do relatório existente: fonte, versão/data/hash ou SHA, local resolvido, cobertura integral/parcial/ausente, decisão aplicável, conflito e consequência. A prova de consumo de contexto é a ligação explícita das decisões aos comportamentos, não uma afirmação de que leu os arquivos. Identificar requisitos aplicáveis antes de escrever código; quando uma fonte não for acessível, não bloquear atividades independentes e reversíveis, mas não fechar o critério cuja autoridade ou evidência depende dela. Exceções específicas do PO devem registrar escopo e consequências; não transformar permissão para trabalhar em aceite técnico. Não inventar decisões ou exigir ao PO que escolha funções, SQL ou arquitetura.

## 3. Achados do candidato — obrigações de correção

### RV5-01 | P2 | Pré-condição e configuração efetivamente consumida divergem

Evidência: web/app/painel/equipe/actions.ts L22–38, conferir/conferirConvite; web/lib/email.ts L12–19 e L46–66, emailConfigurado/remetente/enviarEmail. A presença de valores brutos é usada como indicação de configuração, mas o adaptador aplica normalização diferente mais tarde. O primeiro gate não equivale à configuração local utilizável. A condição de configuração faltante foi corrigida, mas a classe de configuração determinadamente inválida não foi fechada.

Contrato: pré-condições locais e envio efetivo devem concordar sobre o mesmo conjunto normalizado de dados; distinguir ausência, inválido e indisponibilidade transitória do provedor. Não fazer uma chamada externa para validar cada cadastro, não registrar valores secretos. Senha provisória continua alternativa legítima. O fluxo de recuperação existente deve manter sua semântica e mensagens públicas uniformes.

Aceite: com configuração local válida, cadastro sem senha progride; com configuração ausente ou determinadamente inválida, não cria registros sem senha; com senha provisória, mantém acesso utilizável conforme o contrato; indisponibilidade externa após persistência conserva a conta e mostra próximo passo viável. Comprove organização, usuário e perfil antes/depois, resultado administrativo e entrada legítima. Cubra classes de configuração, não só a falta da variável original. Use dados fictícios. Verifique todos os consumidores da normalização compartilhada e preserve alertas não relacionados.

### RV5-02 | P2 | Reenvio atribui falha técnica a suspensão

Evidência: web/app/painel/equipe/actions.ts L130–153, alvoPermitido/reenviarConvite. A consulta de organização usa apenas data; um retorno ausente ou erro pode receber a orientação de liberar escritório. Não é a mesma condição de suspensão confirmada. O requisito de comunicação verdadeira exige distinguir causas conhecidas e desconhecidas. Analisar também a leitura do perfil e a distinção apropriada de mensagem pública versus administrativa, preservando a autorização.

Contrato: decisão de operação tem de se apoiar em evidência positiva de estado e permissão. A organização e a pessoa devem estar autorizadas/ativas antes de prosseguir. Uma leitura indisponível não vira informação de suspensão. A interface deve encaminhar ao próximo passo correto sem expor detalhes internos, sem transformar consulta negada em revelação indevida de cadastro. Não tornar permissiva uma condição de erro.

Aceite: status ativo, suspensão confirmada, ausência, indisponibilidade de leitura e inconsistência cadastral recebem tratamento operacional coerente. Nenhuma falha de leitura é reportada como estado confirmado. O gestor autorizado consegue retomar após recuperação do serviço. Ausência de autorização mantém resposta apropriada. Preserve o comportamento dos demais consumidores de alvoPermitido; não modificar o contrato compartilhado sem mapear impactos.

### RV5-03 | P2 | Prova de autorização não isola dimensões

Evidência: web/tests/acesso.browser.cjs L502–532, cenário de outro escritório e papel diferente. A recusa observada não distingue as duas propriedades. A verificação estática do código mostra controles; não se demonstrou uma falha real de autorização. O relatório deve limitar a conclusão à evidência.

Contrato: demonstrar, em ambiente isolado e com pessoas fictícias, autorização e escopo por papel, organização e estado de forma independente, usando a matriz aprovada pelo PO. Confirmar explicitamente o contrato de reenvio administrativo, que não é uma permissão automaticamente dedutível de um rótulo de papel. Preservar o escopo existente de operação e não ampliar privilégios por conveniência. O resultado das jornadas deve mostrar autorização legítima e ausência de efeitos indevidos quando não autorizada. Não testar serviços reais nem contas reais.

Aceite: a matriz comportamental do novo reenvio tem casos independentes para cada condição relevante, e as conclusões correspondem às propriedades efetivamente exercitadas. Testes de navegador podem ser reaproveitados. Não exigir suíte de ataque nem uma nova auditoria transversal; separar eventual achado de regra de negócio, e encaminhar apenas decisões legítimas ao PO.

### RV5-04 | P2 condicional | Dependência do freio na nova retomada

Evidência: actions.ts L150–152, dependência de lib/freio.ts. O novo caminho reutiliza mecanismo existente, com limitações preexistentes. A reutilização não demonstra, por si só, disponibilidade ou qualidade do resultado de consulta. Não se trata de reabrir o hardening geral nem de demonstrar contorno de controles.

Contrato: caracterizar explicitamente o comportamento administrativo quando o componente de controle estiver indisponível ou retornar falha; preservar os limites e controles aprovados. Não reportar resultado bem-sucedido sem prova. A operação legítima precisa de orientação coerente e capacidade de retomada após recuperação. Se a correção depender de alteração transversal não autorizada, propor dependência separada, registrar impacto no novo caminho e não certificar a garantia afetada. Não enfraquecer controles para fazer o teste passar.

Aceite: evidência de integração da dependência no fluxo recém-introduzido, resultado de falha operacional consistente, retomada e preservação das garantias existentes. Diferenciar o que é demonstrado e o que pertence ao escopo de segurança geral.

### RV5-05 | P3 | Reprodutibilidade e encerramento do laboratório

Evidência: ciclo de inicialização/encerramento em web/tests/acesso.browser.cjs, especialmente rotinas de processo nas primeiras seções. O review anterior apontou risco de espera indefinida quando o processo já encerrou ou não responde; verificar no código vigente e no ambiente de teste, não tratar hipótese de travamento como reprodução. O relatório usa Linux/Chromium e artefatos em /tmp; o ambiente do revisor pode ser diferente.

Contrato: o laboratório precisa produzir resultado conclusivo, inclusive em falhas de infraestrutura. Inicialização, prontidão, execução e finalização têm prazos e tratamento de processos previsíveis. Limpeza ocorre em falha e sucesso sem alterar arquivos operacionais. Documentar dependências e ambiente suportado, em vez de prometer Windows sem prova. Se a implementação atual já satisfizer o requisito, demonstrar e refutar a hipótese com evidência. Não transformar esta melhoria P3 em pretexto para reescrever toda a suíte.

Aceite: execução normal e falha de infraestrutura controlada terminam com resultado e diagnóstico verificáveis, sem bloqueio indefinido. Identificar o ambiente reproduzível e artefatos sanitizados. Não avaliar pela quantidade de linhas de laboratório.

## 4. Revisão do desenho — perguntas que o implementador deve responder com evidência

A. Quais são as pré-condições de cadastro sem senha, cadastro com senha, reenvio e recuperação? São iguais por necessidade ou diferentes por contrato? Qual componente é responsável por normalizar e validar cada entrada? As condições usadas pelo consumidor são as mesmas que o produtor verificou?

B. Quais são os estados realmente representados: cadastro persistido, autorização administrativa, pedido de convite, aceitação pelo provedor, ativação realizada e acesso utilizável? Que fatos cada mensagem pode afirmar? Qual estado não é persistido por decisão explícita? Uma falha técnica pode aparecer como estado administrativo confirmado?

C. Onde há efeitos externos e fronteiras de persistência? Que ações são reversíveis, repetíveis ou recuperáveis? Que garantias são preexistentes e quais foram introduzidas? O que ocorre se falhar uma etapa antes, durante ou depois de gravar? Não afirmar atomicidade entre serviços distintos sem prova. A falha da compensação preexistente deve ser registrada separadamente; trate apenas a regressão criada pelo novo fluxo.

D. O reenvio é consistente com contas já ativadas, contas sem convite, senha provisória, conta suspensa, contexto de organização e recuperação normal? Não confundir envio de mensagem com mudança efetiva da senha nem aceitação de API com entrega de e-mail. Qualquer alteração semântica importante deve estar aprovada.

E. A descrição do PR ainda cita o SHA anterior. Atualizar descrição e relatório ao final, com referência ao candidato funcional e evidências reais. Não modificar histórico de revisão, não esconder falhas, não usar sucesso de preview como aceite.

## 5. Causas sistêmicas que devem deixar de se repetir

Estas causas foram identificadas ao cruzar auditorias de 03, 06 e 07/12, F00, Master Spec, reconciliação e a resposta de 09/12. Não se conhece a execução interna do modelo e não há evidência de configuração de esforço ou economia de tokens causadora de defeitos. O processo é o objeto da correção, não uma avaliação pessoal.

| Padrão | Evidência histórica | Regra de engenharia |
|---|---|---|
| Contexto fragmentado | F00/STATE/Master ausentes no relatório do #75; AGENTS remoto diverge de GOV-001 | Uma fonte canônica acessível, referência por versão, reconciliação antes de intervenção |
| Correção localizada | #75 valida presença e não contrato consumido; #77 caminho manual e automático distintos | Mapear o fluxo inteiro e as dependências do recorte; corrigir a classe causal |
| Estados confundidos | #63 parcial/válido; #64 erro/vazio; #72 saldo antigo/saudável; #75 indisponível/suspenso | Invariante G03 aplicado a cada produtor e consumidor modificado |
| Identidade e duplicação | #77 total e representação têm critérios divergentes; #76 janela histórica e pendência operacional misturadas | Fonte de verdade e significado explícitos; não criar caminhos concorrentes por conveniência |
| Validação confirmatória | Testes verdes coexistem com achados comportamentais; cenário #75 combina dimensões | Critérios independentes da implementação, casos capazes de refutar a solução |
| Integração separada | Homologação histórica 85 commits à frente de main; colisão de versão B01/B03 reportada na composição | Integração por contrato, dependências coordenadas, validação do candidato composto antes de release |
| Confusão de autoridade | Aprovação para continuar sem fontes completas não é aceite | Decisões de negócio pelo PO; decisão técnica fundamentada; revisão independente por SHA |

Não resolver #76/#77/B01 neste PR. Os exemplos são explicações do padrão e devem orientar a análise de consumidores no #75, não autorizações para alterar outros blocos.

## 6. Protocolo de engenharia antes, durante e depois

### 6.1 Reconstrução dos contratos

1. Verifique base, HEAD, alterações alheias e estado da branch. Leia o delta real desde 95d2e9b e 93314c3. Não desfazer a intervenção anterior por padrão. Considere que o commit desta spec é apenas documental.
2. Identifique os pontos de entrada, pré-condições, dependências, dados persistidos, efeitos externos, recuperação, consumidores, mensagens e invariantes afetados. Leia as implementações chamadas, não apenas nomes, tipos ou comentários. Rastreie símbolos até o comportamento observável.
3. Registre diagnóstico causal por ID e compare alternativas plausíveis por integridade, simplicidade, recuperação, compatibilidade, manutenção, desempenho e custo de operação. Escolha a melhor, inclusive alternativa não proposta aqui. Não criar abstração genérica antes de demonstrar equivalência semântica.
4. Defina critérios esperados antes de alterar código. Separe invariantes, decisão de negócio, fato implementado e evidência. Não adaptar a expectativa para coincidir com o resultado atual.
5. Examine impactos indiretos: consumidores de emailConfigurado, remetente, enviarEmail, linkCriarSenha, enderecoRecuperacao, alvoPermitido e das ações modificadas; interfaces, mensagens, documentação, testes, configuração por ambiente e dependências. Preserve o comportamento legítimo e regras aprovadas.
6. Faça mudanças coesas, minimizando duplicação e sem sobreengenharia. Não impor uma única arquitetura nem número de commits. Se uma decisão anterior precisar mudar, registre motivo, impacto, alternativa e autorização quando material.

### 6.2 Estratégia de aceitação, não de contagem de testes

O usuário exige demonstração de funcionamento. Priorize **aceitação funcional + integração + E2E** das jornadas relevantes. Regressão é transversal. Smoke, build e typecheck são condições mínimas; unitários só quando úteis para isolar causa. Não criar testes artificiais para inflar números. Não modificar asserts para passar. Não limitar investigação a uma suite porque já existe ou ao cenário original. Escolher a menor combinação que demonstre todos os contratos aplicáveis, sem economizar qualidade.

| Camada | O que comprovar | Limite |
|---|---|---|
| Aceitação | Resultado observável para gestor e usuário, estado e próximo passo | Não inferir efeitos não observados |
| Integração | Normalização, persistência, adaptadores, dependências e recuperação | Simulador não comprova serviço externo real |
| E2E | Cadastro → convite/retomada → entrada e recuperação legítima | Recorte de jornada não equivale ao painel fiscal completo |
| Regressão | Fluxos anteriores, senha provisória, mensagens uniformes, consumidores comuns | Só vale para a versão executada |
| Smoke/build | Prontidão de execução, compilação e tipos | Não é aceite de negócio |

Valide as classes relevantes de entrada, falhas e transições em ambiente descartável com identidades fictícias. Diferencie execução com Next/Chromium reais, SDK, PGlite, PostgreSQL/PostgREST/GoTrue nativos e provedores simulados. Não tratar regras implementadas pelo simulador como evidência de que o fornecedor real possui essas garantias. Não executar testes em produção nem usar credenciais ou documentos reais. Não registrar tokens, links de acesso, valores secretos ou informações sensíveis em logs ou artefatos. Gates operacionais autorizados permanecem separados; não inventar resultado real nem afirmar que uma lacuna foi fechada.

A contraprova anterior da ausência de origem foi um avanço: preservar essa evidência. A próxima rodada precisa demonstrar os comportamentos novos e suas fronteiras, não apenas reexecutar o primeiro cenário de v4. A matriz de autorização deve isolar condições, o tratamento de falhas deve observar estados, e os testes de persistência devem medir o efeito real do recorte. Se um cenário for impossível no ambiente disponível, explique por quê, proponha evidência alternativa proporcional e mantenha seu status correto.

### 6.3 Autorrevisão independente do plano de implementação

Ao terminar a intervenção, faça uma segunda leitura do diff e dos contratos sob a perspectiva de quem não escreveu o plano. Questionar pressupostos: qual garantia foi assumida? qual consumidor usa semântica diferente? qual cenário refuta a solução? o teste distingue causas? a mensagem afirma mais do que sabemos? algum caminho preexistente mudou? alguma fonte faltou?

Essa etapa não equivale a aprovação independente externa. O implementador não deve aprovar o próprio PR nem mudar estado de achado para ACCEPTED. Não apresentar a mesma conclusão em vários documentos como evidências independentes.

## 7. Governança e contexto permanentes — encaminhamento obrigatório, separado do código #75

A situação não se resolve com mais um AGENTS concorrente. O AGENTS remoto em 93314c3 contém fluxo de trabalho centrado em main, embora GOV-001 e instruções desta rodada definam homologacao. O pacote de reconciliação proposto já exigia diagnóstico, invariantes, testes orientados por contrato e revisão independente. O relatório #75 declara que não recuperou a íntegra das fontes. Isso é falha de distribuição e aplicação de contexto comprovada, não prova de incapacidade do modelo.

O PO e João devem reconciliar a versão efetiva do AGENTS, disponibilizar o material canônico sanitizado aos dois agentes, indicar caminhos e vigência, preservar o único escritor do STATE, e definir gate de revisão. Documentação compartilhada aprovada pode ser versionada em mudança própria; não incluir dados privados, caminhos sensíveis ou relatórios com segredos. Não alterar governança global, rulesets, AGENTS de outros projetos ou branches de terceiros neste PR. Não duplicar Master/STATE em documentos concorrentes. Registrar o encaminhamento com dono e fonte necessária. Não consumir a rodada criando um novo pacote de documentação sem aplicar o que foi aprovado.

Ajuste o modo de trabalho: remover economia de tokens como objetivo. Ler integralmente fontes relevantes quando necessário, explorar dependências até compreender o contrato, não truncar investigação por conveniência. Não exigir que todos os relatórios inteiros sejam recarregados mecanicamente em toda pequena mudança, mas jamais permitir que a estratégia por delta substitua a fonte necessária. A revisão por delta é válida quando a base e o contexto foram reconciliados e permanecem vigentes. Em caso de conflito ou compactação de contexto, recuperar as decisões e revalidar o entendimento.

## 8. Entrega obrigatória e critérios de encerramento

Atualize o relatório existente docs/reviews/b04-pr75-recuperacao-convite.md ou adicione uma seção de follow-up claramente versionada; mantenha o registro anterior e não altere este parecer. Atualize a descrição do PR. Entregue na própria branch, sem merge, sem ativar produção, sem interferir em B01/STATE e sem reabrir outros blocos. Nenhum dado real ou segredo em documentação.

| ID | Classe | Evidência requerida | Estado ao enviar |
|---|---|---|---|
| RV5-01 | correção incompleta | contrato compartilhado, configuração e resultados observáveis | corrigido/parcial/bloqueado |
| RV5-02 | regressão do reenvio | estados administrativos e falhas diferenciados | corrigido/parcial/bloqueado |
| RV5-03 | insuficiência de evidência | propriedades independentes na matriz funcional | demonstrado/parcial/bloqueado |
| RV5-04 | dependência | comportamento da nova jornada diante da falha, sem enfraquecer controles | demonstrado/parcial/dependência separada |
| RV5-05 | confiabilidade | execução conclusiva ou refutação fundamentada, ambiente suportado | corrigido/refutado/pendente justificada |
| CTX | contexto | fontes reconciliadas e lacunas com consequências | completo/parcial/bloqueado |
| REG | regressão | consumidores afetados, evidência por versão | demonstrado/parcial |
| EXT | operação | configuração real e serviços nativos/externos, somente se autorizados | gate separado |
| SEC | recorte | SEC-FIND-006 candidato, SEC-FIND-014 parcial; Q01 no recorte | sem fechamento transversal |

Para cada linha: contrato, fonte/ID, causa, implementação (arquivos/símbolos), alternativas consideradas, antes/depois, observação verificável, ambiente, comando ou procedimento, resultado esperado/observado, PASS/FAIL/SKIP/NOT RUN, limitação, risco residual e decisão de escopo. Apresente SHA final e base efetiva, diff --stat e identificação dos artefatos sanitizados. Se houver alteração exclusivamente documental depois de validar, demonstrar equivalência funcional por diff. Não afirmar que check da Vercel, número de testes, log local ou mergeability equivale a aceite.

**Definição de pronto para nova revisão:** RV5-01 e RV5-02 resolvidos ou refutados por evidência verificável; RV5-03 demonstrado; RV5-04 caracterizado com decisão proporcional e sem garantia indevida; RV5-05 resolvido ou justificado de modo reproduzível; fontes indispensáveis do recorte disponíveis ou bloqueio explícito; nenhuma regressão demonstrada no recorte; relatório atualizado e SHA fixo. Riscos preexistentes e gates externos não devem desaparecer do registro, mas não devem ser convertidos arbitrariamente em obrigação de reescrever o sistema neste PR.

**Não declarar aprovação.** A próxima entrega será examinada por revisão independente. A decisão não é uma rejeição da arquitetura inteira, nem uma ordem de recomeçar. É uma exigência de engenharia de comportamento, evidência e continuidade.