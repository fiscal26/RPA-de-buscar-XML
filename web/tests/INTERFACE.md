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

Os cenários atravessam criação de escritório/gestor e colaborador, configuração ausente, senha provisória,
falha e retomada de convite sem duplicar cadastros, falha de perfil com compensação, permissão do reenvio
entre escritórios e recuperação até nova entrada pelos mecanismos Brevo e Supabase/PKCE.
Resultados, logs e capturas ficam no diretório `/tmp/xml-acesso-*` informado ao terminar.
Para a contraprova da versão original do PR, use
`ACESSO_REF=95d2e9be73c0aa1064bc05c40c048130f884a582 npm run test:acesso`;
o primeiro cenário deve falhar por persistir o cadastro sem origem e sem senha conhecida.
