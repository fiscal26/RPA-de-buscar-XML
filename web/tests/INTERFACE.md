# Verificação da interface

Depois de `npm ci`, execute `npm run test:interface`. A suíte usa o Chromium do sistema (quando existe em `/usr/bin/chromium`) ou o navegador instalado pelo Playwright (`npx playwright install chromium`). É possível indicar outro executável com `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH`.

O teste cria uma cópia temporária do portal, ignora arquivos `.env` e `.vercel`, substitui a sessão apenas nessa cópia e usa empresas fictícias de `fixtures/interface-session.ts.txt`. Gravações externas são recusadas. Os fluxos de cadastro individual e MEI usam um backend fictício em memória, compartilhado apenas na cópia temporária, para exercitar cadastro, agendamento SEFAZ sem planilha, criação de lote, confirmação de seleção e exclusão de CNPJ. O código de autenticação entregue para produção continua sendo o original; não existe modo de demonstração ou acesso sem login no aplicativo.

São exercitados o cadastro individual SEFAZ/NFS-e, a preservação dos campos após erro, o agendamento sem planilha, o fluxo de lote MEI e a persistência de decisões na sessão fictícia, validação e recuperação de erros, seleção por teclado, certificados desativados, prévia NFS-e, busca e paginação, detalhes por toque, tema escuro, acessibilidade automática com axe, recuperação de notificações e alternativa sem Popover/Anchor Positioning.

A suíte não consulta SEFAZ, Portal Nacional nem banco de produção. Os resultados automáticos não substituem uma auditoria manual completa com leitores de tela.

## Cadastro, convite e recuperação

Execute `npm run test:acesso`. Requer Chromium (ou `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH`) e OpenSSL.
A suíte cria uma cópia descartável, sem `.env` ou `.vercel`, e executa o Next em HTTPS local com
certificado fictício confiado somente pelo processo de teste e pelo contexto do navegador.
O preload recusa `fetch` externo e redireciona exclusivamente a API de envio da Brevo ao simulador local.
O navegador também recusa pedidos fora da origem local.

Formulários, server actions, sessão, middleware, confirmação, redefinição, freio e SDK Supabase são os
originais. Auth, PostgREST e Brevo são serviços HTTP **simulados**; a persistência é PGlite com o DDL
original de `organizacoes` e `perfis`, incluindo as chaves estrangeiras. O simulador implementa sessões
e tokens fictícios, uso único e verificação do desafio PKCE. Isso não comprova GoTrue/PostgREST nativos,
RLS implantada, SMTP, entrega à caixa postal ou configuração real. Apenas a página fiscal de destino
`/painel` é substituída, na cópia temporária, por uma confirmação que usa o `contexto()` original.

Os cenários atravessam criação de escritório/gestor e colaborador, configuração ausente ou inválida
(origem, chave e remetente), senha provisória, falha e retomada de convite sem duplicar cadastros, falha
de perfil com compensação e recuperação até nova entrada pelos mecanismos Brevo e Supabase/PKCE.
A matriz do reenvio de convite repete a chamada real da ação com sessões diferentes e varia **uma condição
por vez** em relação ao caso permitido (gestor, mesmo escritório, colaborador, que nunca entrou, acesso ativo):
estado do alvo (já entrou), escritório e papel do alvo, a própria pessoa, acesso inativo, alvo inexistente,
papel de quem pede (administrador e colaborador), sem sessão e escritório suspenso; depois, falha de leitura do
cadastro, do acesso e do controle de limite, com retomada e limite excedido. Cada caso confere a mensagem,
quantos e-mails saíram e, no fim, que nenhum registro foi criado nem senha alterada.
No pedido de "Esqueci minha senha" além do limite (2 por e-mail em 15 minutos), a tela mostra a orientação de falar com o
administrador do portal, e a mensagem é **idêntica** para um e-mail com conta e para um sem conta.

Resultados, logs e capturas ficam em `/tmp/xml-acesso-*`, informado ao terminar. A cópia descartável do portal
e a chave de teste são apagadas ao final, com sucesso ou falha; `node_modules` do repositório nunca é tocado.

**Ambiente suportado:** Linux ou macOS (o encerramento usa grupo de processos POSIX), Node 22 ou superior, OpenSSL e
Chromium. Só Linux com Node 22.23.5 foi executado; macOS é esperado, mas não foi testado, e Windows não é suportado. Prazos: partida do Next 45 s, encerramento 10 s e depois
`SIGKILL`, limpeza 15 s por etapa e prazo total de 15 min (`ACESSO_PRAZO_MS` altera). Em qualquer falha o
comando termina com código diferente de zero e mostra o motivo; falhas de infraestrutura controladas:
`ACESSO_FALHA_INFRA=next-encerra` (Next sai na partida) e `ACESSO_FALHA_INFRA=next-mudo` (Next ignora `SIGTERM`).

Contraprovas: `ACESSO_REF=<sha> npm run test:acesso` restaura do SHA os arquivos do fluxo de equipe, de
recuperação e `lib/email.ts`. Com `95d2e9be73c0aa1064bc05c40c048130f884a582` o primeiro cenário falha (cadastro
sem origem e sem senha conhecida); com `93314c36d398812059574eb4760eee1ad62d08a5`, o cenário de chave vazia.
