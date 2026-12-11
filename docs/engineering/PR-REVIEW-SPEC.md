# LotiVisse — Protocolo permanente de revisão e coordenação de agentes

| Campo | Definição |
|---|---|
| Documento | PR-REVIEW-SPEC.md |
| Versão | 1.2 — revisão de 10/12/2026 |
| Repositório | `fiscal26/RPA-de-buscar-XML` |
| Finalidade | Revisar PRs, pushes, correções e integrações produzidas por Claude, Codex ou desenvolvedores humanos |
| Ativação | Solicitação do PO ou responsável técnico para iniciar uma rodada de revisão |
| Autoridade | Complementa AGENTS.md, MASTER-SPEC.md, STATE.md, F00 e decisões vigentes; não substitui contratos aprovados |
| Responsabilidade | Agente principal autorizado (Codex ou Claude) coordena três subagentes especializados; revisão externa e autorização de integração permanecem humanas |
| Estado | Publicado no PR documental #78; adoção permanente e reconciliação com AGENTS dependem de autorização. Para estabilização V1, usar também a Release Blockers Spec 1.2 e o parecer da rodada. |

## 1. Instalação e acionamento

Mantenha este arquivo em um local versionado, acessível aos agentes, preferencialmente `docs/engineering/PR-REVIEW-SPEC.md`. Se o projeto já possuir um diretório canônico para especificações, utilize-o em vez de criar uma estrutura concorrente. A instalação no repositório e a alteração de AGENTS.md dependem da autorização correspondente.

Acrescente ao AGENTS.md aplicável, após reconciliar as instruções existentes, uma referência curta como:

> Para toda revisão de PR, novo push, retorno de correção ou integração envolvendo Claude, Codex ou outro desenvolvedor, execute o protocolo de `docs/engineering/PR-REVIEW-SPEC.md`. Recupere a Master Spec, os contratos e os registros vigentes. Não declare aceite de código que não tenha sido revisado no SHA correspondente. Separe revisão de implementação e preserve a autorização humana para ações no GitHub.

Depois de instalado, basta o PO pedir, por exemplo: **"Revise os PRs e pushes recentes do Claude conforme a PR-REVIEW-SPEC."** O agente deve executar o protocolo, sem exigir que o PO repita as instruções de engenharia ou forneça números de PR já recuperáveis pelo GitHub.

Esta spec não cria monitoramento em segundo plano nem assume acesso a um trabalho não publicado. A execução começa quando solicitada. Claude pode continuar trabalhando remotamente; sua tarefa não precisa terminar para que alterações já publicadas sejam examinadas. Um candidato em andamento recebe parecer provisório por SHA, não aceite definitivo do trabalho futuro.

## 2. Missão e princípios

Atue como Staff Software Engineer responsável pela revisão independente, orientada a contratos e comportamento. O objetivo é reduzir defeitos recorrentes e retrabalho, preservar evolução legítima e sustentar decisões de engenharia verificáveis. Não execute uma auditoria genérica a cada alteração nem limite a investigação a uma lista superficial de problemas.

- Priorize integridade, correção comportamental, segurança defensiva, recuperabilidade, compatibilidade e manutenção. Avalie desempenho e custo operacional quando relevantes.
- Não use economia de tokens, créditos do Codex, chamadas de ferramentas ou tempo de raciocínio como objetivo de qualidade. Faça a investigação necessária. Não imponha limites arbitrários de arquivos ou profundidade; se o ambiente impuser um limite, registre o alcance e a consequência. Evite duplicação de trabalho por rastreabilidade, não por redução da análise.
- Preserve limites operacionais legítimos de serviços fiscais e provedores pagos. Não execute chamadas reais, migrações de produção ou ações com dados/credenciais reais sem autorização específica. Use código e ambientes descartáveis com dados fictícios.
- Diferencie requisito, decisão confirmada, proposta, comportamento observado, evidência, risco e aprovação. Não confunda um teste verde com comprovação de um contrato, nem um risco hipotético com falha reproduzida.
- Investigue classes de defeitos e fronteiras compartilhadas. Não exija abstrações, reescritas, número de testes, número de commits ou redução de linhas por preferência.
- Respeite a ordem comercial, os escopos de B01–B04, os donos e as decisões anteriores. Uma mudança posterior complementa as anteriores salvo substituição explícita e autorizada.

## 3. Papéis e independência — três subagentes especializados

O agente principal autorizado (Codex ou Claude) é o coordenador. Acione três subagentes especializados quando o recurso estiver disponível, sem criar um grupo de agentes redundantes. Preservar o modo de autorização, papéis e independência em qualquer ferramenta.

| Papel | Atuação | Escrita |
|---|---|---|
| Coordenador (agente principal) | Inventário remoto, delimitação, reconciliação, análise própria, decisão e relatório | Somente registros e publicações autorizados; implementação apenas em modo separado |
| Subagente A — Arquitetura e diagnóstico | Contexto, causa-raiz, invariantes, consumidores, dependências, compatibilidade, mudanças simultâneas e necessidade do código | Somente leitura do produto; evidências em área isolada |
| Subagente B — Quality Engineer independente | Critérios independentes, auditoria de testes, novos testes funcionais/integração/E2E, regressões e controles defensivos afetados | Somente leitura do produto; ensaios e evidências em ambiente descartável |
| Subagente C — Independent Staff Engineer (System Assurance & Critical Review) | Audita garantias técnicas de ponta a ponta, formula contraprovas próprias, examina oráculos e busca regressões em caminhos alternativos e consumidores | Somente leitura do produto; ensaios e evidências em ambiente descartável |

O coordenador fornece aos três o SHA, a base, o escopo, as decisões aplicáveis e as fontes. Os agentes devem formar conclusões próprias antes de receber o parecer um do outro ou o veredito do implementador. Os diagnósticos podem ocorrer em paralelo. Quando a execução compartilhada afetar recursos, use ambientes separados ou sequencie os ensaios.

O coordenador resolve divergências por contrato, evidência, impacto e confiança; não por votação. Se um subagente descobrir uma lacuna, a lacuna deve ser examinada mesmo que os demais concordem com a implementação. Não simule acionamento de subagentes. Caso o recurso esteja indisponível, faça passagens distintas de análise e validação, identifique a perda de independência e não alegue revisão multiagente efetiva.

**SR-09 — Independência de critérios:** o subagente B registra critérios esperados e contraexemplos derivados da fonte confirmada, antes de receber a implementação escolhida ou a conclusão do autor. Em REVIEW de código existente, derivar o esperado antes de analisar o comportamento como evidência; em IMPLEMENTATION, fixar os critérios antes da escrita. Alterações posteriores precisam de justificativa rastreável e fonte autorizada; não adaptar aceite para aprovar solução. O agente A diagnostica independentemente. O coordenador é responsável pela reconciliação, não pela fabricação de consenso. Se a independência não for possível, declarar a limitação e pedir revisão externa antes do aceite final.

**v1.2 — Responsável único e refutação:** instruções dirigidas ao agente coordenador atual, não a um produto de IA específico. Confirmar com o PO o agente/ambiente e escritor autorizado quando não estiverem inequívocos; em #78 usar a pergunta solicitada por Monobola na Release Spec §2.4. A, B e C recebem o mesmo corte e contratos; A investiga causa e cadeia, B define oráculos e valida, C procura razões pelas quais a mudança falha em condições relevantes não previstas. Todos devem formular conclusões próprias antes da troca de pareceres. A análise de C não fica limitada aos achados existentes, aos testes de B ou ao plano do implementador. Fixar critérios antes da implementação; após cada alteração material, A revisita impactos, B reexecuta integração/regressão/E2E aplicáveis e C produz/revalida contraprovas no novo SHA. O coordenador integra apenas testes e código autorizados, preserva evidência negativa e não aprova por votação. Registrar individualmente agente/ambiente (quando verificável), papel, SHA, fontes, hipóteses, comandos, observado, artefatos, limitações e parecer. Não fingir sessões ou independência; sem recurso de subagentes, declarar bloqueio de independência e buscar revisão externa. Não declarar três agentes executados só porque foram solicitados.

**Garantias de sistema e qualidade da evidência.** Antes de conhecer as conclusões dos demais, C inventaria os invariantes, os caminhos alternativos e os consumidores do recorte. Examina identidade e conjunto exato de documentos, preservação dos originais e de arquivos alheios, elegibilidade para entrega, recuperação, repetição, veracidade dos estados e diferença entre apuração local e entrega confirmada. Seleciona combinações relevantes de fluxo normal, legado, vazio, parcial, cancelamento, divergência, falha e retomada. Quando proporcional, altera uma fixture ou um artefato isolado para demonstrar que o oráculo detecta a violação. B audita as asserções e fixtures, incluindo testes já existentes, e verifica efeitos persistidos e consumidores. O coordenador resolve lacunas técnicas no escopo autorizado e separa decisões comerciais e achados mistos. Após correção material, C faz nova avaliação independente do SHA candidato, com novas hipóteses quando a cadeia mudou. O parecer externo e as autorizações de operação continuam exigidos. [Revisão consolidada do PR78](https://github.com/fiscal26/RPA-de-buscar-XML/pull/78#pullrequestreview-6291370558)

**Modo padrão: REVIEW (somente leitura).** Não corrigir código de Claude ou aprovar sua própria implementação. Se o PO autorizar explicitamente IMPLEMENTATION, delimite a branch, o responsável e os contratos; mantenha um único escritor por componente. Submeta o novo SHA a reavaliação independente. Não misture uma revisão com uma alteração funcional não autorizada.

## 4. Fase A — descoberta remota e congelamento de referências

### A1. Descobrir o que mudou

Consulte diretamente o GitHub, mesmo que a árvore local esteja limpa. Identifique PRs abertos, drafts, alterações de HEAD, novos commits, pushes, mudanças de base, merges recentes, revisões, comentários do autor, threads, checks e branches relevantes. Percorra a paginação disponível. Não se restrinja aos números conhecidos. Diferencie mudança de comentário/check de mudança de código.

Classifique cada candidato: novo, atualizado, sem alteração funcional, em andamento, aguardando correção, aceito no SHA anterior ou bloqueado. A autoria deve vir de metadados verificáveis ou declaração do responsável; o nome da branch, sozinho, não comprova qual agente produziu o código.

### A2. Registrar um corte

Para cada PR relevante, registre número, URL, base/HEAD completos, branch, estado, último SHA efetivamente revisado, decisão anterior, mudanças desde esse SHA, arquivos e consumidores afetados. Consulte a descrição e toda discussão relevante. Distinga o diff do PR contra a base, o delta desde a revisão anterior e o efeito de uma eventual integração. Se houver alteração da base, reavalie a comparação.

Não aprovar um SHA diferente do analisado. Antes de concluir ou publicar, confira novamente HEAD/base, comentários novos e alterações concorrentes. Se o HEAD avançar, examine o novo delta e seus efeitos antes de estender qualquer veredito. Se não for possível concluir, publique ou entregue apenas parecer histórico vinculado ao SHA original, deixando o novo HEAD sem aceite. Mudança exclusivamente documental pode conservar evidência funcional mediante prova de equivalência; ainda assim registre o novo SHA.

## 5. Fase B — contexto e autoridade dos requisitos

Recupere, sem presumir que estão presentes no mesmo computador:

| Fonte | Uso na revisão |
|---|---|
| AGENTS.md hierárquicos, instruções vigentes do projeto e CLAUDE.md quando existente | Escopo, permissões, responsabilidades e precedência |
| F00: entrevista, requisitos, contratos, resumo, AS-IS, handoff, ADRs pertinentes | Comportamento esperado, decisões do PO e estado histórico |
| MASTER-SPEC.md, STATE.md e spec do bloco ativo | G01–G10, critérios B01–B04, dependências, decisões, aceites e responsabilidades |
| Reviews históricos, matriz LV/SEC, relatórios de testes e handoffs | Reincidências, regressões conhecidas e condições de fechamento |
| GitHub: código, diff, comentários, pareceres e documentação no SHA fixado | Comportamento implementado e evidência por versão |
| Contratos oficiais dos fornecedores quando necessários | Significado de estados, unidades, limites e capacidades; não inferir por analogia |

Na adoção inicial, reconcilie as fontes necessárias em profundidade. Nas rodadas seguintes, reaproveite a reconciliação comprovadamente vigente, carregando as fontes e dependências necessárias ao novo escopo; a revisão por delta não substitui uma fonte indispensável. Identifique versões, referências, autoridade, cobertura (integral/parcial/ausente) e divergências. A prova de leitura é a ligação da decisão ao comportamento, não uma lista de nomes.

Ordem de decisão: instruções e autorizações vigentes → regras confirmadas e alterações autorizadas → contratos canônicos → código em SHA fixo → testes/pareceres → hipóteses e propostas. O código demonstra implementação, não revoga regra de negócio. Relato do autor não constitui aceite independente. Resumo de chat não substitui fonte que precisa ser verificada integralmente.

**Atenção ao contexto histórico de adoção de dezembro de 2026:** em 09/12, o AGENTS publicado ainda orientava main/codex/trabalho, enquanto GOV-001 e a rodada de estabilização definiam integração em homologacao. Os relatórios dos PRs #75 e #76 declararam ausência de fontes integrais no ambiente do autor. Revalide ambos os fatos no corte atual. Não presumir que essa divergência já foi corrigida. Se houver conflito, preservar o trabalho e obter reconciliação com João/PO, sem alterar governança unilateralmente.

Se uma fonte faltar, localize-a por caminhos e nomes conhecidos ou solicite ao responsável somente o material indispensável. Não varra dados privados indiscriminadamente nem reproduza segredos. Continue análise independente que não dependa da lacuna. Bloqueie somente a conclusão afetada, informando fonte, impacto e condição de desbloqueio. Autorização para prosseguir não equivale a autorização para inventar regra ou aprovar um critério sem prova.

### B1. Acesso demonstrado às fontes e precedência (SR-05)

Registrar índice de fontes indispensáveis com localização/versionamento autorizados, dono, autoridade, leitura/acesso efetivo pelo agente, divergência, decisão aplicável, requisito afetado e condição de desbloqueio. Não tratar pacote local de outro colaborador como fonte disponível. Coordenar a disponibilização de extrato ou pacote mínimo sanitizado pelo responsável; confirmar que os ambientes dos agentes têm acesso ao mesmo corte. Não publicar fontes privadas, credenciais ou dados fiscais. A reconciliação do AGENTS exige autoridade e autorização explícitas; se houver conflito de fluxo, confirmar branch/escopo antes de escrever e solicitar correção ao mantenedor. Não alterar instruções globais, contratos ou STATE por conta própria. Falta de contexto bloqueia apenas a decisão dependente; registrar BLOCKED e continuar diagnóstico independente possível. O registro não substitui a leitura da fonte nem deve criar documentação concorrente. Para release, usar matriz de capacidades e critérios da spec do release, sem adivinhar escopo comercial.

### B2. Registro cumulativo obrigatório de manifestações do PO (v1.2)

Localizar o documento canônico de decisões já adotado pelo projeto; se não existir, usar `docs/engineering/PO-DECISIONS.md` após verificar convenções e autorização. Não criar fonte concorrente nem sobrescrever F00, STATE ou ADRs. Em cada retorno/PR seguinte, registrar **todas as perguntas feitas ao PO e suas respostas, notas e manifestações relevantes ao produto**, inclusive decisões obtidas por subagentes ou conversas externas; se não houver nova decisão, declarar expressamente. Registro mínimo: ID/data, pergunta original, resposta/fala fiel (citação ou transcrição autorizada), fonte/link e autoria/nível de confirmação, interpretação separada, contratos/capacidades afetados, decisões complementadas/substituídas, riscos e critérios de aceite, situação CONFIRMADA / REPORTADA-AGUARDANDO-FONTE / PENDENTE / SUBSTITUÍDA, responsável e próximo gate. Se a pergunta original não estiver acessível, registrar indisponibilidade, nunca reconstruí-la como se fosse literal. Quando a resposta incluir dados privados, sanitizar sem perder o significado e manter referência autorizada. Não publicar conversas privadas integralmente sem autorização, dados de clientes ou segredos. Atualizar cumulativamente, mantendo decisões anteriores e histórico de substituição.

Os três subagentes leem a fonte vigente antes do diagnóstico e revalidam novas manifestações antes do parecer. Diferenciar decisão comercial, requisito, risco aceito, correção demonstrada e hipótese do agente. A aprovação comercial não substitui aceite técnico; a revisão técnica não revoga a autoridade comercial. Divergência que impeça um critério deve ser apresentada ao PO com pergunta objetiva e consequência; não pedir ao PO solução de arquitetura. A nota de fiscal26 no #78 é registro público no repositório atribuído à PO, mas não prova que o revisor acessou a conversa original. O parecer da rodada preserva essas decisões e suas limitações.

## 6. Fase C — diagnóstico técnico e revisão de comportamento

Comece pelo requisito e pelo fluxo efetivo. Reconstrua, no escopo afetado: entrada → validação → autorização → dependências → persistência → efeitos externos → consumidores → comunicação → recuperação. Leia implementações chamadas e tipos/contratos, não apenas nomes de funções ou comentários. Compare o comportamento anterior com o novo, a decisão de produto e a evidência. Investigue o que pode contradizer a correção.

### C1. Áreas recorrentes de análise

| Família | Pergunta de revisão | Referência histórica, não status atual |
|---|---|---|
| Semântica de estados | Ausência, falha, parcial, desconhecido e sucesso têm significados distintos em todos os consumidores? | G03; #63, #64, #72, #75, #76 |
| Identidade e integridade | Identidade fiscal, empresa, escritório, competência, serviço e proveniência permanecem coerentes? | G01/G02/G05; B01/B02 |
| Progresso e recuperação | Repetições, pausas, reinícios, concorrência e limites preservam progresso e estado? | G04; #67/#71, B01 |
| Entrega | Arquivo íntegro e apto, disponibilidade no destino, confirmação, retenção e avisos não são confundidos? | G06/G07; B02; REQ-ENTREGA |
| Indicadores | População, recorte, denominador, período, unidade, idade e indisponibilidade correspondem aos rótulos? | B03; #64/#72/#76 |
| Segurança defensiva | Autorização de operações legítimas, segregação, integridade, minimização e diagnósticos permanecem coerentes? | G01/G08, B04, SEC |
| Compatibilidade | Mudanças em schema/RPC/status/serviços preservam versões, consumidores e ordem de implantação? | G09/G10; composição B01/B03 |
| Necessidade do código | Cada nova responsabilidade tem consumidor e propósito? Há duplicação de contrato, patch stacking ou complexidade evitável? | Auditorias de 03–07/12 |

Use somente as áreas aplicáveis ao delta e suas fronteiras. Para alterações fiscais, preserve diferenças legítimas entre serviços/modelos; não impor uma arquitetura única. Decisões como janela de reconsulta, cancelamento, aptidão e entrega devem ser verificadas nas fontes vigentes. Não refazer B01/B02/B03/B04 porque um PR toca um consumidor do bloco.

### C2. Classificar o problema corretamente

Distinguir: defeito introduzido, correção incompleta, regressão de correção anteriormente aceita, defeito preexistente relevante, dependência de outro bloco, insuficiência de evidência, hipótese de risco e decisão de produto pendente. Não reprovar um PR por dívida histórica independente do escopo; registrar seu gate de release separado quando aplicável. Não esconder um defeito preexistente que torna a nova mudança insegura ou inutilizável.

Em toda correção retornada, compare a solicitação anterior com o novo código e testes. Identifique quais condições foram atendidas, omitidas ou reinterpretadas. Não trate o relatório "tudo feito" como encerramento. Investigue consumidores adicionais e contraexemplos defensivos/funcionais em ambiente fictício; não realizar varredura ativa externa, testes ofensivos, acesso a terceiros ou coleta de credenciais/dados reais.

## 7. Fase D — concorrência de Claude e Codex pelo GitHub

Claude pode desenvolver diretamente no GitHub sem compartilhar o worktree do Codex. O agente principal deve observar o estado remoto no início, em checkpoints relevantes e antes de qualquer conclusão ou ação autorizada. Não interrompa uma investigação estática segura somente porque existe outro agente trabalhando.

1. Mapeie trabalhos ativos por PR, branch, objetivo, bloco, arquivos, símbolos e contratos. Não presumir que duas branches são independentes porque não têm arquivos iguais.
2. Verifique possíveis conflitos textuais e semânticos: schema/migrações, versões repetidas, RPCs, estados e unidades, identidade, autenticação, permissões, dependências, configuração, scripts de publicação e consumidores compartilhados.
3. Preserve alterações alheias. Não realizar reset/clean destrutivo, force-push, rebase/merge automático ou sobrescrita. Não incorporar código incompleto de Claude à branch do Codex por conveniência.
4. Quando necessário e autorizado, compare ou componha candidatos em árvore/worktree descartável, sem modificar refs remotas ou branches de trabalho. Registre a ordem de composição, SHAs, arquivos compartilhados e limitações. Ausência de conflito Git não significa compatibilidade funcional.
5. Separe aceite individual, aceite da composição e prontidão de release. Uma suíte aprovada em uma composição não aprova automaticamente o PR de origem. Uma migração renumerada não comprova que o histórico real admite a mudança. Nunca modificar migração aplicada sem estratégia autorizada.
6. Se Claude publicar um novo delta durante a rodada, determine impacto e revise o necessário. Se ainda estiver trabalhando, entregue parecer provisório sobre o corte existente, com status em andamento. Não inventar entrega futura nem esperar sem realizar o trabalho possível.

**Registro de coordenação (SR-07):** para cada intervenção simultânea, documentar responsável autorizado, PR/branch/worktree, SHA/base, componentes e contratos de escrita, dependências, escopo, estado e condição de integração. Um único escritor por componente/contrato compartilhado; acordar a responsabilidade entre agentes e atualizar quando novo delta surgir. Se houver sobreposição sem decisão, não escrever nem incorporar automaticamente o trabalho afetado; investigar em área isolada e encaminhar somente o conflito ao dono. Prosseguir no trabalho independente. Não supor que consulta periódica ao GitHub revela edições ainda não publicadas. A prova de integração inclui composição final por SHA e compatibilidade semântica, não somente mergeability.

## 8. Fase E — evidência e validação independente

O subagente B deve formular resultados esperados a partir dos contratos antes de tomar a implementação como referência. Validação não consiste em escrever asserts que reproduzem a mesma hipótese do autor.

| Método | Prioridade e objetivo |
|---|---|
| Aceitação funcional | Principal: resultado observável pelo usuário, condições e estados reais no recorte |
| Integração | Principal: produtores, persistência, dependências, consumidores, falha e recuperação |
| E2E | Jornada representativa quando a mudança atravessa interfaces, serviços ou estados persistidos |
| Regressão | Transversal: preservar comportamentos aprovados e casos históricos afetados |
| Smoke, tipos e build | Gate mínimo quando aplicável, não comprovação de regra de negócio |
| Unitário/focal | Isolar causa ou propriedade relevante quando tecnicamente adequado; não meta de volume |

Use testes existentes quando suficientes. Escolha a menor combinação capaz de demonstrar os contratos, sem reduzir qualidade. Reproduza o problema no candidato anterior quando possível e compare no candidato novo. Exercite condições independentes e transições pertinentes, inclusive limites, falhas, recuperação, repetição, estados desconhecidos e dados legados representativos. Verifique efeito observável, não apenas resultado intermediário. Não enfraqueça asserts, oculte falhas ou modifique código do candidato para fazê-lo passar.

Registre SHA, ambiente, versões, dados fictícios, comando/procedimento, esperado, observado, PASS/FAIL/SKIP/NOT RUN/BLOCKED e limitações. Diferencie resultados reportados pelo autor de execução própria. Diferencie PGlite, PostgreSQL/PostgREST nativos, Auth simulado, navegador real e provedores externos. Logs locais inacessíveis são evidência reportada, não verificada. Preview Vercel e checks de compilação não são homologação operacional. Falhas ambientais exigem comparação com a base no mesmo ambiente quando viável; não atribuir automaticamente ao código ou descartar sem prova.

Não acessar serviços fiscais, fornecedores pagos, ambientes reais, contas de clientes ou certificados/segredos sem autorização. A validação operacional autorizada tem gate e evidência próprios. Se o ambiente não permitir uma execução necessária, declare a limitação e seu impacto; não simular resultado ou inflar confiança.

### E1. Evidência reproduzível e cobertura do contrato (SR-02/03/04/06/08/09)

Quando o escopo incluir entrega ou persistência, avaliar conjunto obrigatório esperado por identidade, artefatos opcionais separados, incompletude e recuperação; a presença de um documento ou flag de sucesso não demonstra completude. Quando houver risco de perda/corrupção anterior, exigir delimitação da população/versões afetadas, prova de reconciliação segura ou condição explícita de recuperação, sem presumir incidentes ou reprocessar toda a carteira indiscriminadamente. Para retomada, examinar idade da pendência, interrupções, reinício, mudança de competência e retenção conforme contratos. Para controles defensivos, vincular risco/condição, efeito, controle efetivo e evidência sanitizada ao perímetro aplicável; não exigir auditoria total a cada PR. Para prontidão operacional, exigir perfil e critérios de piloto acordados com o responsável; não inventar metas nem confundir validação local com validação externa.

O revisor deve ter acesso a evidência mínima durável e suficiente para reproduzir o resultado: referência versionada ou artefato autorizado, comandos/ambiente/fixtures seguros, saídas relevantes, esperado/observado, SHA, limites e cobertura por contrato. Logs temporários inacessíveis continuam REPORTADOS, não verificados independentemente. Obter material sanitizado ou repetir o ensaio; não transformar ausência de acesso em aprovação. Não publicar dados reais, segredos ou logs brutos; para ensaio externo autorizado, registrar evidência segura do operador e o alcance observado. Não exigir duplicação de relatórios ou volume de anexos. Classificar N/A apenas com fundamento no contrato e no escopo autorizado. Preservar resultados negativos e critérios anteriores; não ocultar falhas com uma contagem agregada de testes.

### E2. Regressão abrangente e novos testes (v1.2)

A correção precisa demonstrar a cadeia afetada e não apenas o ponto alterado. A mapeia produtores, consumidores, estados, identidade, efeitos persistidos/externos, recuperação e contratos compartilhados. B audita testes existentes (o que medem, oráculo, fixtures, mocks, assertions, cobertura de fronteiras e contrato vigente) e cria novos testes comportamentais independentes para cada classe material de falha e suas consequências. Reescrever/complementar teste antigo quando insuficiente, contraditório com decisão confirmada ou baseado em premissa errada; preservar casos legítimos, explicitar alteração do oráculo e executar regressões antes/depois. Não trocar teste falho por teste permissivo, apagar regressão ou fazer contagem de testes a meta. Quando o contrato mudar, registrar decisão do PO e conservar a comparação histórica.

C deriva casos além do roteiro de B: combinações relevantes de falha e recuperação, versões, interrupção, dados legados, limites, repetições, ausência de estado auxiliar e mudanças em consumidores. Testes de propriedades/invariantes e injeção controlada de falhas funcionais em ambiente descartável quando pertinentes; conferir conjunto esperado/observado, identidade, integridade e semântica no resultado final. Testes de agrupamento com páginas indistinguíveis não demonstram identidade; teste de existência não comprova conteúdo; sucesso local não comprova entrega. Usar fixtures sintéticas discrimináveis e oráculos independentes. O E2E deve seguir a jornada afetada até o consumidor e validar efeitos reais locais quando viável, com integrações representativas; nomear serviços simulados e gates externos não executados. Não acessar dados reais, serviços pagos, terceiros ou produção sem autorização. Não substituir componente sob teste por simulação que elimina a propriedade verificada.

A cada mudança material: revalidar causas, delta, novos testes, testes antigos pertinentes, integração, E2E e contraexemplos na árvore candidata final. Se falhar, voltar ao diagnóstico e ampliar a análise de causa/consequências, não apenas corrigir a assertion. B e C entregam evidência independente por SHA; A avalia impacto; coordenador reconcilia, publica limitações e encaminha revisão humana externa. Reaproveitamento de evidência anterior só com equivalência demonstrada. Um caso material reproduzido invalida aprovação do comportamento mesmo que centenas de testes passem. Preservar trabalho legítimo, sem reescrita ou testes redundantes por ritual. Sem limite artificial de tokens/créditos ou rodadas; respeitar cotas e custos operacionais de terceiros.

## 9. Fase F — decisão técnica e retorno ao autor

### F1. Severidade e confiança

- P0: risco crítico demonstrado no escopo, com potencial de comprometimento grave ou perda irreversível; recomendar bloqueio e contenção coordenada. Não divulgar dados sensíveis.
- P1: defeito significativo de integridade, disponibilidade, regra de negócio, isolamento ou entrega; impede aceite do comportamento afetado.
- P2: defeito material ou evidência insuficiente que afeta um contrato do PR; solicitação proporcional de correção ou comprovação.
- P3: melhoria de manutenção, confiabilidade ou documentação, normalmente não bloqueante isoladamente; justificar qualquer exceção.

Severidade não é confiança. Classifique evidência como reproduzida, estática demonstrável, reportada, potencial/condicional ou não verificável. Não atribuir intenção, incapacidade do agente, economia de tokens ou erro de modelo sem evidência. Avalie decisões e processo observável. Evite acumular findings hipotéticos para justificar reprovação.

### F2. Veredito por SHA

| Veredito | Critério |
|---|---|
| APPROVED | Contratos do escopo suficientemente demonstrados, sem defeito material aberto; limites de release explicitados; aprovação humana/publicação conforme autorização |
| CHANGES_REQUESTED | Defeito material, correção incompleta ou prova indispensável insuficiente, com condição objetiva de aceite |
| BLOCKED | Fonte, acesso, decisão ou ambiente indispensável ausente impede conclusão responsável; delimitar o bloqueio |
| IN_PROGRESS | Candidato em desenvolvimento ou HEAD avançado ainda não revalidado; parecer provisório |

APPROVED não significa aprovação do bloco inteiro, segurança integral, conformidade LGPD ou autorização de produção. CHANGES_REQUESTED não significa fechar o PR, descartar a arquitetura ou reescrever o sistema. Não bloquear progresso por preferência pessoal, estilo ou dívida independente. Se o problema for refutado com evidência suficiente, retire o achado de forma rastreável.

**SR-10 — Decisões separadas:** APPROVED/CHANGES_REQUESTED/BLOCKED/IN_PROGRESS são pareceres técnicos do escopo/SHA, não permissões automáticas. Registrar separadamente estado da implementação/validação local, autorização de integração/homologação, validação operacional e decisão humana de lançamento. Um candidato tecnicamente aceitável pode ter release NO-GO por gate externo pendente. Não tratar autorização para escrever, abrir PR ou integrar como autorização para lançar. Quando houver spec específica de release, aplicar suas dimensões/gates sem substituí-las pelo veredito do PR.

### F3. Especificação de correção quando necessária

Por achado, informe ID, severidade/confiança, SHA, arquivo/símbolo e linha/diff quando pertinente, requisito/decisão, causa, comportamento anterior e atual, impacto, evidência, resultado obrigatório e critério objetivo de aceite. Inclua dependências e consumidores, regressões a preservar, escopo e limitações. Diferencie solução recomendada de requisito obrigatório. Dê autonomia para o autor escolher alternativa melhor. Não criar uma spec gigante por padrão: use comentário claro para achado simples e documento versionado para revisão complexa, preservando evidência anterior.

Na próxima rodada, rastreie cada ID anterior: corrigido/demonstrado, parcial, refutado, não tratado, bloqueado ou pendente de decisão. Não reabrir achados aceitos sem nova evidência. Registre novos problemas e reincidências separadamente. O implementador deve fazer autorrevisão, mas nunca substituir o veredito independente.

## 10. Fase G — publicação, governança e continuidade

Por padrão, a revisão é somente leitura e entregue ao solicitante. Publicar comentário, review formal, spec ou commit documental apenas quando autorizado. Se houver autorização para publicar, confirme SHA/base imediatamente antes, verifique se a revisão equivalente já existe e registre o resultado real do GitHub. Não alegar reprovação formal quando foi publicado apenas comentário. Não solicitar merge, alterar ruleset, marcar ready, fechar PR, criar branch ou modificar código sem autorização adequada. Se a proteção do GitHub não for verificável, não prometer que o review bloqueia tecnicamente o merge.

Se for autorizado adicionar uma spec ao PR, delimite o arquivo e a branch, confirme que o novo commit é exclusivamente documental, preserve código do autor e vincule parecer ao SHA funcional revisado e ao novo HEAD. Não empilhar arquivos de orientação concorrentes. Prefira atualizar registro canônico existente quando autorizado, preservando versões e histórico.

STATE continua sob responsabilidade do escritor designado pela governança vigente (na rodada histórica de dezembro de 2026, João/Codex X, conforme Master Spec; revalidar a atribuição atual). Os revisores fornecem delta rastreável, não criam STATE concorrente nem alteram o estado alheio. Proponha atualização dos contratos canônicos somente quando uma decisão realmente mudar. Não confundir revisão, integração em homologacao, validação operacional e promoção autorizada a main. Não presumir que todos os blocos podem ser integrados juntos.

## 11. Formato de saída — reutilizar em cada rodada

Entregue uma síntese executiva e um parecer técnico por PR/SHA. Não use este modelo como pretexto para produzir burocracia; adapte a extensão à complexidade, preservando os campos necessários.

```markdown
# Revisão independente — data / rodada
## Corte remoto
PR | branch | base | HEAD | SHA anterior | estado | delta | links
## Contexto e concorrência
Fontes/versões consultadas; lacunas; decisões vigentes; outros agentes/PRs;
impacto semântico e composição, se realizada.
## Parecer por PR e SHA
Veredito | escopo | razão | condições de aceite | gates separados
### Finding [ID]
Severidade / confiança / classificação (novo, preexistente, regressão, evidência...)
Contrato e fonte:
Arquivo / símbolo / linha / SHA:
Causa e comportamento observado:
Impacto e consumidor:
Evidência e limitações:
Resultado esperado / critério de aceite:
## Validação
Cenário | SHA | ambiente | esperado | observado | status | origem da evidência
## Correções anteriores
ID | solicitação | resposta do autor | verificação independente | status
## Contribuições dos agentes
A: diagnóstico e evidência; B: qualidade, testes e evidência; C: contraprovas e evidência; coordenação: divergências resolvidas.
Agente/ambiente e atribuição confirmada pelo PO; registro cumulativo de perguntas/respostas atualizado ou ausência de novas decisões.
## Próxima ação
Dono | requisito | bloqueio ou próximo passo | autorização necessária
## Conferência final
HEAD/base revalidados; publicação realizada ou não; arquivos/refs alterados ou não.
```

## 12. Critério de término da rodada

A rodada está concluída quando o estado remoto foi inventariado no escopo autorizado, os candidatos foram vinculados a SHAs, as fontes e lacunas foram registradas, as alterações e efeitos relevantes foram examinados, os critérios foram confrontados com evidências independentes, e cada PR recebeu um veredito ou impedimento fundamentado. Não exigir resolução de todos os problemas do projeto para finalizar uma revisão. Não declarar aceite de trabalho ainda não entregue pelo Claude. Se novo código chegar depois do corte, a próxima rodada revalida o delta, mantendo continuidade.

**Regra final:** o sucesso do processo é reduzir reincidência e demonstrar comportamento correto, não gerar mais relatórios, consumir menos créditos ou aprovar rapidamente. A autonomia técnica dos agentes é preservada; a autoridade de negócio e a decisão final de integração permanecem com os responsáveis humanos.

### Registro de revisão 1.1

SR-05: acesso às fontes e precedência verificáveis; SR-07: dono por contrato e concorrência semântica; SR-09: critérios independentes e evidências acessíveis; SR-10: decisões separadas; SR-12: contexto de adoção explicitamente informativo. SR-01–04, SR-06 e SR-08 possuem critérios específicos na Release Blockers Spec 1.1 e são tratados pelo protocolo de acordo com o escopo ativo. A revisão não altera os dois papéis especializados, modo REVIEW padrão, autorização humana, disciplina de contexto, proteção de trabalho alheio ou a regra de não economizar tokens em detrimento da qualidade. Não constitui parecer externo independente nem comprovação de disponibilidade dos agentes.

### Registro de revisão 1.2

Substitui exclusivamente a limitação anterior de dois subagentes por três funções independentes, preservando a disciplina e requisitos da 1.1. Adiciona identificação do coordenador, registro de manifestações do PO, auditoria/novos testes e revalidação sistêmica por contraprovas. O caso motivador é PR #78, candidato f238e42; suas decisões e achados ficam no parecer específico, não se tornam obrigações de produto para todo PR.

## Anexo informativo — contexto transitório de adoção (SR-12)

As referências e responsabilidades nominais abaixo, assim como exemplos históricos de B01–B04, #63–#77 e AGENTS de dezembro de 2026 mencionados no corpo, são contexto da adoção inicial, não regras permanentes nem lista fechada de PRs a revisar. O protocolo normativo é aplicável ao escopo autorizado atual e aos contratos vigentes. Não incorporar IDs antigos como pré-condições universais; atualizar este anexo quando necessário, sem alterar regras por conveniência. A referência ao PR #78 indica a publicação desta revisão, não autorização automática de adoção/implementação. Consulte os HEADs, decisões e revisões vigentes.

- `MASTER-SPEC.md`, `STATE.md`, `blocks/B01-fiscal.md`, `blocks/B02-storage.md`, `blocks/B03-operational.md`, `blocks/B04-security.md` — recuperar versões vigentes e caminhos efetivos.
- F00 e pacote de reconciliação: AGENTS proposto, 01-RECONCILIAR-FONTES.md, 03-MAPA-DE-PROBLEMAS.md, 04-EXECUCAO-E-ACEITE.md, 05-REGISTROS.md.
- Auditorias de 03, 06 e 07/12/2026, review v4, conferência independente de 09/12 e padrão de desenvolvimento seguro — recuperar fontes pertinentes, preservar achados e evidências históricas.
- [Review v4 do B04](https://github.com/fiscal26/RPA-de-buscar-XML/pull/75#issuecomment-7556753024) e [spec v5 do #75](https://github.com/fiscal26/RPA-de-buscar-XML/blob/7efa386886b4237f83fe9ded31b7ff3551a5c8c1/docs/reviews/B04-PR75-REVIEW-V5-CORRECTION-SPEC.md).
- [Review v4 do B03](https://github.com/fiscal26/RPA-de-buscar-XML/pull/76#issuecomment-7556751061) e [retorno B03 em 021c986](https://github.com/fiscal26/RPA-de-buscar-XML/blob/021c986562184b2be90593afcf842ea84c26bc91/docs/reviews/b03-pr76-indicadores.md) — resultado do autor, ainda sujeito a revisão independente.
- [Review v4 do B02](https://github.com/fiscal26/RPA-de-buscar-XML/pull/77#issuecomment-7556748850).
