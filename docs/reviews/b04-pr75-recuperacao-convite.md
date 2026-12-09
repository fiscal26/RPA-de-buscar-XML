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
