# LotiVisse V1.0.0 | SPEC 05 — Continuidade fiscal dos monitores

**PR #78 · 14/12/2026 · P1; pode correr em paralelo após contrato de tentativa 01**

**Rastreabilidade:** R41–R47; T10/T11; PO-78-15/16/17/18/19, V1-B03/B04, X05, V09. IDs e linhas referem-se à revisão de impacto anexada, não a nova auditoria do HEAD.

## Protocolo obrigatório de execução (todas as frentes)

Atue como Staff Software Engineer responsável por corrigir impeditivos reais da LotiVisse V1.0.0. Modo IMPLEMENTAÇÃO CONTROLADA, apenas nesta frente. A aprovação de release não é delegada ao agente.

1. Leia `AGENTS.md`, `STATE.md` se existir, F00, `docs/engineering/PO-DECISIONS.md`, `docs/engineering/PR-REVIEW-SPEC.md`, `docs/engineering/V1.0.0-RELEASE-BLOCKERS-SPEC.md`, o questionário e a revisão de impacto anexados. Consulte decisões posteriores autorizadas. Fixe o HEAD e o SHA funcional atuais; a referência histórica desta spec é PR #78, HEAD `9ebe7753774108dcefa196803a7cfea14bb78dc7`, funcional `d4db043dfd49054a3c177b1e444ffbacd43bf18d`. Não presuma que o HEAD atual seja igual. Identifique trabalho de outros agentes, mudanças locais e branch de destino (há divergência AGENTS/F00). Não sobrescreva alterações alheias, não cherry-pick PR paralelo sem revisar, não faça merge/deploy. Se não houver autorização de escrita no repositório, produza plano/diff sem alterar.
2. Consulte as falas e complementos da PO antes das interpretações técnicas. Uma decisão nova substitui somente a obrigação incompatível. Preserve os demais contratos, testes válidos e adiamentos. Registre delta no registro canônico e spec de release quando autorizado: ID, decisão anterior, nova, requisito, arquivos, testes substituídos e justificativa. Não eleve hipótese ou preferência a requisito obrigatório.
3. Use três papéis independentes: A — engenharia/diagnóstico e implementação; B — qualidade, contraprovas e oráculos independentes; C — Staff crítico, sem autoria da correção, revisando invariantes, variantes, concorrência, recuperação e efeitos em outros fluxos. A coordenação reconcilia resultados. B reproduz antes e valida depois; C faz primeira refutação e segunda revisão após correções. Se não houver subagentes reais, declare e execute papéis separados sem simular independência. Não use votação ou quantidade de testes como aceite.
4. Reproduza no SHA atual com dados fictícios; se já corrigido, prove com os mesmos oráculos e não implemente novamente. Corrija a causa compartilhada, incluindo tarefa, timer e reconciliação quando aplicáveis. Priorize código e contratos existentes; não introduza plataforma, dependência ou arquitetura nova sem necessidade demonstrada. Testes anteriores que codificam comportamento revogado devem mudar explicitamente; não remover cobertura para obter verde. Teste positivo, negativo e regressão cruzada; nenhuma prova de mocks equivale a homologação externa.
5. Severidade: P0 = risco material de violação de isolamento, perda/corrupção grave ou irreversível; P1 = função obrigatória inviável, entrega falsa ou resultado fiscal materialmente incorreto. P2 e melhorias ficam fora desta execução salvo se forem causa necessária de P0/P1. Classifique evidência como reproduzido, análise estática, corrigido comprovado, parcial, hipótese ou homologação pendente. Só marque um impeditivo encerrado com prova do comportamento final. Não amplie escopo por preferência, desgaste, número de commits ou desejo de fechar PR.
6. Não use produção, credenciais reais, dados fiscais de clientes ou serviços pagos sem autorização específica. Nenhuma limpeza destrutiva, migração de histórico ou mudança de ACL real é autorizada por este documento. Preserve segredos. Use fixtures e destino descartável. Pare somente a operação afetada quando houver risco e avance nas independentes.
7. Entregue relatório com SHA inicial/final, delta de decisões, IDs R/N/T, arquivos/linhas e migrações, reproduções antes/depois com comandos, saída e artefatos sanitizados, resultado das suítes, oráculos de estado/bytes/acesso, parecer independente, limitações e dependências. Informe separadamente `PASS LOCAL`, `FAIL`, `PENDENTE HOMOLOGAÇÃO`, `CONDICIONAL` ou `FORA DO ESCOPO`. Não declare GO global. Registre handoff em STATE ou documento de continuidade aplicável. Commit/push somente conforme autorização e fluxo confirmado.

## Contrato e divergência
Cobertura da competência inteira com progresso entre rodadas; parcial pode ser entregue com aviso. NFC-e RN e NF-e emitidas Beta continuam. Orçamento de 150 consultas por rodada e reconsulta manual atual + duas competências anteriores permanecem conforme decisão anterior; janela automática 48 h desde autorização é distinta. T10/T11 apontam defeitos independentes dos DANFEs e do armazenamento.

| Registro | Evidência histórica e ponto de leitura | Correção exigida |
|---|---|---|
| R41 | Série 330/400, histórico fixo 300 deixa 29/99 sem busca. `config.py:230–244`, `nfce.py:319–328` | Progresso persistente até fronteira da competência, sem elevar teto a solução única |
| R42 | Resposta 999 isolada vira vago encerrado. `nfce.py:243–252,297–313,351–355` | Distinguir inconclusivo técnico de ausência fiscal comprovada, recuperar mesmo após virada |
| R43 | 201 pendentes, primeiros 200 não avançam e 201º nunca entra. `schema.sql:3813–3818,3890–3895`, `nfce.py:564–569`, `nfe_emitidas.py:214–221` | Progresso/justiça antes do limite SQL; preservar cota e persistência |
| R44 | NSU 2 ilegível seguido de 3 válido; cursor vai a 3 sem recuperação durável, aviso sobrescrito. `nfe.py:145–152,589–606,619–621` | Registrar pendência antes de avançar ou segurar cursor, recuperar e conservar avisos |
| R45 | Filial vencida vence preferência sobre matriz válida nos três monitores. `schema.sql:663–666,3563–3570,3835–3838,3911–3914` | Filtrar elegibilidade/autorização antes da preferência; não ampliar acesso entre empresas |
| R46 | Modelos 55/65: emissão 30/11 23h45, autorização 01/12 00h30 UTC−3; reconsulta move mês com XML anterior. `nfce.py:407–409,507–514`, `nfe_emitidas.py:166–173`, `schema.sql:3953,3965–3967,4038,4049` | Preservar emissão confirmada; status não troca competência sem evidência fiscal válida |
| R47 | Nota emitida 72h atrás, autorizada 24h atrás fica fora. `schema.sql:3825–3829,3901–3905` | Aplicar janela automática pela autorização; tratar ausência de data explicitamente, sem confundir botão manual |

## Aceite independente
| ID | Ensaio | Oráculo |
|---|---|---|
| 05-A | 330/400 notas, múltiplas séries, várias rodadas, reinício e cota 150 | Cobertura progride até fronteira mensal, lista de chaves pesquisadas prova avanço; parcial avisa sem reter pacote válido |
| 05-B | 999 isolado em 27/11, origem normal em 01/12, vaga conclusiva de controle | Pendência técnica recuperável, vago real tratado conforme PO-78-17 |
| 05-C | 201 pendentes, primeiros 200 falham persistentemente, três ou mais reservas | 201º alcançado, progresso persistente e sem exceder orçamento |
| 05-D | NSU 2 ilegível/3 válido, queda antes e depois do cursor | NSU 2 recuperado na rodada seguinte, 3 não duplicado, avisos de lacuna/ciência preservados |
| 05-E | Matriz válida, filial sem certificado, depois filial vencida; reativação e próxima reserva nos três monitores | Escolha de certificado vigente e autorizado ou pendência verdadeira |
| 05-F | Modelos 55/65 na virada do mês e reconsulta de situação sem XML novo | Data/competência e XML originais coerentes no SQL, relatório e entrega |
| 05-G | Autorizações 47h59/48h/48h01, emissão antiga, autorização desconhecida, botão manual atual+2 | Fronteiras do contrato respeitadas; documentar interpretação de manual se ambígua e consultar PO só se material |
| 05-H | Evento conhecido antes/depois da nota, ciência falha e recupera, retorno tardio de tentativa | Status fiscal e totais/avisos coerentes; R48/R49 não dados por resolvidos sem prova |

## Limite
Não remover Monitor, RN Beta, emitidas ou funções ativas; não exigir expansão de UFs, contabilidade fina de créditos ou novo coletor. X05 adia descoberta de cancelamento posterior à importação, não autoriza ignorar evento já conhecido. Preserve orçamento e controles de inconclusivas, sem transformar parcial em sucesso integral. R40/48/49 ficam na matriz da 06; corrigir apenas se prova revelar P0/P1.
