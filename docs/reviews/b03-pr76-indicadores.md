# B03 / PR 76 — correção após Review v4

Referência: `433377e76bf8a0081c444cf88b9a0117bd0e4de6` sobre `homologacao@841da517`.
PR 75: candidato funcional `93314c36d398812059574eb4760eee1ad62d08a5`; HEAD remoto final `7efa386886b4237f83fe9ded31b7ff3551a5c8c1` (somente adição da spec de revisão v5). Ambos preservados.

## Fontes e escopo

- [Review v4](https://github.com/fiscal26/RPA-de-buscar-XML/pull/76#issuecomment-7556751061), HEAD/base, `main`, AGENTS hierárquicos, produtores/consumidores e testes existentes conferidos antes de editar. HEAD era exatamente o revisado, sem edições locais; `main@3297956` já era antepassado.
- Foi criado checkout separado em `/workspace/RPA-PR76`. Nenhum arquivo, commit ou ref de trabalho do PR 75 foi alterado por esta intervenção. O conflito do AGENTS versionado (`codex/trabalho`/`main`) com a instrução da rodada foi registrado: executar na própria branch do PR 76 e integrar somente em `homologacao`, após aprovação humana.
- As fontes integrais STATE/MASTER-SPEC/F00 e pareceres avulsos continuam indisponíveis no ambiente, conforme a busca e autorização de prosseguimento do PO neste chat. Não se inventaram decisões nem se alterou B01/STATE.
- O PO autorizou alterar a versão candidata da migração e exigiu evidenciar a correção. O SHA B01 `dd26d08180ae806d804c3b0bf9c7533735a3715f` não pôde ser obtido do remoto (`not our ref`). O histórico real de implantação não foi consultado com credenciais reais.

## Causas e decisões

| Tópico | Causa | Decisão e comportamento |
|---|---|---|
| RV4-B03-01 / LV-18 | A consulta dos 50 agendamentos também alimentava Pendências. A última tarefa por empresa/origem podia esconder outra competência/serviço não resolvido. | Consulta operacional independente do recorte histórico. Resultado posterior só resolve o mesmo escritório/empresa/origem/competência/serviço. Sucesso em outro mês/serviço/origem e tentativa aberta não resolvem falha antiga. |
| Custo/completude | Buscar todo o histórico sem orçamento cresce indefinidamente; buscar só erros não permite saber se houve resolução posterior. Agregação SQL nova exigiria outro contrato/migração e duplicação da classificação de serviços. | Leitura paginada por ID, orçamento de 5.000 tarefas e validação de páginas/relacionamentos. No excesso, erro ou dados incompletos, exibir limitação e acesso inequívoco ao histórico, sem afirmar ausência global. Sem serviço ou RPC novo. |
| Acesso às anteriores | A listagem de Agendamentos mostrava só 30 registros, portanto um link genérico não permitia alcançar execuções antigas. | Paginação por data de criação/ID, com cursor validado e RLS da sessão. Contagens da página também usam leitura paginada e ficam indisponíveis se incompletas. |
| RV4-B03-02 / O04 | Serviços eram históricos, mas empresas processadas eram contadas pela última tarefa. Estados desconhecidos podiam entrar como sucesso. | Empresas com resultado = distintas com algum serviço finalizado no recorte. Serviços = empresa × serviço × execução; repetição também conta. Taxa = concluídos/sem movimento ÷ finalizados com ou sem erro. Cancelados, abertos e desconhecidos ficam fora da taxa; desconhecidos são informados. Empresas sem falhas exigem ausência de erro/aberto/desconhecido no mesmo recorte, sem alegação de estado global atual. |
| O02 / Brevo | A soma de modalidades/períodos não comprova cota transacional disponível. | Exibir créditos separados por modalidade e período; SMS não entra. Zero confirmado continua visível na modalidade, dados desconhecidos não viram zero, e não se afirma disponibilidade de envio transacional. |
| LV-15 / O03 | Quantidade de downloads × constante parecia cobrança efetiva e o mês anterior era apresentado como zero no atual. | Identificar estimativa e preço de referência; preservar e identificar último período informado. Não implementar débito/contabilidade sem contrato aprovado. |
| Colisão de migração | B01 e B03 compartilhavam o prefixo `20261207140000`, sem conflito Git. | B03 passa a `20261209230000_saldo_ultima_leitura.sql`, com SQL idêntico e referências atualizadas. Não é reprodução de falha de implantação; é correção da colisão de versão relatada. Histórico aplicado não deve ser reescrito. |

## Arquivos e consumidores

- `web/lib/painel.ts`: `lerTarefasDoPainel`, `lerPendenciasDoPainel`, `resumoPendencias` e `resumoPainel`. Paginação validada, classificação de estados conhecidos, identidade de resolução e populações distintas. Mantidas as saídas usadas por notificações/execuções; o consumidor de notificações conserva seu próprio recorte e não é prova de completude global.
- `web/app/painel/page.tsx`: consultas independentes, rótulos/populações, acesso à execução da pendência e ao histórico, estados de falha/indisponibilidade/identificação, ranking/alertas com apuração parcial explicitada.
- `web/app/painel/agendamentos/page.tsx`: páginas anteriores e contagens completas ou explicitamente indisponíveis.
- `web/lib/saldos-api.ts`: créditos por modalidade/período, estimativa Meu Danfe e validação de saldo 2Captcha. Não altera nem condiciona o envio de e-mail do PR 75.
- Migração B03 renumerada, documentação de implantação e testes/fixtures. Não foi editado o esquema consolidado, robô ou SQL do B01.

**Contrato consultado da Brevo:** [modelo oficial GetAccountResponsePlanItem](https://github.com/getbrevo/brevo-python/blob/7aac281c4b813d1848a2eadcdcb2ef89300515bf/src/brevo/account/types/get_account_response_plan_item.py) e [modalidades](https://github.com/getbrevo/brevo-python/blob/7aac281c4b813d1848a2eadcdcb2ef89300515bf/src/brevo/account/types/get_account_response_plan_item_type.py). Os campos descrevem créditos, modalidade e início/fim do período; não comprovam soma entre planos ou cota transacional. Nenhuma conta real consultada.

## Evidências e situação por critério

**Antes:** os 24 testes focais existentes passaram em `433377e`, mas a contraprova pelo navegador com mais de 50 agendamentos não encontrou a pendência antiga. A prova passa pelo portal/SDK e banco nativo, não somente pela função de resumo.

| Critério | Situação / evidência |
|---|---|
| RV4-B03-01 / LV-18 / O04 | Corrigido no candidato: leitura independente, identidade por competência/serviço, dados incompletos e orçamento explícitos, navegação às anteriores. Prova inclui sucesso que não resolve, resolução parcial e tentativa aberta. |
| RV4-B03-02 / O04 | Corrigido no candidato: populações declaradas, sucesso histórico com execução aberta, identidade compartilhada, falha em outra origem e estados desconhecidos. Contagens históricas não alegam empresa globalmente em dia. |
| O01 / 2Captcha | Preservado: produtor Python original → RPC HTTP nativo → tabela → cartão, leitura válida/falha/recuperação/legado sem idade. Não substituído por chamada direta de função auxiliar no aceite principal. |
| O02 / Brevo | Corrigido no recorte: modalidades/períodos separados, SMS fora, sem soma ou promessa de cota transacional. Validação real da conta continua operacional. |
| O05 / MEI | Preservado: usa `carregarMeis`/apuração existente, ranking e detalhe anual/mensal; janeiro max(100,150)=150, fevereiro max(200,100)=200, total 350. Ausência/falha/apuração parcial não afirma faturamento zero. LV-21 fora do recorte. |
| O03 / LV-15 | Parcial: rótulo e preservação de período corrigidos; contrato comercial de evento/débito/período/conciliação continua aberto. |
| Versão da migração | Corrigida a colisão relatada no arquivo B03 e referências, por autorização do PO, sem mudar o SQL. Instalação/atualização/reaplicação testadas. Composição SQL integral com B01 e histórico real permanecem pendentes. |
| Preservação do PR 75 | Composição descartável sem conflitos com `93314c3`, 11 arquivos específicos do PR 75 idênticos, 12 jornadas de acesso aprovadas, tipos/build aprovados. Checkout e ref do PR 75 preservados. |

### Resultados locais

| Comando / verificação | Resultado |
|---|---|
| `node --test tests/*.test.cjs` | 170 aprovados, zero falhas. |
| `npm run test:interface` | 27 verificações aprovadas, incluindo cinco larguras da Visão geral e navegação existente. |
| `npm run test:painel` | 9 jornadas com Next/SDK reais, PostgreSQL 17.12 e PostgREST 13.0.7; resolução, indicadores, RLS, páginas anteriores, falhas/incompletude, MEI, Brevo/Meu Danfe, produtor 2Captcha e orçamento. |
| `npm run test:saldos:nativo` | Instalação nova, atualização legada, falha/recuperação, reaplicação, privilégios RPC/RLS e versão distinta aprovados. Grants por coluna do esquema preservados: login legível, senha cifrada inacessível ao usuário. |
| `npm run typecheck` / `npm run build` | Aprovados no candidato e na composição com o PR 75, com variáveis fictícias. |
| `npm run test:acesso` na composição descartável | 12 jornadas do PR 75 aprovadas; sessão/provedores simulados conforme a documentação daquela suíte. |
| Contraprova `PAINEL_REF=433377e… npm run test:painel` | Falha esperada: pendência antiga não aparece no candidato anterior. Os 24 testes focais antigos sozinhos não detectavam o problema. |

Os logs locais são `/tmp/pr76-node-final.log`, `/tmp/pr76-interface.log`, `/tmp/pr76-painel.log`, `/tmp/pr76-migracao-nativa.log`, `/tmp/pr76-build.log`, `/tmp/pr76-typecheck-final.log` e `/tmp/pr76-painel-antes.log`. A regressão da composição consta em `/tmp/pr76-composicao-acesso.log`, `/tmp/pr76-composicao-types.log` e `/tmp/pr76-composicao-build.log`. Capturas finais do painel: `/tmp/xml-painel-TaEudK`; acesso composto: `/tmp/xml-acesso-ZEJ2Bi`. Os diretórios também são impressos pelas suítes; não contêm dados reais. Uma repetição foi interrompida por falta de espaço local; removidos apenas builds temporários, as verificações nativas foram repetidas sequencialmente.

### Composição com PR 75

A composição usa `git merge-tree --write-tree`, sem merge, checkout ou push na branch do PR 75. A árvore foi exportada em `/tmp/pr76-composicao-iyoqg8jb`; metadados em `/tmp/pr76-composicao.json`. Os 11 blobs específicos do PR 75 ficaram idênticos ao HEAD `93314c3` (ações de recuperação/equipe, email/site, documentação e provas de acesso). Os arquivos compartilhados `package.json` e `IMPLANTACAO.md` preservaram os comandos e a seção de cadastro/retomada de acesso. A composição funcional foi testada antes dos ajustes finais restritos à documentação e à fidelidade das permissões da fixture nativa do PR 76, que não é usada pela suíte de acesso.

Na conferência final o PR 75 recebeu de outro autor `7efa386`, que adiciona somente `docs/reviews/B04-PR75-REVIEW-V5-CORRECTION-SPEC.md`. Seu código funcional é idêntico ao `93314c3` testado. A spec foi lida para conferir dependências/escopo; suas novas pendências pertencem ao PR 75 e não são corrigidas nem encerradas pelo PR 76. A composição final foi recalculada com esse HEAD e preserva também o novo documento, sem conflitos ou alteração funcional frente à composição testada. A existência dos 12 testes aprovados não equivale ao aceite da revisão v5 do PR 75.

A migração renumerada tem conteúdo byte a byte idêntico ao arquivo anterior. Nenhuma migração foi aplicada em ambiente real e o PR continua candidato a revisão independente.

## Limites de aceite e riscos residuais

- Consultas paginadas são leituras sucessivas, sem snapshot transacional. O orçamento de 5.000 tarefas limita custo e é declarado quando excedido; não prova ausência global. Não há benchmark de toda a carteira de produção.
- O aceite do painel usa PostgreSQL/PostgREST nativos e RLS; sessão/JWT de teste e provedores são fictícios. Não equivale a teste de GoTrue, SMTP, Brevo, 2Captcha ou conta real. A regressão do PR 75 tem ambiente/limites próprios.
- Não foi comprovada a migração SQL B01 indisponível nem o histórico aplicado dos ambientes. Antes de integrar, reconciliar com João/STATE e conferir se alguma versão antiga já foi registrada; não apagar ou renumerar histórico aplicado.
- Fontes integrais ainda ausentes, LV-15 comercial, LV-21 e outros blocos não são encerrados por esta correção. A revisão independente do novo SHA e aprovação humana para `homologacao` continuam necessárias.
- Nenhum merge de branch, mudança de outro PR ou implantação de produção. Composição de teste deve usar apenas árvore Git exportada em diretório descartável.
