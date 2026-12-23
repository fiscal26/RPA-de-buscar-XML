# Revisão do redesenho da interface (PR #64)

Branch `codex/redesign-interface`, base `homologacao`. Parecer de JaozinDoTI em `05ed471`
(03/12/2026): dois ajustes antes da aprovação (P2 e P3). Esta rodada resolve os dois e traz a
`homologacao` atual, que já inclui o PR #63.

## Resumo em 04/12/2026 (para a revisão)

- **Preview da Vercel:** https://rpa-de-buscar-xml-git-codex-redesign-interface-gury1.vercel.app.
  Ainda não está em produção: o fluxo é homologação primeiro e, se aprovado, `main`.
- **Commits desde a revisão de `05ed471`, nesta ordem:**
  1. `735d4a3`: merge da homologacao;
  2. `de50095`: P2;
  3. `e220f28`: P3;
  4. `d1ece19`: revisão visual;
  5. `1620619`: menu recolhível;
  6. `f977aeb`: larguras de notebook;
  7. `0e516fa`: MEI no grupo Operação;
  8. `b040695`: nova Visão geral;
  9. `fc16547`: paleta da marca e molduras;
  10. `e8f6716`: medidor do limite MEI;
  11. `8388e67`: novo logotipo.
- **O que cada etapa fez:** está nas seções abaixo, na ordem em que aconteceu.
- **Estado dos testes no último commit:**
  - portal: `typecheck` ok; `node --test` 126/126; build ok; `test:interface` 17/17, com o axe nos dois
    temas;
  - robô: 246 passed, 20 skipped e os 2 erros já conhecidos de `test_gravador`;
  - detector do Impeccable sem achados.
- **Pontos para a integração com o #67:**
  - a navegação mudou: grupos com `--itens` e "Monitoramento MEI" em Operação;
  - a variante sem moldura de cartão agora é a classe explícita `cartao cartao-solto`;
  - datas em tabela usam `components/ui/DataHora.tsx`.
- **Pendências fora deste ambiente:**
  - o total "notas capturadas hoje" precisa ser conferido com dados reais, porque o banco fictício
    ignora o filtro de data;
  - o símbolo foi vetorizado a partir de uma imagem; se houver o arquivo oficial, os polígonos devem
    ser trocados.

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

## Revisão visual com o Impeccable (03/12/2026)

A Dra. Marcella pediu, depois de olhar o preview, uma revisão completa das telas: quebras de linha
erradas, tabelas sem acabamento e o ponto do menu lateral. A revisão rodou numa cópia local do portal
com os dados fictícios dos testes, cobrindo 16 telas em 1440 e 390 px, nos temas claro e escuro.

### Defeitos encontrados e correções

- **Palavras cortadas no meio nas tabelas** ("SEFA / Z", "empresas_outubr / o.xlsx"):
  - `.tabela-painel td` usava `overflow-wrap: anywhere`, que permite quebrar em qualquer letra e
    reduz a largura mínima das colunas.
  - Agora usa `break-word`, que só quebra uma palavra que sozinha não cabe.
  - Datas (`time`), selos (`.status`) e números (`.num`) não quebram.
  - As datas de Agendamentos passaram a ser `<time>`.
  - No modo cartão do celular, `anywhere` continua.
- **Cabeçalho das tabelas sem cor até a borda:** `scrollbar-gutter: stable` reservava a faixa da barra
  de rolagem mesmo sem barra. Foi retirado.
- **Certificados:**
  - o texto do seletor de arquivo era cortado com reticências e agora quebra em linhas;
  - o rótulo "CNPJ (só se o portal não achar no certificado)" quebrava e desalinhava os campos. Virou
    "CNPJ (opcional)", com a explicação numa dica ligada ao campo por `aria-describedby`.
- **Textos de apoio estreitos demais:** `.introducao` passou para 86ch e `.nota-rodape` para 92ch, com
  `text-wrap: pretty`.
- **Empresas:**
  - as larguras das colunas saíram de `th:nth-child()` para classes (`col-empresa`, `col-origem`,
    `col-acesso`, `col-mei`, `col-acoes`), e "Acesso do robô" ganhou espaço;
  - as regras do celular também deixaram de usar a posição.
- **Rolagem horizontal na Equipe (celular):** a dica dos botões (`[data-dica]::after`) ficava
  invisível, mas ocupava espaço e vazava pela borda. Agora só é gerada no hover ou no foco.
- **Monitor Fiscal:**
  - "Ver detalhe +" não quebra mais;
  - o valor "Compras no mês" se ajusta à largura em telas estreitas;
  - o link de voltar segue o padrão `.voltar` das outras telas.
- **Detalhe do MEI:**
  - "Reprocessar período" saiu de ao lado do texto de ajuda e fica abaixo dos meses;
  - a linha do total em "No ano" ficou contínua, com a classe `.total` no lugar de `:nth-last-of-type`;
  - o campo Tipo dos lançamentos não corta mais o texto;
  - "Sem consulta ainda" usa a faixa neutra (`.faixa.neutra`) em vez da verde de sucesso.
- **Menu lateral no celular (ponto 1):**
  - `.lateral-grupo:first-child`, `:nth-child(2):last-child` e `:nth-child(3)` foram substituídos pela
    variável `--itens`, que o `MenuLateral` define com a quantidade de itens de cada grupo;
  - os grupos ficam lado a lado enquanto couberem, com largura proporcional aos itens, e as colunas de
    cada grupo seguem `repeat(var(--itens), …)`;
  - o layout atual se manteve (Operação 4; Empresas 3 com Administração 1) e se ajusta sozinho se o #67
    mudar os itens.

### Validação

- Detector do Impeccable (`detect --changed`): nenhum achado.
- `npm run typecheck` ok; `node --test tests/*.test.cjs` 123/123; `npm run build` ok;
  `npm run test:interface` 16/16.
- Medição de rolagem horizontal em 390 px: nenhuma tela com a página mais larga que a janela.

## Menu lateral recolhível (04/12/2026)

Pedido da Dra. Marcella: poder recolher o menu da esquerda e abri-lo só ao passar o mouse.

- **Botão:** "Recolher menu" fica no pé do menu, só no computador (acima de 860 px). No celular o menu
  continua em grade no topo.
- **Recolhido:**
  - o menu vira uma faixa de 3,6rem só com os ícones, e o item da página atual continua destacado;
  - os títulos dos grupos e os nomes dos itens ficam visualmente escondidos, mas continuam disponíveis
    para leitores de tela e como nome dos links.
- **Abrir:**
  - o menu abre ao passar o mouse, com atraso de 120 ms para não abrir sem querer, ou ao navegar com
    Tab (`:has(:focus-visible)`);
  - ele se abre **por cima** do conteúdo, com sombra, sem empurrar a página;
  - ao sair, recolhe de novo;
  - um clique com o mouse num item não o prende aberto.
- **"Manter menu aberto":** desfaz o recolhimento.
- **Preferência:** fica no navegador de cada pessoa (`localStorage` "menu") e é aplicada antes da
  primeira pintura, junto com o tema (`app/layout.tsx`), sem piscar. Ela vale só para o navegador
  daquela pessoa.
- **Movimento reduzido:** sem animação.
- **Teste de interface novo:** "Menu lateral recolhe, abre ao passar o mouse ou com Tab e lembra a
  escolha". Ele cobre a largura recolhida e aberta, o conteúdo sem deslocamento no hover, a persistência
  ao recarregar, a abertura pelo teclado, o axe e a ausência do botão no celular.
- **Validação:** `typecheck` ok, `node --test` 123/123, build ok, `test:interface` 17/17.

## Revisão com a skill frontend-design, nas larguras de notebook (04/12/2026)

A Dra. Marcella viu no preview que ainda havia quebras de linha erradas, tabelas "sem borda" e um tranco
antes de o menu abrir. As rodadas anteriores tinham olhado só 1440 e 390 px. Esta olhou também 1024 e
1280 px, a faixa dos notebooks, onde os problemas aparecem, nos dois temas.

### Causas e correções

- **"Tabelas sem borda":**
  - as linhas entre as linhas das tabelas usavam `--carbono`, que quase some sobre o fundo da tabela;
  - só a célula de título da linha usava `--linha`, então a divisória aparecia apenas na primeira coluna;
  - agora todas as células usam `--linha`, inclusive em `.empresas-tabela`;
  - o traço solto embaixo da última linha saiu.
- **Tabelas cortadas na borda direita:** com o menu aberto, um notebook deixa uns 770 px para tabelas
  de 8 a 10 colunas, que passam a rolar.
  - A caixa (`.tabela-rolagem`) ganhou sombra nas bordas enquanto há colunas para rolar, então a tabela
    não parece mais cortada.
  - A caixa ganhou também `position: relative`. Sem isso, os textos `.sr` (absolutos) das células se
    posicionavam pela página e a alargavam: era a rolagem horizontal da página do Monitor em 1024 px.
- **Datas:** "15/11/2026, 08:30" quebrava na vírgula ou, sem quebra, alargava a coluna. O componente
  `DataHora` mostra a data em cima e a hora menor embaixo (Agendamentos e Monitor).
- **Quebras em siglas e documentos:**
  - "NFS-" / "e" e "IE" / "16.001…": as siglas e os números agora usam espaço inseparável (IE, CNPJ,
    Cód.);
  - os serviços de Empresas quebram entre os nomes ("SEFAZ" / "& NFS-e");
  - o CNPJ do ranking MEI não quebra no hífen, e a coluna do nome ganhou largura mínima.
- **Certificados:**
  - em larguras médias, os 4 campos ficam 2 + 2 em vez de 3 + 1;
  - os campos da grade ocupam a coluna inteira. A regra `.grade-campos input` perdia, por ordem no
    arquivo, para o `max-width: 420px` global; a especificidade subiu.
- **Menu lateral:**
  - **Fluido:**
    - saiu o atraso de 120 ms;
    - os títulos dos grupos não entram mais na hora (antes empurravam os itens 20 px para baixo); ficam
      no lugar, transparentes, e só a opacidade e a largura animam;
    - medido quadro a quadro: a largura cresce desde o primeiro quadro (58 → 109 → 173 → 208 px em
      ~160 ms) e os itens não mudam de posição.
  - **Notebook:** de 861 a 1279 px, sem escolha da pessoa, o menu já vem recolhido (cerca de 150 px a
    mais para as tabelas).
    - "Manter menu aberto" grava a escolha "aberto"; "Recolher menu" grava "recolhido".
    - A classe `menu-recolhido` é calculada antes da primeira pintura e acompanha o redimensionamento
      da janela.

### Validação

- Varredura das 16 rotas em 390, 1024 e 1280 px (tema escuro) e em 1024 e 1280 px (claro): nenhuma
  rolagem horizontal da página.
- Detector do Impeccable: nenhum achado.
- `typecheck` ok; `node --test` 123/123; build ok; `test:interface` 17/17. O teste do menu agora cobre
  também o recolhimento automático em 1200 px e a volta ao alargar a janela.

## Menu e nova Visão geral (04/12/2026)

### Menu

- "Monitoramento MEI" foi para o grupo **Operação**, a pedido da Dra. Marcella.
- No celular, um grupo com muitos itens quebra em colunas de largura mínima (Operação 3 + 2).
- Entre 641 e 860 px, cada item com ícone tem largura de base maior, para não se sobrepor.

### Visão geral

A Dra. Marcella mandou como referência o painel de outro produto. A organização foi adaptada aos dados
e à identidade do LotiVisse, sem copiar o visual. Ela escolheu os quatro blocos.

- **Atalhos:** uma faixa compacta de links com ícone abaixo do título (Cadastrar empresa, Enviar
  certificado, Agendamentos, Monitor Fiscal, Monitoramento MEI).
- **Certificados digitais:**
  - uma barra segmentada (vencidos, que vencem em 30 dias, válidos e validade não lida) com os números
    ao lado;
  - a lista dos que vencem primeiro (até 4, com "e mais N").
  - Dados: `xml_nfse_certificados`.
- **MEI perto do limite:**
  - os MEIs em "Perto do limite", "No ritmo de passar", "Passou do limite" ou "Passou mais de 20%", do
    mais grave para o menos grave, com a medida que pesa mais (faturamento ou compras);
  - usa `carregarMeis`, como a página do MEI; se o schema do MEI não estiver aplicado, o bloco some.
- **Atividade recente:** uma linha do tempo juntando as notas que o Monitor Fiscal encontrou
  (`xml_nfe_notas`, ligadas à empresa monitorada) e as competências agendadas, com o total de notas
  capturadas hoje (Brasília).
- **O que não mudou:** robô, pendências, indicadores, execuções e primeiros passos continuam. A tabela
  de execuções continua visível sem rolar em 1366 × 768 (teste existente).
- **Ficou de fora:**
  - o filtro NF-e/NFC-e da referência, que depende do #67;
  - o "Meu plano", porque o LotiVisse não tem plano por quantidade de empresas.
- **Cálculos testados** em `tests/painel.test.cjs`: `resumoCertificados`, `meisEmAlerta` e
  `atividadeRecente`.
- **Validação:**
  - `typecheck` ok; `node --test` 126/126; build ok;
  - `test:interface` 17/17, com verificações dos atalhos e dos três blocos;
  - detector do Impeccable sem achados.

## Paleta da marca no tema claro e quadros com moldura (04/12/2026)

- **Moldura completa em todos os quadros:**
  - a Dra. Marcella notou que só as tabelas tinham moldura;
  - agora o estado do robô, as pendências, os indicadores, certificados, MEI, atividade recente, primeiros
    passos e as mensagens de vazio usam `border` com `--raio-painel`, como as tabelas;
  - as faixas de números do MEI e do Monitor também;
  - as divisórias internas ficaram em `li + li`.
- **Tema claro com a paleta da marca** enviada por ela:
  - petróleo `#1b5b70` (confiança): links, foco e `--tinta-2`;
  - ocre `#d4973a` (energia): botão principal, com texto marinho;
  - verde `#16a57a` (sucesso), com o tom de texto `#0f7a5a` para manter o contraste AA;
  - cinza de respiro: fundos sutis e linhas (`--carbono` `#eef2f2`, `--linha` `#d6dddd`);
  - marinho `#0e2f45`: títulos e texto forte;
  - fundo branco (`--papel` e `--superficie` `#ffffff`);
  - o alerta passou a ser um âmbar mais frio (`#9a5a10`).
- **O menu lateral continua quente,** como ela pediu: os tokens próprios `--lateral-fundo` `#fffbf2` e
  `--lateral-hover`, mais o selecionado `#f4edda`/`#594500`.
- **O tema escuro não mudou.**
- **Validação:** `typecheck` ok; `node --test` 126/126; `test:interface` 17/17, com o axe nos dois
  temas.

## Refino dos blocos de MEI e certificados (04/12/2026)

Pedido da Dra. Marcella: o texto do bloco "MEI perto do limite" encostava na borda.

- **Causa:** `.listaCompacta { padding: 0 }` vinha depois de `.painelBloco` e zerava o recuo lateral
  quando a lista era o próprio quadro. A regra `.listaCompacta.painelBloco` agora dá 1rem de recuo,
  igual ao dos outros quadros. Os quadros passaram a 0,9rem × 1rem e as linhas, a 0,7rem.
- **Medidor do limite em cada MEI:**
  - uma barra fina em escala até 120%, que é onde a consequência muda, com um traço nos 100% do limite
    legal;
  - a cor segue a situação: ocre para perto, vermelho para acima;
  - é decorativo para leitores de tela (`aria-hidden`); o percentual já está no texto.
- **"e mais N"** virou um link que diz para onde leva: "Ver os outros N no monitoramento" e "Ver os
  outros N em Certificados".
- **Validação:** `typecheck` ok; `node --test` 126/126; `test:interface` 17/17; detector do Impeccable
  sem achados. O visual foi conferido com MEIs de exemplo injetados só numa cópia temporária local.

## Novo logotipo (04/12/2026)

- **Pedido:** a Dra. Marcella pediu para trocar o logo pelo da imagem de marca: o "LV", com o L em
  petróleo e o V em ocre cujo braço direito sobe como uma seta, e o nome "Lotivisse".
- **Símbolo** (`components/Simbolo.tsx`):
  - três polígonos num viewBox 52 × 40;
  - as cores vêm das classes `.simbolo-l`, `.simbolo-v` e `.simbolo-seta` com os tokens `--logo-*`;
  - sobre fundo escuro (barra do painel e tema escuro), o L usa o petróleo claro `#4f9fb8`, para não
    sumir.
- **Nome:** "Lotivisse" em Montserrat 700. A fonte é hospedada no portal (`public/fontes/`, licença
  OFL em `OFL-montserrat.txt`), declarada em `app/fontes.css` e usada só no logotipo
  (`--fonte-marca`). Saiu o traço amarelo sob o "V".
- **Mesma marca em todos os lugares:**
  - ícone da aba (`app/icon.svg`);
  - imagem de compartilhamento (`app/opengraph-image.tsx`);
  - marca grande do rodapé do site;
  - símbolo do robô no rodapé dos DANFEs (`robo/pdf_fiscal.simbolo_png`), desenhado com os mesmos
    polígonos.
- **O nome da empresa nos textos não mudou;** muda só o logotipo.
- **Validação:**
  - portal: `typecheck` ok; `node --test` 126/126; build ok; `test:interface` 17/17;
  - robô: 246 passed, 20 skipped e os 2 erros já conhecidos de `test_gravador`.

## Quebras de tela e experiência no celular (06/12/2026)

Rodada pedida pela Dra. Marcella a partir de prints do preview do PR #64 (tema escuro e claro). Branch
`claude/project-thread-1exu2p`, base `homologacao` (`b49850b`).

### Problemas apontados e causa

| Tela | O que aparecia | Causa | Correção |
|---|---|---|---|
| Visão geral | Espaço vazio embaixo de "Certificados digitais", ao lado de "MEI perto do limite" | as duas colunas tinham alturas independentes | colunas em `flex`: o quadro de cada uma estica até a altura da mais alta; certificados ganham um rodapé ("Enviar ou renovar um certificado") no pé do quadro |
| Equipe | Linha da pessoa logada terminava antes da borda e a divisória não ia até o fim | a célula de ações tinha `display: flex` (`.acoes-linha` no `<td>`), deixava de ser célula de tabela; sem botões, a linha ficava curta | `.acoes-linha` passou para um `<div>` dentro do `<td class="cel-acoes">` |
| Meu perfil | "Seus dados" curto com vazio embaixo; "Alertas por e-mail" só depois do fim de "Senha" | grade de 2 colunas com 3 quadros e `align-items: start` | `.colunas-quadros`: Seus dados + Alertas numa coluna, Senha na outra; o último quadro de cada coluna estica e as duas terminam juntas. Equipe (administrador) usa `.duas-colunas` com `align-items: stretch` |
| MEI, "Mês a mês" | Gráfico com a altura da tela; rótulos das linhas de referência sobre as barras de Out/Nov, o primeiro cortado | SVG com `viewBox` fixo (720 × 300) e `width: 100%`: em 1900 px tudo era ampliado 2,6 vezes, inclusive o texto | o gráfico mede o espaço (`ResizeObserver`) e é desenhado em pixels reais; altura entre 240 e 340 px; os rótulos saíram do desenho e viraram legenda embaixo (`.grafico-referencias`) |
| Celular, Empresas | Colunas estreitíssimas, "Origem e serviços" quebrando letra por letra | no cartão, as células herdavam `width: 13%/32%/17%` das colunas da tabela (seletor mais forte que o do cartão) | `.empresas-tabela tbody td[class] { width: auto }` e cartão em ficha |
| Celular, execução | "Ver detalhe +" cortado na borda direita | cartão em duas colunas com o estado e o link lado a lado | cartão em ficha: rótulo à esquerda, estado e "Ver detalhe" à direita, numa linha |
| Celular, menu | Menu superior em grade, ocupando meia tela antes do conteúdo | grupos do menu lateral reorganizados em grade | gaveta |

### Experiência no celular (até 860 px)

- **Menu em gaveta:** botão de 44 px à esquerda do logotipo (`BotaoMenu` em `components/MenuLateral.tsx`)
  abre o mesmo menu do computador por cima da página, com fundo escurecido. Fecha com Esc (o foco volta
  ao botão), ao tocar fora e ao trocar de página; ao abrir, o foco vai para a página atual. Fechada, a
  gaveta fica com `visibility: hidden` (fora do Tab e dos leitores de tela). A página não rola por baixo.
- **Barra superior:** até 480 px o nome da pessoa sai da barra (o avatar abre o mesmo menu), e o
  logotipo não encosta mais no sino.
- **Tabelas viram fichas:** em `.tabela-adaptavel`, cada linha é um cartão; o título (`th` da linha ou
  `td.cel-titulo`) abre o cartão sem rótulo; os demais campos ficam um por linha, rótulo à esquerda e valor
  à direita; ações (`td.cel-acoes` ou com `.acoes-icone`) vão para o pé, à direita. Antes eram duas
  colunas de rótulos empilhados. Títulos marcados: competência (Agendamentos), titular (Certificados),
  nome (Equipe), razão social (Monitor NF-e e NFC-e), número (NFC-e), emitente (notas), mês (MEI).
  Abaixo de 300 px o rótulo volta para cima do valor.
- **Visão geral:** cada execução abre com a competência e a origem na mesma linha.
- **MEI:** a régua do limite esconde as marcas de apoio (25% e 50%) e a palavra "limite" em telas
  estreitas, para as marcas não encostarem; botões do cabeçalho alinham à esquerda quando descem.

### Testes

- `cd web && npm run typecheck`: ok. `npm run build`: ok. `node --test tests/*.test.cjs`: 136/136.
- `npm run test:interface` (Chromium em `/opt/pw-browsers/chromium`): **23/23** (eram 18). Novos:
  1. gaveta do celular (abre, foco, Esc, fecha ao trocar de página e ao tocar fora, axe);
  2. sem rolagem lateral em 14 telas × 360/390/430 px × tema claro e escuro;
  3. cartões: células de Empresas com mais de 80% da largura, "Ver detalhe" dentro da borda, rótulo e
     valor na mesma linha, competência abrindo o cartão;
  4. em 1024/1280/1920 px: certificados e MEI terminam juntos, colunas do perfil terminam juntas, todas
     as linhas da tabela da equipe vão até a borda;
  5. gráfico do MEI em 1024 a 2560 px: altura ≤ 340 px, desenho sem ampliação, texto do eixo < 18 px,
     nenhum rótulo sobre as barras, legenda com os valores.
- Fixture de interface: um MEI com faturamento alto (`161234567`) e a tabela `perfis`; o colaborador só
  entra com o cabeçalho `x-interface-equipe: completa`, para não mudar os "Primeiros passos".
- Detector do Impeccable (`detect --changed`): sem achados.
- Não testado: aparelho físico (iOS/Android), apenas emulação do Chromium; robô (não foi alterado).

### Ajustes depois da primeira revisão (06/12/2026)

- **Dica do gráfico do MEI:** o nome do mês fica numa linha e a observação ("ainda não consultado") na de
  baixo; antes saía "Dezembroainda não consultado". Teste de interface confere as duas linhas.
- **Erro técnico do robô na tela:** o Monitor Fiscal mostrava o erro bruto do Python (HTTPSConnectionPool,
  SSLError, CERTIFICATE_VERIFY_FAILED). `lib/mensagens.ts` (`mensagemParaTela`) troca por uma frase
  mensagem de erro curta, por decisão da Dra. Marcella: "Não foi possível contato com o Ambiente Nacional
  da NF-e." (ou com a SEFAZ / o Portal Nacional, conforme o serviço do erro), em vermelho, e `components/ui/MensagemRobo.tsx` guarda o texto
  original num "Detalhes técnicos (para o suporte)" recolhido. Aplicado no histórico da empresa do Monitor
  NF-e, no "Ver detalhe" da lista do Monitor, no aviso do Monitor NFC-e e nas mensagens das tarefas de
  Agendamentos. Mensagens comuns não mudam. Testes: `tests/mensagens.test.cjs` (3) e um teste de interface.
- **Achado no robô (não alterado aqui):** o erro original mostra que o servidor do robô não confia no
  certificado de `www.nfe.fazenda.gov.br` (serviço `NFeRecepcaoEvento4`, ciência da operação): falta a
  cadeia ICP-Brasil no ambiente Python da VPS. Enquanto isso, as notas ficam "Só resumo".
