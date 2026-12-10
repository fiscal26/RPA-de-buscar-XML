# B04 / PR 75 — cadastro, convite e recuperação

Rodada de 09/12/2026. Referência da revisão: `95d2e9be73c0aa1064bc05c40c048130f884a582`.
Base remota conferida: `homologacao@841da517c1774b49cf4a38560de75766c85b4bb3`.
Este registro cobre RV4-B04-01/Q01 e o recorte SEC-FIND-006/014; B04 transversal permanece bloqueado.

## Fontes e governança

- [Review v4](https://github.com/fiscal26/RPA-de-buscar-XML/pull/75#issuecomment-7556753024), código e instruções hierárquicas consultados antes da edição. Checkout sem alterações; HEAD igual ao SHA revisado. `main@3297956830a7133b1c2ff4dadd82c69a7f23796e` é antepassado do HEAD; não havia atualização de main a incorporar.
- `AGENTS.md` versionado orienta `codex/trabalho` e PR para `main`. Conflito registrado: a instrução específica do PO e desta rodada determina a própria branch `codex/v3-b04-origem-recuperacao`, com base `homologacao`, aprovação humana e sem merge. Não se altera a governança neste PR.
- Histórico dos chats **Preparar regras de auditoria** (`6b16de0d-ba14-83e9-aa8f-fe9f50a9101b`) e **Visualize RAP XML repository** (`6afd96e9-692c-8191-95b7-27c0ad482008`) consultado a pedido do PO. Recuperados o contrato B04 Q01–Q08, trechos do handoff v3 e as decisões F00 sobre escopo de gestor/colaborador. O histórico confirma B04 sob Codex do PO, B01/STATE sob João/Codex X e revisão independente por SHA.
- Os arquivos citados nesses chats eram locais e não estão neste ambiente/refs remotas. Não foi recuperada a íntegra vigente de STATE, MASTER-SPEC, F00, pareceres avulsos ou conferência independente de 09/12 além do comentário v4. O PO autorizou prosseguir e informar essa lacuna ao final. Não se inventou conteúdo nem se alterou o STATE ou contratos de B01.

## Causa, alternativas e decisão

`conferir()` aceitava cadastro sem senha quando as duas variáveis da Brevo existiam. `criarEscritorio()` e `criarPessoa()` gravavam organização/login/perfil antes de `boasVindas()` gerar o link. O gerador exigia origem HTTPS; sem ela, o cadastro ficava salvo com senha aleatória desconhecida e a mensagem sugeria uma recuperação também indisponível.

Compararam-se:

| Alternativa | Integridade e recuperação | Compatibilidade/custo |
|---|---|---|
| Só validar configuração antes | Evita a falha determinística, mas não resolve indisponibilidade transitória após persistência nem cadastros anteriores | Pequena, insuficiente isoladamente |
| Estado de ativação persistido + retomada | Permite acompanhar pendência durável, mas exige contrato de estados, migração e sincronização com Auth, login e recuperação | Custo desproporcional ao recorte; não adotada |
| Validação prévia + retomada pelas ações administrativas existentes | Impede cadastro sem senha com configuração inválida; preserva cadastro em falha transitória e oferece reenvio ou senha provisória | Escolhida; sem migração, sem alteração de RLS/sessão/autenticação |

O resultado de envio é comunicado como sucesso ou aviso separado do cadastro. Não há afirmação de entrega à caixa postal ou de estado durável da ativação. `Ativo` continua significando autorização administrativa.

## Implementação e consumidores

- `web/app/painel/equipe/actions.ts`: `conferir`/`conferirConvite` verificam pré-condições antes de persistir cadastro sem senha. `boasVindas` mantém o cadastro e informa envio não confirmado, sem diagnóstico bruto, com caminho de retomada. Com senha provisória, o acesso pode ser usado mesmo sem origem/envio. `reenviarConvite` usa o alvo permitido existente, exige pessoa/escritório ativos e o freio de recuperação. Não recria usuário, não modifica a senha atual e usa e-mail do perfil consultado no servidor.
- `Formularios.tsx`/`page.tsx`: aviso acessível distinto de erro/sucesso; ação Reenviar convite na equipe e orientação para Senha > Definir senha. Mantêm as permissões do servidor.
- `web/app/esqueci-senha/actions.ts`: falhas dos adaptadores mantêm a resposta pública uniforme, com diagnóstico operacional fixo. O fallback conserva PKCE e o retorno ao mesmo navegador.
- `web/lib/email.ts`/`site.ts`: permanecem os geradores canônicos do PR. Convite inicial, reenvio e recuperação Brevo usam `linkCriarSenha`; recuperação nativa usa `enderecoRecuperacao`. Todos exigem a origem configurada para os links. O fallback público de `enderecoSite` para conteúdo institucional não gera recuperação. Alertas MEI usam `enviarEmail`, sem mudar seu contrato.
- `web/IMPLANTACAO.md`: pré-condições por ambiente, significado de envio confirmado, retomada de cadastros antigos, senha provisória e gate real de Supabase/e-mail.

## Evidência antes/depois e aceite

A suíte `npm run test:acesso` usa Next, formulários, ações, SDK Supabase, cookies, middleware e rotas de confirmação/redefinição originais. Auth/PostgREST/Brevo são simuladores HTTP locais; persistência PGlite com DDL original de organizações/perfis e chaves estrangeiras. A página fiscal após login é substituída na cópia descartável por confirmação via `contexto()` real. Nenhum `.env`, credencial real ou serviço externo é usado. Isso não é PostgreSQL/PostgREST/GoTrue nativo nem prova de entrega SMTP.

**Antes:** a contraprova no SHA `95d2e9b`, com a mesma suíte, falhou no primeiro cenário: esperado zero novos cadastros; observado +1 escritório, +1 usuário e +1 perfil sem origem e sem senha conhecida. O teste focal anterior e os 161 testes já existentes passavam, demonstrando a lacuna de jornada.

**Depois:** as 12 jornadas foram aprovadas. Os cadastros sem origem e sem senha não alteram as contagens;
com senha provisória é possível entrar; os envios aceitos levam à definição da senha e à entrada;
falhas após a persistência mostram aviso e têm retomada por reenvio ou definição de senha.

| Critério | Situação e resultado observado |
|---|---|
| RV4-B04-01 / Q01: pré-condições | Corrigido no recorte. Escritório/gestor e colaborador sem origem e sem senha não persistem. Sem Brevo também é exigida senha provisória. |
| Cadastro válido | Corrigido no recorte. Escritório/gestor e colaborador completam convite, confirmação, senha e entrada. Colaborador fica no escritório do gestor. |
| Falha transitória e retomada | Corrigido no recorte. Recusa HTTP 502 e falha do gerador preservam cadastro, não afirmam envio e não exibem o marcador privado fictício. Reenvio não altera contagens; senha provisória também libera a entrada. Cadastro anterior é retomado sem recriação. |
| Persistência/compensação | Regressão preservada. Falha simulada de perfil desfaz login e escritório; não envia convite. Não se comprova atomicidade distribuída ou falha da própria compensação. |
| Controles de acesso | Preservados no recorte. Colaborador não abre Equipe; gestor adulterando o ID do reenvio para outro escritório recebe recusa e nenhum e-mail é enviado. Não substitui auditoria de RLS nativa. |
| Recuperação Brevo | Corrigido/validado localmente. Pedido → link na origem HTTPS configurada → confirmação → senha nova → entrada. Link consumido é recusado. Conta inexistente, falha e limite mantêm resposta pública uniforme; limite existente impede novo envio. |
| Recuperação nativa | Validado localmente com SDK real e Auth HTTP simulado. Pedido PKCE → confirmação no mesmo navegador → senha nova → entrada. Outro navegador é recusado. Erro nativo preserva resposta pública uniforme. |
| Interface | Aviso e próximo passo visíveis; tela de convite pendente inspecionada em 390 px, sem rolagem horizontal. Significado de Ativo explicado na equipe. |
| SEC-FIND-006 | Candidato corrigido no código do recorte; a configuração real por ambiente continua pendente de verificação operacional. |
| SEC-FIND-014 | Parcial: envio/geração de convite e falhas da recuperação tratadas sem diagnóstico bruto. Demais componentes não tratados. |
| Q02–Q08 / aceite transversal | Não tratados integralmente; B04 transversal permanece bloqueado e exige evidência própria/revisão independente no novo HEAD. |
| Fontes ausentes | Parcial, conforme autorização do PO neste chat; íntegra documental permanece pendente. |

Comandos na pasta `web`, em Node 24.22.3, Next 15.5.28 e Chromium do sistema:

- `ACESSO_REF=95d2e9be73c0aa1064bc05c40c048130f884a582 npm run test:acesso`: falha esperada na contraprova do primeiro cenário, +1 escritório/login/perfil.
- `npm run test:acesso`: **12 jornadas aprovadas**. Artefatos locais: `/tmp/xml-acesso-fvCmJP/resultado.json`, capturas `sem-origem.png`, `convite-pendente.png` e `convite-pendente-celular.png`, mais logs da cópia descartável.
- `node --test tests/*.test.cjs`: **161 aprovados**, zero falhas, sem enfraquecer os testes existentes.
- `npm run test:interface`: **26 verificações aprovadas**, incluindo equipe em três larguras de desktop, rotas em três larguras de celular e dois temas, notificações e consumidores fiscais existentes com dados fictícios.
- `npm run typecheck` e `npm run build`: aprovados; build com origem e configuração Supabase sintéticas, sem serviço real. `git diff --check` aprovado.

Autorrevisão: revisados produtores e consumidores, estados de erro/sucesso, origem única, envio com prazo limitado,
retomada, permissões e compatibilidade. Nenhuma mudança de esquema, RLS, contratos fiscais ou política de sessão.
Não foi repetida uma auditoria transversal. A revisão independente do novo SHA e o aceite humano continuam pendentes.

## Limites e condições de integração

- Configuração real de origem, allowlist/retorno Supabase e provedores de e-mail é gate operacional separado, antes da integração aprovada.
- Q01 é comprovado apenas no recorte de cadastro/convite/recuperação. Expiração/revogação integral de sessão e demais controles precisam de evidências próprias.
- SEC-FIND-014 permanece parcial: outros diagnósticos, logs, caminhos fiscais e retornos de persistência anteriores não foram reescritos. Não há declaração de conformidade integral, incidente ou vazamento comprovado.
- Q02–Q08 transversais, permissões reais, RLS nativa, credenciais do robô, contratos fiscais e prontidão integrada não são encerrados por esta entrega.
- Não foi alterado outro PR, contrato B01/STATE ou esquema de produção. Nenhum merge, comentário ou implantação de produção. Novo HEAD exige revisão independente.
- Eventual rollback é de código, sem migração; deve preservar os cadastros já feitos e prever ativação por senha provisória. A compensação de criação continua sendo a implementação existente, sem garantia de transação distribuída.

---

# Acompanhamento da Review v5 (10/12/2026)

Registro adicional; o relatório da rodada anterior fica como está. **Candidato funcional deste acompanhamento:
`997c8b4`** (commits `1182b45`, `9acb2c1`, `23d77eb` e `997c8b4`, em cima de `7efa386`, base `homologacao@841da517`). Os commits
seguintes alteram só documentação (ver "Equivalência"). Esta seção não aprova nada: depende da revisão independente.

## Decisões do PO nesta rodada (10/12)

| Decisão | Classificação (Master Spec §7) | Onde está aplicada |
|---|---|---|
| O reenvio de convite é **só do gestor**, para colaboradores do próprio escritório cujo link venceu | CONFIRMADO pelo PO (chat, 10/12) | `reenviarConvite`, botão em Equipe, matriz RV5-03 |
| Quem já criou a senha não recebe reenvio: o gestor troca em **Equipe > Senha** ou a pessoa usa **Esqueci minha senha** | CONFIRMADO pelo PO | mensagem "já entrou", teste "quem já entrou não recebe novo convite" |
| Sem prova do limite (controle fora do ar), o reenvio **fica bloqueado**; **Esqueci minha senha** segue liberado até 2 pedidos e, atingido o limite, a tela recomenda **entrar em contato com o administrador do portal** | CONFIRMADO pelo PO | `consultarLimite()` no reenvio; `esqueci-senha/actions.ts` (mensagem `LIMITE`) |
| Cota de **2 por e-mail a cada 15 min**, compartilhada com "Esqueci minha senha" | CONFIRMADO pelo PO ("pode continuar com 2") | `REGRAS` em `lib/freio.ts` (sem alteração de banco) |
| Fontes de contexto ausentes serão fornecidas pelo JaozinDoTI | CONFIRMADO pelo PO | F00, Master Spec e B04-security chegaram (ver CTX); STATE e demais seguem pendentes |

## Gate de contexto (CTX)

| Fonte | Local e versão | Cobertura | Decisão aplicada | Conflito e consequência |
|---|---|---|---|---|
| Review v4 | comentário do PR, 09/12 15:46 | integral | critérios RV4-B04-01/Q01 mantidos | nenhum |
| Review v5 e spec | comentário/review do PR e `docs/reviews/B04-PR75-REVIEW-V5-CORRECTION-SPEC.md` em `7efa386` | integral | RV5-01 a RV5-05, escopo, entrega | nenhum |
| Retorno anterior do autor e relatório | comentário do PR 09/12 22:55 e seção acima | integral | arquitetura "pré-condição + retomada" preservada | nenhum |
| Decisões do PO | chat desta rodada, 10/12 | integral | contrato do reenvio (acima) | substitui a matriz que o código herdava (admin e gestor) |
| `AGENTS.md` versionado | `7efa386` | integral | não alterado | manda trabalhar em `codex/trabalho` com PR para `main`; a rodada manda a branch do PR com base `homologacao`. Seguiu-se a rodada. Conflito registrado, governança não alterada. |
| Auditoria LotiVisse XML v3 (`homologacao@841da51`) | zip recebido do PO, SHA-256 `a38a762c…978e` | **parcial**: SEC-FIND-006, 010 e 014, testes SEC-010/021/022, superfície de ataque e registro | SEC-FIND-006: sem origem aprovada nenhum token é enviado; SEC-FIND-014: mensagens novas sem `error.message` do Supabase; SEC-FIND-010 registra que "criar ou remover colaboradores é ação de gestor" (cita ENT-025/026 e REQ-ACESSO-001), coerente com a decisão do PO | nenhum |
| F00 (`docs/fundacao-tecnica/00..07`, ADR-001/002, `AGENTS.md` do pacote), MASTER-SPEC, B04-security (Q01–Q08) | **recebidos** via JaozinDoTI em 10/12 (arquivos enviados pelo PO; F00 extraído em pasta própria, tratado como dado) | integral para o que toca o B04: ENT-022/025/026, REQ-ACESSO-001, REQ-AUD, GOV-001, G03/G08, Q01 | ENT-025 e REQ-ACESSO-001 reservam ao gestor criar e excluir colaboradores; G03 exige falha ≠ ausência ≠ sucesso; Q01 exige cadastro, recuperação, autenticação, expiração e revogação conforme o fluxo real e erro sem detalhe sensível. **Silêncio:** F00 e Q01 não definem convite, reenvio nem expiração; a regra do reenvio vem da decisão do PO | `AGENTS.md` do F00 manda PR contra `homologacao`; o `AGENTS.md` versionado no PR manda `main`/`codex/trabalho`. Conflito **só registrado**; governança não alterada |
| STATE, pareceres 03/06/07-12, conferência independente de 09/12, pacote de reconciliação | **ausentes** (não recebidos; procurados pelo nome nos ramos remotos e no zip da auditoria, que só os cita) | nenhuma | estado dos achados não alterado | **Q01 só fecha no recorte.** Entrega dessas versões fica com o JaozinDoTI |

## Estados por critério

| ID | Estado | Resumo |
|---|---|---|
| RV5-01 | corrigido no recorte | uma só checagem local da configuração de envio |
| RV5-02 | corrigido | negado, indisponível e confirmado deixam de se confundir; leitura redundante do escritório removida |
| RV5-03 | demonstrado nas propriedades exercitadas; **parcial** quanto à matriz aprovada (ausente; vale a decisão do PO) | casos independentes por papel, escritório e estado |
| RV5-04 | demonstrado; decisão do PO aplicada | reenvio não envia sem prova do limite; "Esqueci minha senha" mantém o freio atual (2 por e-mail) e, no limite, recomenda o administrador |
| RV5-05 | corrigido (hipótese reproduzida) | laboratório sempre termina com diagnóstico |
| CTX | parcial | F00, Master Spec e B04-security recebidos; STATE e pareceres seguem ausentes |
| REG | demonstrado na versão executada | 162 testes Node, 26 de interface, 14 jornadas E2E, build |
| EXT | gate separado, **não executado** | origem real, Supabase, remetente, entrega |
| SEC | sem fechamento transversal | SEC-FIND-006 candidato; SEC-FIND-014 parcial; Q01 no recorte |

## RV5-01 — pré-condição e configuração consumida

- **Causa:** `emailConfigurado()` testava se as variáveis existiam; `enviarEmail()` limpava aspas e espaços depois. Chave `""`, `" "` ou remetente sem `@` passavam no cadastro e falhavam no envio.
- **Implementação:** `lib/email.ts`: `limpar()`, `chave()`, `emailConfigurado()` e `problemaEnvio()` (ausente, chave inválida, remetente inválido; sem chamada externa). `actions.ts`: `conferirConvite()` usa `problemaEnvio()`; a checagem duplicada em `conferir()` foi removida. `enviarEmail()` usa a mesma função. Consumidores verificados: cadastro (`equipe/actions.ts`), recuperação (`esqueci-senha/actions.ts`, que escolhe Brevo ou fallback por `emailConfigurado()`) e alertas MEI (`lib/alertas-mei.ts`, que só usa `emailConfigurado()` e `enviarEmail()`; sem mudança de contrato).
- **Alternativas:** validar chamando a Brevo a cada cadastro (descartada: o contrato proíbe chamada externa); duplicar a normalização em `actions.ts` (descartada: foi a causa).
- **Antes (`93314c3`, mesmo E2E):** chave `""`, sem senha provisória: cadastro gravado e tela dizendo "Convite enviado". **Depois:** nada gravado (organizações, usuários e perfis idênticos) e nenhum e-mail, para escritório/gestor e para colaborador, com chave vazia e com remetente inválido.
- **Efeito colateral aceito:** com chave vazia a recuperação pública passa a usar o mecanismo nativo, em vez de falhar em silêncio na Brevo.
- **Limite:** chave bem formada porém errada (por exemplo, a chave SMTP) só a Brevo recusa, no envio (HTTP 401, com orientação); fica no caminho "falha depois de gravar" com reenvio.

## RV5-02 — reenvio atribuía falha técnica a suspensão

- **Causa:** `reenviarConvite` lia o escritório sem olhar o erro; erro e ausência de linha tinham o mesmo destino ("Libere o escritório"). Durante a rodada isso foi reproduzido com um administrador como alvo (`org_id` nulo → `id=eq.null` → falha → "Libere o escritório"). O `alvoPermitido` também escondia erro de leitura do perfil atrás de "não pode".
- **Implementação:** `consultarAlvo(id, soGestor)` devolve `alvo`, `negado` ou `indisponivel`; `alvoPermitido()` virou invólucro com o **mesmo** resultado de antes, então `alternarAcesso`, `trocarSenha` e `excluirPessoa` não mudam. No reenvio: papel sem permissão é recusado antes de consultar; acesso inativo → "Reative…"; pessoa que já entrou → mensagem própria; erro de leitura do cadastro ou do acesso → "Não consegui consultar… nada foi enviado". Pessoa inexistente e pessoa de outro escritório recebem a mesma resposta ("não pode"), sem revelar cadastro. Logs sem e-mail.
- **Escritório suspenso:** a leitura extra do escritório **foi removida**. O escritório vem do `contexto()` da sessão, que lê o escritório a cada chamada e encerra o acesso se estiver suspenso; como o alvo é sempre do mesmo escritório de quem pede, a segunda leitura era redundante e era justamente a que confundia falha com suspensão. Prova: com o escritório suspenso, a chamada do gestor não envia nada.
- **"Já entrou":** vem de `auth.users.last_sign_in_at` (`auth.admin.getUserById`), sem estado novo no banco. Quem abriu o link de convite e não terminou de criar a senha também conta como "entrou"; a mensagem orienta **Senha** ou **Esqueci minha senha**.
- **Antes (código de `4d4035e`, E2E novo):** o código anterior reenviava o convite a quem já tinha entrado (o cenário "quem já entrou não recebe novo convite" falha). Antes (`1182b45`): administrador → administrador: "Libere o escritório antes de reenviar o convite." com `invalid input syntax for type uuid: "null"` no simulador. **Depois:** o administrador não vê nem executa o reenvio, e as falhas de leitura têm mensagem própria.

## RV5-03 — matriz de autorização com condições isoladas

Teste "Reenvio de convite: só gestor, só colaborador do próprio escritório que ainda não entrou…" (`tests/acesso.browser.cjs`). A chamada real da ação é capturada do clique do gestor e repetida com cada sessão, trocando só o alvo. Pessoas fictícias de apoio são gravadas direto no banco simulado. Caso base: gestora A → colaborador do escritório A que nunca entrou.

| Condição variada em relação ao caso base | Ator → alvo | Esperado = observado |
|---|---|---|
| nenhuma (caso base, pela tela e repetido após falhas) | gestora A → usuário A2 | enviado |
| estado do alvo: já entrou | gestora A → colaborador A | "já entrou", 0 e-mails |
| escritório do alvo | gestora A → usuário B | negado |
| escritório do alvo e papel de gestor | gestora A → gestora B (outro escritório) | negado |
| papel do alvo | gestora A → gestor A2 | negado |
| alvo administrador | gestora A → admin | negado |
| para si mesma | gestora A → gestora A | negado |
| acesso do alvo | gestora A → pessoa inativa | "Reative…" |
| ausência | gestora A → id inexistente | mesma resposta de "não pode" |
| papel de quem pede: administrador | admin → usuário A2 (o mesmo alvo do caso base) | negado, e o botão nem aparece |
| papel de quem pede: colaborador | colaborador A → usuário A2 | negado |
| sem sessão | anônimo → usuário A2 | 0 e-mails |
| escritório suspenso | gestora A (escritório A suspenso) → usuário A2 | 0 e-mails |

Ao final: organizações, usuários e perfis idênticos ao início e **nenhuma senha alterada**. A verificação anterior ("gestor reenvia para outro escritório") passou a ser **um caso da matriz** (gestora A → gestora B). O teste que a fazia adulterando o `input[name=id]` no navegador foi **retirado**: a adulteração concorria com a hidratação do React e falhou intermitentemente (1 em ~5 rodadas), sem relação com o código testado; a repetição da chamada real da ação com o id trocado cobre o mesmo risco de forma determinística. No fluxo completo, quem recebeu o convite reenviado entra, e um segundo reenvio é recusado ("já entrou").

- **Limite:** a matriz aprovada pelo PO não foi recuperada; vale a decisão do PO de 10/12. Simulador, não RLS nativa.

## RV5-04 — dependência do freio na retomada

- **Caracterização (lida e executada):** o freio devolvia "pode seguir" quando a consulta falhava e ignorava erro de gravação da tentativa; era uma decisão deliberada para login e "Esqueci minha senha" (a tabela pode não existir). Reutilizado sem mudança, o reenvio **enviaria sem limite** com o controle fora do ar, e a tentativa não ficaria registrada.
- **Decisão:** `lib/freio.ts` ganhou `consultarLimite()` (`livre`, `excedido`, `indisponivel`) e `registrarTentativa()` passou a informar se gravou. `dentroDoLimite()` mantém o resultado de antes, então login e "Esqueci minha senha" não mudam. Só o reenvio exige prova: sem ela, **nada é enviado** e a tela orienta tentar de novo ou usar senha provisória. Limites e tabela inalterados.
- **Decisão do PO (10/12):** o limite é importante; se em duas tentativas não chega, o problema é externo e temporário. O reenvio **permanece bloqueado** sem prova do limite e o **"Esqueci minha senha" segue liberado até duas vezes**; ao atingir o limite, a tela mostra: "Você atingiu o limite de pedidos de link por enquanto. Confira a caixa de spam e aguarde 15 minutos. Se o link não chegou, entre em contato com o administrador do portal." É uma mudança de **mensagem pública** (antes a resposta uniforme de sucesso). Ela não revela se existe conta: o limite conta qualquer e-mail digitado antes de consultar cadastro, e o teste confirma a **mesma** mensagem para e-mail real e inexistente.
- **Evidência:** leitura do controle falhando, gravação da tentativa falhando, retomada após a recuperação (envia), e limite excedido no novo caminho ("Aguarde 15 minutos"), todos com contagem de e-mails. Antes: comportamento derivado da leitura do código, **não executado**.
- **Dependências que ficam fora:** o reenvio divide a cota do "Esqueci minha senha" (2 por e-mail e 10 por IP a cada 15 min). Mudar só o número é alteração de código (`REGRAS` em `lib/freio.ts`), sem SQL. Uma cota própria do reenvio também dispensa SQL se usar outra chave dentro do tipo `senha`; um tipo novo exigiria alterar o `check` de `xml_tentativas.tipo`. Não há prova de qualidade do contador por IP atrás do proxy da Vercel; isso é escopo da segurança geral (SEC-FIND-014 e Q02–Q08).

## RV5-05 — reprodutibilidade do laboratório

- **Hipótese reproduzida, não só lida:** com `ACESSO_FALHA_INFRA=next-encerra` (Next sai na partida) o laboratório imprimiu o erro e **não terminou**: `timeout 120` matou o comando (código 124). Causa: `parar()` esperava o evento `exit` de um processo que já tinha saído.
- **Correção (`tests/acesso.browser.cjs`):** `parar()` trata processo encerrado, `SIGTERM` com prazo de 10 s e depois `SIGKILL` no grupo; sondagem de prontidão com prazo por requisição; diagnóstico com o fim do log do Next; `limpar()` com prazo de 15 s por etapa; prazo total de 15 min (`ACESSO_PRAZO_MS`); sinais `SIGINT`/`SIGTERM`; cópia descartável e chave de teste apagadas em sucesso e falha (só o link de `node_modules`, nunca o conteúdo). `acesso-servidor.cjs` fecha conexões abertas ao encerrar.
- **Observado depois:** `next-encerra` → código 1 com motivo e log; `next-mudo` (ignora `SIGTERM`) → código 1 após forçar o encerramento; prazo total de 9 s → código 1 com diagnóstico; execução normal → código 0, 14 jornadas. Sem processos do teste remanescentes; `node_modules` do repositório intacto.
- **Ambiente suportado:** Linux, Node 22.23.5, Chromium e OpenSSL (executado). macOS esperado e não testado; Windows não suportado. Artefatos em `/tmp/xml-acesso-*`: `resultado.json`, logs do Next e capturas, só com dados fictícios.

## Validação do candidato funcional `997c8b4`

Ambiente: Linux, Node 22.23.5, Next 15.5.28, Chromium do sistema; Auth, PostgREST e Brevo **simulados** por HTTP; persistência PGlite com o DDL original de organizações e perfis. Nenhuma conta, credencial ou serviço real.

| Comando (em `web/`) | Resultado |
|---|---|
| `npm run typecheck` | PASS |
| `node --test tests/*.test.cjs` | PASS, 162 de 162 |
| `npm run build` (ambiente sintético) | PASS |
| `npm run test:acesso` | PASS, 14 jornadas (eram 12), **6 execuções seguidas** com saída 0 depois da troca do teste instável |
| `npm run test:interface` | PASS, 26 verificações |
| `git diff --check` | PASS |
| Contraprovas | `ACESSO_REF=93314c3` falha no cenário de chave vazia; `ACESSO_REF=4d4035e` falha no cenário "quem já entrou não recebe novo convite"; laboratório antigo trava (código 124) |

Não executado: PostgreSQL, PostgREST ou GoTrue nativos, RLS implantada, SMTP e entrega real, **valor real de `last_sign_in_at` no GoTrue** (o simulador o imita), configuração de origem e Redirect URLs por ambiente (gate EXT).

## Equivalência e escopo

Depois de `997c8b4` só mudam arquivos `.md` (este relatório, `web/IMPLANTACAO.md` e `web/tests/INTERFACE.md`); `git diff --stat 997c8b4..HEAD` deve listar apenas eles. Sem merge, sem implantação, sem alterar B01/STATE nem outros PRs. Q02–Q08, política de sessão e RLS seguem com aceite próprio. O estado de nenhum achado foi alterado por este registro.

## Riscos residuais e perguntas ao PO

Decididas pelo PO em 10/12 e já aplicadas: política com o controle de limite fora do ar e cota do reenvio (mantida em 2).

1. **Fontes ausentes** (CTX): STATE, pareceres 03/06/07-12, conferência independente de 09/12 e pacote de reconciliação. Dono: JaozinDoTI.
2. **Mensagem de limite em "Esqueci minha senha"** é nova e pública; fica registrada aqui para o aceite do PO (texto acima).
3. Falha da compensação de cadastro (usuário ou escritório órfão se o desfazer também falhar) segue **não tratada**, como pré-existente.
4. `contexto()` (sessão, compartilhado por todo o painel) trata falha de leitura do escritório como escritório suspenso e encerra a sessão. É pré-existente, fora do recorte, e não foi alterado.
5. O contador por IP atrás do proxy da Vercel não foi provado (SEC-FIND-014 e Q02–Q08).
