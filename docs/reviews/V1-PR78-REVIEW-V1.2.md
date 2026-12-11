# LotiVisse V1 — PR #78 | Parecer independente e instrução única de correção (v1.2)

**Data:** 10/12/2026 · **Parecer técnico:** CHANGES_REQUESTED · **Lançamento:** NO-GO
**Corte funcional:** `f238e42acccd1f7cb73e2a0ba6dbba13be2d3bdd` · base `homologacao@841da517c1774b49cf4a38560de75766c85b4bb3` · branch `release/v1.0.0-stabilization` · PR Draft. Revisão exclusiva do #78, não dos demais PRs.
**Autoridade:** João/Monobola autorizou publicação da reprovação e atualização documental. A decisão de alocação do agente e o escopo comercial pertencem ao PO. Não autoriza merge, tag, deploy, alteração de produção ou implementação paralela.

## 1. Instrução ao agente responsável (Codex, Claude ou outro)

Você é o único coordenador desta rodada, atuando como Staff Software Engineer. **Monobola pediu que você pergunte ao PO: "Qual agente/ambiente está sendo utilizado agora para conduzir o PR #78 — Codex, Claude ou outro? Quem é o escritor autorizado da rodada e existe outro agente trabalhando simultaneamente no mesmo contrato?"** Registre a resposta original e fonte. Caso já haja resposta inequívoca vigente, cite-a. Não presuma ferramenta/modelo pela branch, não atribua trabalho concorrente por conta própria. O PO resolve a distribuição; enquanto faltar atribuição, prossiga somente com diagnóstico/validação seguros e independentes de escrita. Não reinicie o trabalho existente nem substitua correções já verificadas. Use as duas specs 1.2 deste commit cumulativamente; recupere AGENTS hierárquicos, F00, Master, STATE, decisões posteriores, pareceres, código e testes no SHA real. O AGENTS histórico orienta main/codex/trabalho; confirmar o fluxo específico homologacao autorizado no PR e solicitar reconciliação ao mantenedor, não alterar governança unilateralmente.

### Orientações de João (falas da conversa de revisão; não são declarações do PO)

- "Não aceita um tá funcionando só porque tá escrito no texto. Você tem que ter evidência de que realmente tá funcionando."
- "A gente tem que levar em consideração as notas do PO." e "A gente mantém três e um que sempre tenta procurar esses problemas que a gente tá encontrando."
- "Então não adianta só o Codex resolver o problema em si. Ele tem que pegar a cadeia"; "Ele usou 130 testes, mas não encontraram problemas de corrupção, os problemas que foram mencionados."
- "Então basicamente o que tá acontecendo é um erro, uma correção que gera outros erros que ele não pega" (síntese fiel da observação: a correção focal não garante a cadeia).
- "qualquer nota do PO, qualquer fala do PO que for perguntado seja adicionado também em algum documento no próximo PR."

Direção técnica: três subagentes com responsabilidades distintas (A Arquitetura/Diagnóstico, B Quality Engineering, C Critical Reviewer/refutação funcional), um único coordenador. Cada um formula hipóteses e critérios próprios; B/C definem oráculos antes da solução, C procura contraprovas além dos achados já listados, não confirma por deferência. Revisar a cadeia inteira afetada, criar novos testes, auditar e reescrever/complementar testes insuficientes sem enfraquecer assertions ou perder regressões aprovadas. Validar integração e E2E com componentes reais pertinentes em laboratório e evidência reproduzível. A cada correção material repetir as regressões afetadas no SHA integrado, verificar efeitos sistêmicos e novas condições combinadas. Não economizar tokens/créditos em detrimento da qualidade, nem usar serviços pagos/reais sem autorização. Não exigir contagem, reescrita geral ou auditoria de outros PRs. Ver `PR-REVIEW-SPEC.md` 1.2.

## 2. Registro das decisões atribuídas ao PO — fonte preservada

[Nota de fiscal26 de 10/12 às 00h33 BRT](https://github.com/fiscal26/RPA-de-buscar-XML/pull/78#issuecomment-7574045091), identificada como "Decisão da PO (10/12/2026, CONFIRMADA)", texto gerado por Claude. A pergunta original e a conversa de origem não foram disponibilizadas; a autoria do comentário está verificada, a transcrição original das falas não. Não desconsiderar o direcionamento comercial relatado; registrar como REPORTADA-AGUARDANDO-FONTE para a fala original, sem inventar respostas. Trechos da nota:

> Os XML do ATF vêm direto da SEFAZ e são tratados como corretos. Se vierem errados, o erro é da SEFAZ. A leitura serve para levantar o total e nomear a pasta com o valor.
>
> **ZIP corrompido e lote parcial do ATF não serão corrigidos agora.** A busca manual no ATF deve ser desligada no futuro, quando as APIs (NF-e saída e entrada, NFC-e saída, NFS-e emitidas e recebidas) cobrirem tudo. Até lá, fica como está.
>
> Regra nova para os arquivos trazidos pelo ATF: as notas em PDF vão num PDF único, de 50 em 50 notas. NFC-e do ATF não gera PDF. Vale só para o ATF, não para o Monitor Fiscal de NF-e ou NFC-e nem para NFS-e da API. O único PDF de NFC-e que se quer é o das notas trazidas por API no Monitor Fiscal.

| ID | Interpretação e consequência | Situação |
|---|---|---|
| PO-78-01 | Fonte XML ATF confiável para apuração; não confundir confiança na origem com garantia de integridade do processamento, representação e entrega. Não inventar validação fiscal ou escolher versão divergente sem política confirmada. | Decisão relatada; regra de divergência exige reconciliação |
| PO-78-02 | Adiar a correção da parcialidade/ZIP ATF (V1-B02) enquanto se planeja substituição pelas APIs. Não reabrir a implementação por preferência técnica; manter risco e contrato histórico ENT-007/REQ-ENTREGA-005 rastreados, sem declarar corrigido. Condição de retirada: cobertura comprovada e autorização. | ADIADA por decisão relatada; release depende do perímetro e risco residual |
| PO-78-03 | NF-e do ATF em grupos de até 50, por empresa/competência/tipo; NFC-e do ATF sem PDF. Preservar originais, avisos, cancelamento e consistência. Não aplicar a outros fluxos. CT-e individual conforme comportamento reportado. | Requisito relatado; implementação atual em revisão |
| PO-78-04 | Nota diz que item 1 está sendo resolvido via Codex, depois item 3; relatório indica tratar itens um a um no #78, com decisão de integração em homologação por João. | Atribuição histórica reportada; confirmar responsável atual com PO |

No próximo retorno deste PR e em cada PR subsequente, manter documento canônico cumulativo de decisões do PO conforme protocolo §B2, incluindo perguntas originais, respostas, autoria/fonte, confirmação, interpretação separada, impactos e substituições. Se existir fonte canônica, atualizá-la; caso contrário propor `docs/engineering/PO-DECISIONS.md` conforme convenção. Este registro inicial não substitui F00 nem cria uma decisão nova. Informar expressamente se nenhuma nova manifestação ocorreu. Disponibilizar fonte aos três subagentes, sanitizar conteúdo privado.

## 3. Evidência independente e alcance

O relatório inicial `docs/engineering/V1.0.0-PR78-VALIDACAO.md` refere-se ao candidato `262dfc3`; os commits de agrupamento posteriores (21541b8, 8e0daa7, dcab412, f238e42) precisam de aceite próprio. O comentário posterior relata 384 testes aprovados/3 pulados, 19 cenários Chromium e teste de 101 DANFEs reais. Não foram disponibilizados ao revisor logs integrais individuais, pareceres completos ou confirmação independente das sessões de subagentes; resultados do autor permanecem REPORTADOS, não falsos por ausência de acesso. O número de testes não constitui cobertura.

A revisão anterior de João/ChatGPT executou trechos efetivos de navegador.py e arquivos.py, comparados à fonte remota por FNV, com filesystem temporário e pypdf reais, parser/renderizador/contexto simulados. Não houve checkout integral, nova execução da suíte do autor, Chromium real nesta revisão, ATF/Drive/Domínio reais, dados de clientes, subagentes próprios ou teste de produção. Os resultados brutos estão transcritos abaixo; pacote independente foi entregue a João (`PR78-evidencias-review.zip`, `RESULTADOS.txt`). Não presumir que está acessível no GitHub: solicitar cópia sanitizada ou reconstruir testes independentes no checkout. Este documento não alega ter repetido os ensaios nesta publicação.

```text
Exact excerpt checks: PASS; source FNV matches connector. No full checkout; parser/renderer/context doubled; actual filesystem/pypdf.
CAPTURE Base new= 1 0 widths= [[200]]
READ_RETRY Base 0 0
CAPTURE Head new= 1 1 widths= [[200], [300]]
READ_RETRY Head 0 1
INITIAL_LIST_FAIL_THEN_NEW_PDF 0 0 collected 0
GROUP_101 3 pages= [50, 50, 1] exact ordered widths= True
CORRUPT_EXISTING 0 bytes= b'not a PDF'
DIVERGENT_SAME_KEY 0 total (1, 200) PDF widths [100]
ALL_RENDER_FAIL_NEW_NOTE 0 old_pdf [100] notice False
NO_ACTIVE_KEYS_NO_MANIFEST 0 stale PDF True
INTERRUPTED_GROUP first pages 50 last first width 149 second unchanged True manifest unchanged True missing width 150 True
INTERRUPTED_GROUP_RETRY repaired
All independent observations reproduced.
```

Preservar melhorias demonstradas: captura de duas versões do mesmo caminho (base 1/2, candidato 2/2); recuperação após falha de leitura; agrupamento 101 notas em 50/50/1 com identidades sintéticas distinguíveis. A causa exata do relato de campo ainda não foi estabelecida. Evidência focal não aprova jornada completa.

## 4. Findings — condições objetivas, não prescrição de arquitetura

| ID | Severidade, evidência | Local/causa e impacto | Resultado obrigatório |
|---|---|---|---|
| RV78-01 | P1, reproduzido focal, novo critério de reutilização inadequado | [arquivos.py:565–576](https://github.com/fiscal26/RPA-de-buscar-XML/blob/f238e42acccd1f7cb73e2a0ba6dbba13be2d3bdd/robo/arquivos.py#L565-L576): existência basta; PDF corrompido permanece, retorno 0 | Confirmar identidade/conteúdo e conjunto válido; regenerar ou comunicar pendência; preservar originais |
| RV78-02 | P1, reproduzido focal, novo | [arquivos.py:593–627](https://github.com/fiscal26/RPA-de-buscar-XML/blob/f238e42acccd1f7cb73e2a0ba6dbba13be2d3bdd/robo/arquivos.py#L593-L627): interrupção entre partes deixa uma nota ausente no conjunto local; reexecução recuperou, publicação externa não testada | Nenhum conjunto misto/incompleto é tratado como entrega válida; recuperar após interrupção e demonstrar o consumidor |
| RV78-03 | P1, reproduzido focal + efeito no consumidor estático | [arquivos.py:577–589](https://github.com/fiscal26/RPA-de-buscar-XML/blob/f238e42acccd1f7cb73e2a0ba6dbba13be2d3bdd/robo/arquivos.py#L577-L589): falha total de geração mantém PDF de uma nota quando duas esperadas, sem aviso. `salvar_originais` e [robo_xml.py:667–739](https://github.com/fiscal26/RPA-de-buscar-XML/blob/f238e42acccd1f7cb73e2a0ba6dbba13be2d3bdd/robo/robo_xml.py#L667-L739) não demonstram propagação de incompletude de PDF | Preservar cópia válida, indicar incompletude quando PDF obrigatório, recuperação posterior, estado/aviso verdadeiro; testar integração |
| RV78-04 | P1, reproduzido focal, preexistente e agravado pelo cache novo | [valor_total](https://github.com/fiscal26/RPA-de-buscar-XML/blob/f238e42acccd1f7cb73e2a0ba6dbba13be2d3bdd/robo/arquivos.py#L354-L368) usa última versão; [gerar_pdfs](https://github.com/fiscal26/RPA-de-buscar-XML/blob/f238e42acccd1f7cb73e2a0ba6dbba13be2d3bdd/robo/arquivos.py#L485-L516) primeira; lista de chaves não distingue bytes. Total 200, PDF sintético 100 | Reconciliação coerente por identidade e conteúdo, preservar versões/originais, aviso de conflito e política confirmada; não presumir erro da SEFAZ nem validar fiscalmente por conta própria |
| RV78-05 | P1, reproduzido focal, novo agrupamento | [arquivos.py:563–573](https://github.com/fiscal26/RPA-de-buscar-XML/blob/f238e42acccd1f7cb73e2a0ba6dbba13be2d3bdd/robo/arquivos.py#L563-L573): sem chaves ativas e sem registro, PDF antigo permanece | Cancelamento/nenhuma nota ativa combinado com registro perdido/ilegível: impedir oferta como ativo, preservar histórico conforme contrato |
| RV78-06 | P2, reproduzido focal, fallback novo; impeditivo se única fonte ativa | [navegador.py:293–299](https://github.com/fiscal26/RPA-de-buscar-XML/blob/f238e42acccd1f7cb73e2a0ba6dbba13be2d3bdd/robo/navegador.py#L293-L299): primeira lista confiável vira baseline e documento criado durante falha não é capturado | Não atribuir arquivo antigo incorretamente; recuperar legítimo por evidência de origem ou explicitar incerteza/pendência; testar sem evento e com evento; não importar tudo indiscriminadamente |
| RV78-07 | P1, estático e reconhecido pelo autor | [drive.sh:63–82](https://github.com/fiscal26/RPA-de-buscar-XML/blob/f238e42acccd1f7cb73e2a0ba6dbba13be2d3bdd/servidor/drive.sh#L63-L82): cópia não remove partes antigas, risco aumentado por renumeração/pasta renomeada; destino real não ensaiado | Reconciliar versões e conjunto efetivamente acessível ao escritório, preservar exclusão autorizada e legado; demonstrar com destino fictício e gate real autorizado |
| RV78-08 | P2, estático e reconhecido pelo autor | `conjunto.json` passa pela publicação genérica; não confirmado destino real nem vazamento | Separar estado auxiliar e arquivos entregáveis por contrato; não apresentar registro interno como documento fiscal; verificar seleção |
| RV78-09 | P1 de release, preexistente, estático | `robo_xml.py:728–737` e `drive.sh:75`: resultado local não comprova chegada no destino | V1-B05 exige entrega confirmada e retomada, não atribuir todo o defeito ao agrupamento; manter gate de release separado do aceite focal |

RV78-01/02/03/05/07 decorrem do novo comportamento ou são materialmente relevantes para ele; RV78-04 já estava reconhecido em andamento; RV78-06 requer delimitar recuperabilidade; RV78-08 exige contrato de entrega; RV78-09 é gate sistêmico anterior, não justificativa isolada para reescrever o recorte atual. Não confundir ausência de prova do destino com incidente confirmado. Corrigir os defeitos materiais no escopo autorizado e demonstrar/reclassificar com evidência; não reabrir parcialidade adiada como tarefa imediata. Se novo HEAD existir, revalidar o delta antes de estender o parecer.

## 5. Critérios de validação obrigatórios e exemplos mínimos

- Derivar expectativas da decisão comercial e do contrato antes de ler a solução. Mapear toda a cadeia afetada: captura → identidade → XML/total/PDF → persistência/versão → entrega/retomada → estado e aviso → utilização pelo escritório. Analisar dependências e consumidores, inclusive armazenamento e publicação; não modificar tudo indiscriminadamente.
- Novos testes por classe de falha. Auditar os antigos e reescrever/complementar os insuficientes sem afrouxar assertions. Para agrupamento: identidades/conteúdo distintos e ordem, fronteiras 49/50/51 e múltiplas partes, cancelamento, nota tardia, alteração de total, repetição, XML/PDF divergente, versão anterior, arquivo existente inválido, ausência de registro combinada com cancelamento, falha total e parcial de renderização, interrupção antes/depois de publicação/registro, retomada e legado. Comparar conjuntos esperados/observados e avisos; não usar só quantidade de páginas ou arquivos. PDFs sintéticos discrimináveis, pelo menos ensaio representativo do gerador real no ambiente suportado. Nenhum dado de cliente.
- E2E local dos fluxos afetados com navegador e componentes de integração pertinentes; verificar artefatos no destino de teste, estado persistido, avisos e recuperação. Separar mocks, integração nativa e homologação autorizada. Para destino remoto, usar simulação representativa de cópia/renumeração/interrupção e verificação de conteúdo; teste do Drive real e Domínio em destino autorizado é gate posterior. Não exigir teste real sem autorização.
- C deve criar contraexemplos próprios adicionais a partir dos invariantes, A verificar consequências e B revalidar regressões. Se descobrir novo defeito material, retornar à causa e repetir a cadeia afetada no novo SHA. Não aceitar "já corrigido" por declaração, relatório ou total de testes. Evidência independente por agente, ambiente/versões/fixtures/comando, esperado/observado, SHA, resultado e artefato sanitizado acessível; declarar indisponibilidade. Não simular três agentes. Reutilizar teste válido e evidência equivalente, não substituir investigação.
- Registro no retorno: ID RV78, disposição, causa, efeito, teste antigo auditado, novo teste, resultado base/candidato, consumidores e evidência. A/B/C entregam pareceres próprios, coordenador reconcilia divergências e identifica limites. Inclua novo registro cumulativo de decisões do PO. Não economizar tokens, mas respeitar cotas/custos operacionais e autorizações.

## 6. Decisão e próxima ação

CHANGES_REQUESTED sobre o SHA funcional indicado. V1-B01 ainda aberto; V1-B02 adiado conforme nota; V1-B03–08 não demonstrados no candidato integrado. Não usar o parecer como pedido de refazer todo o produto ou como autorização para alteração em outros PRs. O PO define o responsável único e a sequência comercial, o coordenador escolhe a solução mínima coerente. A decisão de lançamento segue NO-GO enquanto houver impeditivos aplicáveis, falta de evidência essencial ou ausência de autorização. Manter Draft, não fechar nem integrar automaticamente. Responder no mesmo PR com o SHA efetivamente revisado, decisões do PO e evidências individuais; não confundir revisão interna com aprovação externa.

Este parecer não afirma que todos os nove findings são novos, que as decisões originais foram integralmente verificadas ou que ocorreu perda em produção. A revisão anterior foi focal; os resultados são contraprovas de comportamento, não homologação. O compromisso é demonstrar a cadeia inteira afetada e evitar que uma correção gere outra regressão.
