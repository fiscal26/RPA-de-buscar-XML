# CLAUDE.md — Regras para o Claude no LotiVisse XML

Estas regras valem para qualquer alteração que o Claude fizer neste repositório. O `AGENTS.md` continua sendo o arquivo do Codex. Siga a **lógica da objetividade**: o mínimo de código necessário, comportamento comprovado por testes, interface que se explica sozinha e entrega completa, sem pendências escondidas.

Em caso de conflito, a ordem de prioridade é: (1) o pedido explícito da usuária na conversa; (2) as seções 0 a 3 deste arquivo (fluxo de Git, segredos e regras fiscais); (3) as demais seções.

---

## 0. Contexto do projeto (leia antes de mexer)

| Parte | Pasta | Tecnologia | Publicação |
|---|---|---|---|
| Portal | `web/` | Next.js 15 (App Router, Server Components e Server Actions), React 19, TypeScript estrito | Vercel (`xml.lotivisse.com.br`): publica sozinha depois do merge na `main` |
| Banco | `web/supabase/schema.sql` e `web/supabase/migrations/` | PostgreSQL do Supabase, RLS por escritório (`org_id`), funções das filas | Manual: a usuária cola o SQL no SQL Editor do Supabase |
| Robô | `robo/` | Python + Playwright (Chrome via CDP) | VPS: `sudo lotivisse atualizar xml` |
| Servidor | `servidor/` | Scripts bash/Python da VPS (Hostinger, Ubuntu 24.04) e `drive.sh` (rclone) | Manual, conforme `servidor/LEIAME.md` |

Documentos de referência: `README.md` (funcionamento do robô e do ATF), `HANDOFF.md` (estado, auditoria e regras combinadas), `web/IMPLANTACAO.md`, `robo/NFSE.md`, `robo/NFE.md`, `servidor/LEIAME.md`, `web/tests/INTERFACE.md` e os arquivos `.md` de `web/supabase/`.

Quem usa: escritórios contábeis. A usuária responsável é da área contábil e tributária e escreve em português. Explique em linguagem simples, com os passos exatos, sem jargão de programação desnecessário.

---

## 1. Fluxo de Git e entrega

- **Referência:** a `main` é a produção (o cliente só vê o que chegou nela). Antes de cada rodada, leia a `main` e a `homologacao` atuais e confira o que mudou desde a base da sua branch.
- **Branch de trabalho:** use a branch `claude/...` indicada pela sessão ou pela usuária. Não trabalhe na `codex/trabalho`, que é do Codex, nem direto na `homologacao` ou na `main`.
- **Atualize antes de alterar:** incorpore as novidades da `main` (e da `homologacao`, quando a mudança depender dela) com merge. Preserve mudanças pendentes. **Nunca** use force-push, `reset --hard` em branch compartilhada nem reescreva o histórico de outra pessoa.
- **Promoção em duas etapas:**
  1. O pull request entra primeiro na `homologacao`.
  2. Depois de aprovado lá, a `homologacao` é promovida para a `main`.
- **Merge:** só com aprovação explícita da usuária para as alterações apresentadas. Não habilite merge automático.
- **Commits e PRs:** em português, no imperativo ou descritivos (ex.: "Guarda o ZIP do ATF na pasta da competência"). Não coloque identificador de modelo de IA em commit, PR ou código.
- **Arquivos que nunca entram no Git:** `robo/config.json`, `robo/chaves/`, `*.pem`, `*.pfx`, planilhas de clientes, `robo/gravacoes/`, `robo/nfse_cache/`, `.env*` e `web/lib/supabase/mock.ts`.
- **Ao entregar, informe:**
  - o link do pull request e a branch de destino (`homologacao` ou `main`);
  - os testes executados e o resultado de cada um (diga também o que **não** foi testado e por quê);
  - o endereço do preview da Vercel, quando houver, deixando claro que preview não é produção;
  - os **passos manuais** que a mudança exige (seção 1.1).

### 1.1. Passos manuais depois do merge na `main`

Sempre que a mudança exigir um destes passos, escreva-o no PR e na mensagem final, com o comando exato:

| Se a mudança mexe em… | A usuária precisa… |
|---|---|
| `web/supabase/schema.sql` ou uma migração | Colar o SQL no SQL Editor do Supabase do portal de XML e clicar em Run. Se necessário: `notify pgrst, 'reload schema';` |
| `robo/` | Rodar `sudo lotivisse atualizar xml` na VPS, conforme `servidor/LEIAME.md` |
| `robo/requirements.txt` ou `servidor/requirements.txt` | `sudo -u lotivisse /home/lotivisse/xml/venv/bin/pip install -q -r /home/lotivisse/xml/app/servidor/requirements.txt` e `sudo systemctl restart lotivisse-robo@xml` |
| Variáveis de ambiente da Vercel | Cadastrar a variável no painel da Vercel antes do merge |
| Só `web/` (sem banco) | Nada: a Vercel publica sozinha |

---

## 2. Segredos, LGPD e segurança (inegociável)

- **Segredos nunca vão para o chat, o GitHub, logs ou mensagens de erro:** chave `service_role`, `BREVO_API_KEY`, `CRON_SECRET`, `XML_CHAVE_PUBLICA` com a privada correspondente, `robo_privada.pem`, certificados A1 e senhas do ATF.
- **Cifragem existente, não troque sem combinar:**
  - senhas do ATF: prefixo `v1:` (RSA-OAEP-SHA256, chave de 3072 bits);
  - certificados A1: prefixo `v2:` (AES-256-GCM com a chave cifrada em RSA);
  - só o robô tem a chave privada. O navegador nunca lê as colunas cifradas.
- **Planilhas enviadas não são guardadas:** elas trazem senhas. O portal cifra a senha assim que lê a planilha e descarta o arquivo.
- **Captcha:** não automatizar sem discutir antes com a usuária.
- **Login do contador no ATF:** se o ATF recusar um login, não tente de novo com a mesma senha nas outras empresas (risco de bloqueio). Mantenha esse comportamento.
- **Autorização no servidor:** toda leitura e escrita respeita o `org_id` do escritório (RLS no banco e conferência na Server Action ou na rota). Nunca confie em validação feita só no navegador.
- **Dados pessoais e fiscais (LGPD):** CPF, CNPJ de pessoa física, e-mail, senha, conteúdo de XML e certificados não vão para logs, diagnósticos, capturas de tela de teste nem fixtures. Use dados fictícios (`example.test`, CNPJs de teste).
- **Cabeçalhos e CSP:** mantenha os cabeçalhos de `web/next.config.ts`. Qualquer domínio novo na CSP precisa de justificativa no PR.
- **Rotas do robô e do cron:** exigem segredo próprio (`CRON_SECRET` ou o token do worker). Rotas públicas, autenticação e mutações custosas devem ter limite de uso (`web/lib/freio.ts`).
- Nunca exponha stack trace, mensagem crua do Supabase ou chave em resposta ao cliente.

---

## 3. Regras fiscais e de domínio

Erro aqui vira multa ou retrabalho para o escritório. Na dúvida sobre a regra fiscal, pergunte à usuária antes de implementar.

- **Competência:** mês de referência no formato `AAAA-MM` no código e `MMAAAA` nas pastas lidas pela importação da Domínio (`<destino>/<Escritório>/Arquivos baixados/<ID>-<Nome>/<MMAAAA>/...`). Não mude a estrutura de pastas sem combinar: ela alimenta a importação automática.
- **Fuso horário:** datas e "mês corrente" seguem o horário de Brasília (`America/Sao_Paulo`). Nas funções puras, receba o relógio como parâmetro (ex.: `agora: Date`) para poder testar a virada do mês.
- **Dinheiro:** some em centavos inteiros (TS) ou `Decimal` com `ROUND_HALF_UP` (Python). Nunca some `float` para gerar total fiscal. Formate como `R$ 1.234,56`.
- **Identificadores:** valide CNPJ (dígitos verificadores) e inscrição estadual da PB (dígito verificador) na entrada. Guarde só os dígitos e formate na tela.
- **Notas canceladas** ficam fora dos totais (vNF só das autorizadas).
- **MEI:** limite de R$ 81.000,00 por ano, ou R$ 6.750,00 por mês de atividade no ano de início (LC 123/2006, art. 18-A, §§ 1º e 2º). Notas e cartão são acompanhados separadamente. Só entra no Monitoramento MEI quem é Optante SIMEI ou foi marcado como MEI.
- **Repetir não duplica:** rodar de novo a mesma competência não duplica arquivo, linha nem nota. Arquivo novo soma ao total e renomeia a pasta. O ZIP do ATF é guardado como veio.
- **Arquivos originais:** XML e ZIP baixados não são alterados. Arquivo não reconhecido vai para `_nao_identificados/`, e o de empresa fora da rodada vai para `_sem_empresa/`.
- **Textos para o escritório** usam o vocabulário fiscal correto: "competência", "inscrição estadual", "NF-e de saída", "Ciência da Operação", "DANFE", "DANFSe", "retenções".

---

## 4. Diretriz mestra: objetividade e execução

- **Leia antes de escrever:** inspecione pastas, dependências, padrões existentes, tipos e o `schema.sql` antes de propor ou gerar código. Nunca adivinhe caminhos, nomes de tabela ou assinaturas.
- **Código pronto para produção:** nada de `// TODO`, mocks escondidos no código de produção, texto provisório (`Lorem ipsum`) ou função pela metade.
- **YAGNI e KISS:** implemente só o que foi pedido. Não crie abstrações, fábricas ou camadas genéricas para cenários futuros hipotéticos.
- **Regra de três (DRY consciente):** só extraia código duplicado na terceira repetição real. Duplicação simples é melhor que abstração mal acoplada.
- **Mudanças atômicas:** altere só os arquivos necessários. Não reformate arquivos sem relação com a tarefa.
- **Dependências:** não adicione biblioteca nova (npm ou pip) sem necessidade clara e sem citar o motivo no PR. Prefira o que já existe no projeto e as APIs nativas. Em Python, fixe a versão da biblioteca nova.

---

## 5. Lógica de programação e resiliência

- **Idempotência obrigatória** em toda escrita, fila, webhook ou mutação crítica:
  - use chaves únicas no banco e `INSERT ... ON CONFLICT DO UPDATE / DO NOTHING` em vez de "verificar se existe e depois inserir" (evita condição de corrida);
  - reserve tarefas de fila de forma atômica (`FOR UPDATE SKIP LOCKED`, como nas funções do `schema.sql`);
  - exija `Idempotency-Key` (ou chave natural equivalente) em rotas HTTP de criação chamadas por sistemas externos;
  - `PUT` e `DELETE` devem ser naturalmente idempotentes;
  - no robô, gravar arquivo e atualizar status precisam aguentar reexecução depois de queda da VPS ou do Chrome.
- **Fail-fast e guard clauses:** valide pré-condições, permissões e entradas nas primeiras linhas e retorne ou lance erro imediatamente. Evite `if/else` aninhado.
- **Funções puras e I/O isolado:** regras de negócio ficam em funções determinísticas (`web/lib/*.ts`, módulos do `robo/`), separadas de banco, rede, sistema de arquivos e relógio.
- **Imutabilidade:** não altere parâmetros recebidos nem estado compartilhado. Retorne estruturas novas.
- **Atomicidade e concorrência:** operações que alteram várias linhas ou tabelas rodam numa única transação (de preferência numa função SQL chamada por RPC). Use bloqueio otimista (`version`/`updated_at` no `WHERE`) ou lock explícito em recurso disputado.
- **Programação defensiva na fronteira:** trate como não confiável todo dado externo: formulário, query string, planilha enviada, resposta do ATF, da API do ADN, da SEFAZ, da CNPJá, variáveis de ambiente e `config.json`. Valide formato e tamanho na entrada.
- **Erros explícitos:** nunca use `catch` vazio nem `except: pass`. Capture só o erro esperado, acrescente contexto útil e propague ou converta em mensagem padronizada para a tela.
- **Complexidade consciente:** evite consultas N+1 (use `JOIN`, `IN` ou RPC) e laços aninhados O(n²) sobre listas de empresas ou notas. Pagine listas grandes.
- **Serviços externos instáveis (ATF, ADN, SEFAZ):** use limite de tentativas com espera, salve o que já deu certo antes de parar e devolva à fila o que não terminou. Siga os padrões já descritos no `README.md`.

---

## 6. TDD e garantia de comportamento

Nenhuma regra de negócio, rota, função SQL ou correção de bug está pronta sem teste automatizado escrito antes ou junto com a implementação.

- **Ciclo Red-Green-Refactor:**
  1. **Red:** escreva o teste que descreve o comportamento esperado e confirme que ele falha pelo motivo certo.
  2. **Green:** escreva o mínimo de código de produção para o teste passar.
  3. **Refactor:** melhore a legibilidade com a suíte inteira verde.
- **Teste comportamento, não implementação:** valide entradas, saídas, contratos públicos e efeitos observáveis (linha gravada, arquivo na pasta certa, resposta da rota, DOM acessível). Não teste função privada nem a estrutura interna.
- **Padrão AAA:** Preparação, Execução e Verificação em blocos visuais claros, com um comportamento lógico por teste.
- **Determinismo (FIRST):** testes rápidos, independentes e repetíveis. Nada de rede real (ATF, ADN, SEFAZ, Supabase de produção), ordem de execução, relógio do sistema ou valor aleatório sem controle. Cada teste cria e limpa o próprio estado.
- **Bordas obrigatórias**, além do caminho feliz:
  - entradas inválidas, nulas, vazias e limites (competência futura, mês 13, dezembro→janeiro, limite exato do MEI);
  - acesso de outro escritório (RLS) e usuário sem permissão;
  - recurso inexistente;
  - chamadas repetidas ou concorrentes, para comprovar a **idempotência**.
- **Bug = teste primeiro:** reproduza o defeito num teste que falha e só depois corrija.
- **Distribuição:**
  - **Unitários:** regras puras, cálculos, validadores, montagem de planilhas e de XML.
  - **Integração:** funções SQL, RLS, filas e reservas (PGlite com o `schema.sql` e as migrações), rotas da API.
  - **Ponta a ponta:** só fluxos críticos da interface (cadastro, agendamento, Monitor Fiscal), na suíte de navegador isolada.

### 6.1. Comandos de teste do projeto

| O quê | Comando |
|---|---|
| Tipos do portal | `cd web && npm run typecheck` |
| Compilação de produção | `cd web && npm run build` |
| Regras e banco local (PGlite) | `cd web && node --test tests/*.test.cjs` |
| Interface (Playwright + axe, sem credenciais) | `cd web && npm run test:interface` (instruções em `web/tests/INTERFACE.md`) |
| Robô, testes rápidos (~10 s) | `cd robo && python3 -m pytest -q tests --ignore=tests/test_atf_simulado.py --ignore=tests/test_gravador.py` |
| Robô, suíte completa (~18 min, precisa do Chromium) | `cd robo && python3 -m pytest -q tests` |

- Novos testes do portal seguem o padrão existente: `web/tests/<assunto>.test.cjs` (regra pura) e `web/tests/<assunto>-db.test.cjs` (banco). Se criar um grupo novo, acrescente o script correspondente no `package.json`.
- Novos testes do robô ficam em `robo/tests/test_<assunto>.py`, com dados fictícios e um simulador local no lugar dos portais reais.
- Migração nova: o teste de banco carrega o `schema.sql` **e** a migração, e prova que rodar a migração duas vezes não quebra nem perde dados.

---

## 7. Arquitetura do portal (`web/`)

- **Separação de responsabilidades:**
  - **`app/` (páginas e componentes):** apresentação, eventos e estado efêmero da interface.
  - **Server Actions e rotas (`actions.ts`, `route.ts`):** autenticação, autorização, validação e orquestração.
  - **`lib/`:** regras de negócio puras e casos de uso.
  - **`lib/supabase/` e funções SQL:** acesso a banco e a serviços externos.
- **Tipagem estrita:** `strict` ligado, sem `any` (nem `as any` para calar o compilador). Valide os dados na fronteira com as funções de `web/lib/` e tipe o resultado.
- **Estado e dados:**
  - estado derivado não vai para `useState`: calcule durante a renderização;
  - busque dados em Server Components ou Server Actions, não em `useEffect`. Após mutações, atualize com `revalidatePath`/`router.refresh()`;
  - URL é estado: filtros, paginação, abas e busca ficam nos *search params*.
- **Segurança:** HTML dinâmico sempre escapado (nada de `dangerouslySetInnerHTML` com dado do usuário); consultas parametrizadas ou RPC; `server-only` em módulos que tocam segredos.
- **Observabilidade:** registre erros com contexto da operação (ex.: `console.error("alertas MEI:", e)`), sem senha, token, CPF/CNPJ completo ou conteúdo de XML. No robô, use o log existente com o mesmo cuidado.

---

## 8. Design de interface

- **Hierarquia visual:** cada tela tem um único foco principal. Use tamanho, peso, contraste e espaço antes de bordas e sombras.
- **Tokens obrigatórios:** use só as variáveis de `web/app/globals.css` (`--tinta`, `--papel`, `--superficie`, `--texto`, `--suave`, `--acao`, `--erro`, `--alerta`, `--carimbo`, `--marca-texto`, `--raio`, `--fonte-*`…). Nada de hexadecimal ou cor solta no componente. Cor nova vira token, com versão no tema escuro (`:root[data-tema="escuro"]`).
- **Marca-texto amarelo:** só onde um contador destacaria, ou seja, no valor.
- **Componentes da marca:** reutilize os de `web/components/ui/` (`Escolha`, `SeletorArquivo`, `Segmentado`, `BotaoConfirmar`, `Tabela`, `Paginacao`, `Formulario`…) antes de criar outro.
- **Escala:** espaçamentos em múltiplos de 4px/8px; tipografia com `--fonte-titulo` e `--fonte-texto`, e `--fonte-caminho` (mono) só para caminhos, chaves de acesso e códigos; texto corrido entre 55ch e 75ch com `line-height` entre 1.5 e 1.65; números com `tabular-nums`.
- **Limpeza:** sem gradientes excessivos, animações gratuitas ou cartões aninhados. Respeite `prefers-reduced-motion`.
- **Acessibilidade (WCAG AA mínimo):** contraste de 4.5:1 no texto normal e 3:1 em texto grande e elementos interativos, nos dois temas; navegação completa por teclado com `:focus-visible` visível; todo campo com `<label>`; imagem informativa com `alt` descritivo e decorativa com `alt=""`.
- **Mobile-first:** funciona a partir de 360px de largura. Alvos de toque com pelo menos 44×44px. Tabelas viram cartões em telas estreitas sem perder a relação com os cabeçalhos.

---

## 9. UX e textos da interface

A pessoa do escritório não lê a tela: ela procura a próxima ação.

- **Clareza vence criatividade:** sem metáforas, trocadilhos ou jargão técnico interno ("RPC", "RLS", "payload", "worker"). A tela deve ser entendida em menos de 3 segundos.
- **Palavra principal no início** de títulos, rótulos e mensagens. Frases curtas, voz ativa.
- **Botões dizem o que acontece:** "Agendar competência", "Enviar certificado", "Baixar planilha", "Excluir empresa". Proibido "Clique aqui", "Enviar" sem contexto, "Continuar" sem contexto e "OK".
- **Um nome para cada coisa:** escolha um termo e use em todo o sistema. Exemplos do projeto: "Escritório" (organização), "Empresa" (cliente do escritório), "Competência", "Agendamento", "Tarefa", "Certificado A1". Não alterne sinônimos.
- **Menos carga:** peça só os campos necessários naquele momento, divida fluxos longos em etapas com progresso, use valores padrão inteligentes, máscaras e exemplos reais no placeholder (`Ex.: 12.345.678/0001-90`, `Ex.: 16.123.456-7`).
- **Validação e erros:**
  - valide ao sair do campo (`onBlur`) ou ao enviar, nunca enquanto a pessoa digita;
  - nunca culpe a pessoa nem mostre código cru (`Error 422`, `Invalid input`, mensagem do Postgres);
  - toda mensagem diz **o que falhou** e **como corrigir** (ex.: "A inscrição estadual tem 9 dígitos. Confira o número no cadastro da SEFAZ-PB.").
- **Feedback imediato:** desabilite o botão durante o envio e troque o rótulo pelo gerúndio ("Agendando..."). Confirme a conclusão com aviso curto ou atualização visível.
- **Ações destrutivas:** a confirmação explica o impacto no título ou na descrição e usa botões explícitos ("Excluir empresa" e "Manter empresa"), nunca "Sim"/"Não".

---

## 10. Revisões obrigatórias de interface

Sempre que a tarefa criar ou alterar telas, componentes, fluxos ou textos para o usuário, faça as três revisões abaixo antes de entregar:

1. **`design:design-critique` (visual e estrutura):** hierarquia, foco único por tela, alinhamento, ritmo de espaçamento de 4px/8px, uso estrito de tokens e ausência de ruído visual.
2. **`design:ux-copy` (experiência e textos):** compreensão em menos de 3 segundos, palavra principal no início, botões claros, terminologia única, formulários com pouca fricção, estados vazio/erro com orientação e segurança em ações destrutivas.
3. **`design:accessibility-review` (WCAG AA):** contraste, HTML semântico, ARIA só quando necessário, ordem de tabulação, `:focus-visible`, `<label>`, `alt` e alvos de toque.

- Se a ferramenta em uso não oferecer essas skills com esses nomes, use a equivalente disponível (por exemplo, a crítica e a auditoria do `impeccable`) ou faça a revisão manual com o mesmo checklist. Em qualquer caso, rode `npm run test:interface` (inclui axe) e confira as telas a 390px e a 1440px, nos temas claro e escuro.
- Registre no PR o resultado das três revisões.

> **Regra de bloqueio:** qualquer falha apontada nessas revisões é corrigida antes de a tarefa ser dada como concluída.

---

## 11. Estados de tela, desempenho e SEO

- **Quatro estados em toda tela com dados assíncronos:**
  1. **Carregando:** esqueleto fiel ao layout final (`loading.tsx`), sem saltos.
  2. **Vazio:** explica para que serve a tela e oferece a ação para criar o primeiro item (ex.: "Cadastrar a primeira empresa").
  3. **Erro:** mensagem compreensível, orientação e botão "Tentar de novo".
  4. **Sucesso:** os dados, sem ruído.
- **Core Web Vitals como meta:** LCP < 2,5 s, INP < 200 ms, CLS < 0,1. Prefira Server Components; dê `width`/`height` ou `aspect-ratio` a imagens e áreas dinâmicas; use `font-display: swap`; dê feedback visual imediato às ações.
- **Assets e bundle:** imagens em WebP/AVIF com `loading="lazy"` abaixo da dobra. Não importe biblioteca pesada inteira quando função nativa resolve.
- **HTML semântico:** `<header>`, `<nav>`, `<main>`, `<section>`, `<footer>` e exatamente um `<h1>` por página.
- **SEO (só a área pública):** `<title>`, `meta description`, URL canônica, Open Graph e JSON-LD por rota. Mantenha `app/robots.ts`, `app/sitemap.ts` e `app/llms.txt` coerentes. A área logada (`/painel`, `/api`, `/auth`) fica fora da indexação.

---

## 12. Checklist final antes de concluir

1. Os testes (unitários, de banco, de interface e do robô, conforme o que foi alterado) foram escritos via TDD e toda a suíte afetada passa? O que não foi testado está dito na entrega?
2. `npm run typecheck` e `npm run build` passam sem erros nem avisos de tipo?
3. As operações críticas são idempotentes e aguentam queda de rede, reexecução e duplo clique?
4. As entradas são validadas no servidor e cada escritório só enxerga os próprios dados?
5. Nenhum segredo, senha, certificado ou dado pessoal ficou em código, log, teste ou commit?
6. As regras fiscais (competência, fuso de Brasília, centavos, canceladas fora do total, limite MEI) foram respeitadas?
7. As revisões `design:design-critique`, `design:ux-copy` e `design:accessibility-review` foram feitas e aprovadas sem pendências?
8. Os estados carregando, vazio, erro e sucesso e a versão para celular foram tratados?
9. O PR aponta para a `homologacao`, lista os testes e os passos manuais pós-merge (banco, VPS, variáveis)?
10. A solução é a mais simples, direta e legível possível para o problema?
