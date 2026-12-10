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
`9acb2c1`** (commits `1182b45` e `9acb2c1`, em cima de `7efa386`, base `homologacao@841da517`). O commit seguinte
altera só documentação (ver "Equivalência"). Esta seção não aprova nada: depende da revisão independente.

## Gate de contexto (CTX)

| Fonte | Local e versão | Cobertura | Decisão aplicada | Conflito e consequência |
|---|---|---|---|---|
| Review v4 | comentário do PR, 09/12 15:46 | integral | critérios RV4-B04-01/Q01 mantidos | nenhum |
| Review v5 e spec | comentário/review do PR e `docs/reviews/B04-PR75-REVIEW-V5-CORRECTION-SPEC.md` em `7efa386` | integral | RV5-01 a RV5-05, escopo, entrega | nenhum |
| Retorno anterior do autor e relatório | comentário do PR 09/12 22:55 e seção acima | integral | arquitetura "pré-condição + retomada" preservada | nenhum |
| `AGENTS.md` versionado | `7efa386` | integral | não alterado | manda trabalhar em `codex/trabalho` com PR para `main`; a rodada manda a branch do PR com base `homologacao`. Seguiu-se a rodada. Conflito registrado, governança não alterada. |
| Auditoria LotiVisse XML v3 (`homologacao@841da51`) | zip recebido do PO, SHA-256 `a38a762c…978e` | **parcial**: lidos SEC-FIND-006 e 014, testes SEC-010/021/022, superfície de ataque e registro de vulnerabilidades | SEC-FIND-006: sem origem aprovada nenhum token é enviado; SEC-FIND-014: mensagens novas sem `error.message` do Supabase | nenhum |
| F00 (resumo, entrevista, requisitos, plano, handoff, ADRs), MASTER-SPEC, STATE, B04-security (Q01–Q08), pareceres 03/06/07-12, conferência independente de 09/12, pacote de reconciliação | **ausentes**: procurados pelo nome nos 24 ramos remotos, sem resultado | nenhuma | contrato de reenvio deduzido do código existente | **Q01 só fecha no recorte.** A matriz de autorização aprovada pelo PO (RV5-03) não pôde ser confrontada; ver pergunta ao PO. Acesso às versões sanitizadas fica pedido ao PO e a João. |

## Estados por critério

| ID | Estado | Resumo |
|---|---|---|
| RV5-01 | corrigido no recorte | uma só checagem local da configuração de envio |
| RV5-02 | corrigido | negado, indisponível e confirmado deixam de se confundir |
| RV5-03 | demonstrado nas propriedades exercitadas; **parcial** quanto à matriz aprovada (ausente) | casos independentes por papel, escritório e estado |
| RV5-04 | demonstrado, com decisão proporcional | reenvio não envia sem prova do limite; freio geral não alterado |
| RV5-05 | corrigido (hipótese reproduzida) | laboratório sempre termina com diagnóstico |
| CTX | parcial | fontes ausentes listadas acima |
| REG | demonstrado na versão executada | 162 testes Node, 26 de interface, 15 jornadas E2E, build |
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

- **Causa:** `reenviarConvite` lia o escritório sem olhar o erro. Para administrador (`org_id` nulo) a consulta virava `id=eq.null`, falhava e a tela dizia "Libere o escritório". Erro ou ausência de linha tinham o mesmo destino. O `alvoPermitido` também escondia erro de leitura do perfil atrás de "não pode".
- **Implementação:** `consultarAlvo()` devolve `alvo`, `negado` ou `indisponivel`; `alvoPermitido()` virou invólucro com o **mesmo** resultado de antes, então `alternarAcesso`, `trocarSenha` e `excluirPessoa` não mudam. Papel sem permissão é recusado antes de consultar. No reenvio: perfil inativo → "Reative…"; administrador não tem escritório e não passa pela checagem; escritório lido com `ativo=false` → "Libere o escritório"; erro de leitura → "Não consegui consultar… nada foi enviado"; escritório não encontrado → orientação de suporte. Pessoa inexistente e pessoa de outro escritório recebem a mesma resposta ("não pode"), sem revelar cadastro. Logs sem e-mail, só contexto.
- **Antes (código de `1182b45`, E2E novo):** administrador → outro administrador: "Libere o escritório antes de reenviar o convite." e, no simulador, `invalid input syntax for type uuid: "null"`. **Depois:** convite enviado ao administrador; suspensão só aparece para escritório realmente inativo.

## RV5-03 — matriz de autorização com condições isoladas

Teste "Reenvio de convite: autorização, estado e falhas…" (`tests/acesso.browser.cjs`). A chamada real da ação é capturada do clique do administrador e repetida com cada sessão, trocando só o alvo. Pessoas fictícias de apoio são gravadas direto no banco simulado.

| Condição variada | Ator → alvo | Esperado = observado |
|---|---|---|
| administrador, qualquer escritório | admin → colaborador A; admin → gestora B | enviado |
| administrador sem escritório | admin → outro admin | enviado |
| gestor, alvo permitido | gestora A → usuário A2 | enviado |
| só o escritório do alvo muda | gestora A → usuário B | negado, 0 e-mails |
| só o papel do alvo muda | gestora A → gestor A2 | negado |
| alvo administrador | gestora A → admin | negado |
| para si mesma | gestora A → gestora A | negado |
| só o papel de quem pede muda | colaborador A → usuário A2 (o mesmo alvo que o gestor pode) | negado |
| sem sessão | anônimo → usuário A2 | 0 e-mails |
| estado: acesso inativo | admin → inativo | "Reative…" |
| estado: escritório suspenso | admin → pessoa do escritório suspenso | "Libere o escritório" |
| ausência | admin → id inexistente | mesma resposta de "não pode" |

Ao final: organizações, usuários e perfis idênticos ao início e **nenhuma senha alterada**. A matriz anterior ("gestor adulterando o id para outro escritório") continua e agora é só um dos casos.

- **Limite:** a matriz esperada vem do código existente (admin: qualquer pessoa; gestor: só `usuario` do próprio escritório; colaborador: ninguém). A matriz aprovada pelo PO não foi recuperada; o contrato de reenvio fica **pendente de confirmação** (pergunta 1). Simulador, não RLS nativa.

## RV5-04 — dependência do freio na retomada

- **Caracterização (lida e executada):** o freio devolvia "pode seguir" quando a consulta falhava e ignorava erro de gravação da tentativa; era uma decisão deliberada para login e "Esqueci minha senha" (a tabela pode não existir). Reutilizado sem mudança, o reenvio **enviaria sem limite** com o controle fora do ar, e a tentativa não ficaria registrada.
- **Decisão:** `lib/freio.ts` ganhou `consultarLimite()` (`livre`, `excedido`, `indisponivel`) e `registrarTentativa()` passou a informar se gravou. `dentroDoLimite()` mantém o resultado de antes, então login e "Esqueci minha senha" não mudam. Só o reenvio exige prova: sem ela, **nada é enviado** e a tela orienta tentar de novo ou usar senha provisória. Limites e tabela inalterados.
- **Evidência:** leitura do controle falhando, gravação da tentativa falhando, retomada após a recuperação (envia), e limite excedido no novo caminho ("Aguarde 15 minutos"), todos com contagem de e-mails. Antes: comportamento derivado da leitura do código, **não executado**.
- **Dependências que ficam fora:** o reenvio divide a cota do "Esqueci minha senha" (2 por e-mail e 10 por IP a cada 15 min), porque `xml_tentativas.tipo` só aceita `login` e `senha`; balde próprio exigiria migração (pergunta 3). Não há prova de qualidade do contador por IP atrás do proxy da Vercel; isso é escopo da segurança geral (SEC-FIND-014 e pendências Q02–Q08).

## RV5-05 — reprodutibilidade do laboratório

- **Hipótese reproduzida, não só lida:** com `ACESSO_FALHA_INFRA=next-encerra` (Next sai na partida) o laboratório imprimiu o erro e **não terminou**: `timeout 120` matou o comando (código 124). Causa: `parar()` esperava o evento `exit` de um processo que já tinha saído.
- **Correção (`tests/acesso.browser.cjs`):** `parar()` trata processo encerrado, `SIGTERM` com prazo de 10 s e depois `SIGKILL` no grupo; sondagem de prontidão com prazo por requisição; diagnóstico com o fim do log do Next; `limpar()` com prazo de 15 s por etapa; prazo total de 15 min (`ACESSO_PRAZO_MS`); sinais `SIGINT`/`SIGTERM`; cópia descartável e chave de teste apagadas em sucesso e falha (só o link de `node_modules`, nunca o conteúdo). `acesso-servidor.cjs` fecha conexões abertas ao encerrar.
- **Observado depois:** `next-encerra` → código 1 com motivo e log; `next-mudo` (ignora `SIGTERM`) → código 1 após forçar o encerramento; prazo total de 9 s → código 1 com diagnóstico; execução normal → código 0, 15 jornadas. Sem processos do teste remanescentes; `node_modules` do repositório intacto.
- **Ambiente suportado:** Linux, Node 22.23.5, Chromium e OpenSSL (executado). macOS esperado e não testado; Windows não suportado. Artefatos em `/tmp/xml-acesso-*`: `resultado.json`, logs do Next e capturas, só com dados fictícios.

## Validação do candidato funcional `9acb2c1`

Ambiente: Linux, Node 22.23.5, Next 15.5.28, Chromium do sistema; Auth, PostgREST e Brevo **simulados** por HTTP; persistência PGlite com o DDL original de organizações e perfis. Nenhuma conta, credencial ou serviço real.

| Comando (em `web/`) | Resultado |
|---|---|
| `npm run typecheck` | PASS |
| `node --test tests/*.test.cjs` | PASS, 162 de 162 |
| `npm run build` (ambiente sintético) | PASS |
| `npm run test:acesso` | PASS, 15 jornadas (eram 12) |
| `npm run test:interface` | PASS, 26 verificações |
| `git diff --check` | PASS |
| Contraprovas | `ACESSO_REF=93314c3` falha no cenário de chave vazia; código de `1182b45` falha na matriz (administrador → administrador); laboratório antigo trava (código 124) |

Não executado: PostgreSQL, PostgREST ou GoTrue nativos, RLS implantada, SMTP e entrega real, configuração de origem e Redirect URLs por ambiente (gate EXT).

## Equivalência e escopo

Depois de `9acb2c1` só mudam arquivos `.md` (este relatório e `web/tests/INTERFACE.md`); `git diff --stat 9acb2c1..HEAD` deve listar apenas eles. Sem merge, sem implantação, sem alterar B01/STATE nem outros PRs. Q02–Q08, política de sessão e RLS seguem com aceite próprio. O estado de nenhum achado foi alterado por este registro.

## Riscos residuais e perguntas ao PO

1. **Contrato do reenvio** (matriz acima, herdada do código): admin em qualquer pessoa, inclusive outro admin; gestor só em colaboradores do próprio escritório; colaborador em ninguém. Confirmar.
2. **Controle de limite fora do ar:** o reenvio bloqueia, enquanto login e "Esqueci minha senha" seguem liberados. Confirmar a diferença.
3. **Cota compartilhada:** um reenvio consome um dos 2 pedidos da pessoa, e ela pode ficar sem poder pedir a própria recuperação por 15 min. Aceitar, ou autorizar migração do `check` de `xml_tentativas.tipo` para balde próprio?
4. **Reenvio a quem já criou senha:** hoje permitido (gera link de recuperação, não altera a senha). Manter?
5. **Fontes ausentes** (CTX): enviar as versões sanitizadas de F00, MASTER-SPEC, STATE e B04-security. Dono: PO e João.
6. Falha da compensação de cadastro (usuário ou escritório órfão se o desfazer também falhar) segue **não tratada**, como pré-existente.
