# Revisão do redesenho da interface (PR #64)

Branch `codex/redesign-interface`, base `homologacao`. Parecer de JaozinDoTI em `05ed471`
(03/12/2026): dois ajustes antes da aprovação (P2 e P3). Esta rodada resolve os dois e traz a
`homologacao` atual, que já inclui o PR #63.

## Base atualizada

- Merge de `origin/homologacao` (19 commits, inclui o #63 e o #68) sem conflitos.

## P2 — Indicador de empresas com pendências

- **Observado:** uma empresa com pendência em ATF e em NFS-e gerava duas ações e a Visão geral
  dizia "2 empresas exigem intervenção".
- **Causa:** `app/painel/page.tsx` usava `r.acoes.length` (ações) como se fosse número de empresas.
- **Correção:**
  - `resumoPainel` (`web/lib/painel.ts`) devolve também `empresasComAcao`: empresas únicas, pela
    mesma identidade (`empresaChave`) usada nos demais indicadores.
  - O título de Pendências mostra empresas e, quando diferem, ações:
    "1 empresa exige intervenção · 2 pendências".
  - "Empresas em dia → N com pendências" passa a contar empresas.
  - A lista continua com uma linha por ação.
- **Regressão:** `tests/painel.test.cjs`, "empresa com pendência em duas origens conta como uma
  empresa e duas ações". Falha sem a correção e passa com ela.

## P3 — Refatoração dos estilos

O commit `31a1cc1` citado na resposta anterior ficou só na máquina de quem o fez e não existe no
GitHub. A refatoração foi refeita aqui, seguindo o que aquela resposta descreveu e os critérios da
revisão.

- **Visão geral num módulo próprio:** `web/app/painel/visao-geral.module.css`.
  - As regras `.visao-*` saíram de `globals.css`, que caiu de 1341 para 1239 linhas.
  - Classes globais de componentes compartilhados (`tabela-adaptavel`, `botao`, `icone`, `suave`)
    entram com `:global()`.
- **Colunas responsivas sem posição:**
  - Antes: `td:nth-child(2)` e `td:nth-child(3)`.
  - Agora: as células têm `colOrigem` e `colAgendado`. Inserir ou reordenar colunas não desloca
    a regra.
- **Indicadores:**
  - As divisórias vinham de `> div + div`, `:nth-child(odd)` e `:nth-child(n+3)`.
  - Agora vêm do `gap: 1px` da grade sobre o fundo da linha. Valem para 5 colunas e para 2 sem
    regra por posição.
- **Pendências:**
  - Antes: `li:last-child` desenhava a borda inferior.
  - Agora: a borda é da lista, no mesmo lugar.
- **Estrutura interna:**
  - O estado do robô deixou de usar `.visao-robo:has(.online) h2 span`: o rótulo recebe `online`.
  - Os passos usam `.passo`/`.passoSituacao` no lugar de `li > span`.
- **Cartão sem moldura explícito:**
  - Antes: `.cartao:has(> .tabela-painel, > .grade-listagem, > .ranking)`.
  - Agora: classe `cartao-solto`, aplicada onde o conteúdo já tem moldura própria:
    - Agendamentos, Certificados, notas do Monitor e ranking MEI, só quando há dados (a lista
      vazia mantém a moldura padrão);
    - a grade do detalhe do agendamento, sempre.
- **Cascata preservada:** a regra antiga `.visao-execucoes tbody th[scope="row"] { padding: 0.72rem
  0.85rem }` nunca era aplicada. Ela vinha antes de `.tabela-adaptavel tbody th[scope="row"]`, de
  mesma especificidade. No módulo, carregado depois, passaria a valer e reduziria a linha de 57 para
  48 px. Foi retirada, e o visual continua o mesmo.
- **Testes de interface:**
  - Os seletores `.visao-taxa` e `.visao-configuracao` foram trocados por localizadores semânticos.
  - Nova verificação a 390 px: a célula Origem fica sem rótulo e Agendado em ocupa a linha,
    localizadas pelo rótulo da coluna e não pela posição.

### Comparação antes/depois

Estilo calculado de cada elemento visível de `main` (posição, tamanho, `::before`, grade, cores,
bordas, espaçamentos, fonte). Cobriu:

- 6 telas: Visão geral, Agendamentos, detalhe do agendamento, Certificados, MEI e Monitor;
- 3 larguras: 1440, 390 e 320 px;
- 2 temas: escuro e claro;
- 36 combinações, com os dados fictícios do teste de interface.

As diferenças restantes são todas esperadas:

- divisórias dos indicadores via `gap`, com variação de menos de 1 px na largura das colunas;
- borda das pendências na lista, no mesmo lugar;
- relógio;
- um tom de fundo num campo de Certificados, capturado no meio de uma transição.

As telas com `cartao-solto` ficaram idênticas.

## Validação (Linux, Chromium 1243)

```bash
cd web
npm run typecheck                 # ok
node --test tests/*.test.cjs      # 123/123
npm run build                     # ok
PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH=/opt/pw-browsers/chromium npm run test:interface   # 16/16 (cinco larguras, inclusive 390 px)
```

## Integração com o #67 (NFC-e)

- O #67 altera `layout.tsx`, `MenuLateral.tsx` e `.lateral-grupo`.
- Como sugerido na revisão, a navegação deste PR entra primeiro na `homologacao` e o #67 se adapta
  depois, preservando os módulos NF-e e NFC-e.
- As telas novas do #67 que põem uma tabela direto num `.cartao` devem usar `cartao cartao-solto`,
  pois a regra por `:has()` deixou de existir.
