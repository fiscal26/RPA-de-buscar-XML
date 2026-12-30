# Implantação do LotiVisse XML

Nesta branch, a integração ATF/MEI e NFS-e por escritório ainda aguarda homologação
operacional. A atualização de VPS, Drive e Domínio será preparada na etapa própria;
consulte o [plano de integração](../docs/planos/integracao-isolamento-escritorios.md)
e o [procedimento ATF/MEI](../robo/ATF.md) antes de atualizar instalações existentes.

Três partes: o **banco** (Supabase), o **portal** (Vercel, em `xml.lotivisse.com.br`) e o **robô** (seu PC).

Na Vercel, o projeto precisa de **Root Directory = `web`** e **Framework Preset = Next.js** (o `web/vercel.json`
já fixa o Next.js), sem Build/Output/Install Command sobrescritos. Com a raiz errada a Vercel responde 404;
com o preset errado, erro 500 "Cannot use import statement outside a module" no `middleware.js`.

No portal, a página inicial (`/`) é a apresentação, aberta a todos; o login fica em `/login` e o painel
(agendar, agendamentos, empresas) em `/painel`, só para quem entrou.

## 1. Banco (Supabase)

Projeto **próprio** do Supabase (separado do portal de CND; só o domínio e a marca são os mesmos).

1. Crie o projeto no Supabase (região São Paulo).
2. **SQL Editor** > cole todo o `web/supabase/schema.sql` > **Run**. Pode rodar de novo sem perder dados.
3. **Só o seu acesso de administrador** é criado aqui: em **Authentication > Users > Add user** (marque
   *Auto Confirm User*) e depois, no **SQL Editor**:
   ```sql
   insert into public.perfis (id, nome, email, papel, ativo)
   select id, 'Seu nome', email, 'admin', true from auth.users where email = 'seu-email@exemplo.com'
   on conflict (id) do update set papel = 'admin', ativo = true, org_id = null;
   ```
   Os escritórios clientes e as pessoas são criados no próprio portal, em **Painel > Equipe**: o admin cria o
   escritório com o gestor; o gestor cadastra os colaboradores do escritório. (Precisa da variável
   `SUPABASE_SERVICE_ROLE_KEY` na Vercel.)
4. Anote em **Project Settings > API**: a URL, a chave `anon`/`publishable` e a `service_role`/`secret`.

## 2. Chaves das senhas (no PC do robô)

```bash
cd robo
pip install -r requirements.txt
gerar_chaves.bat
```

Ele cria `robo/chaves/robo_privada.pem` e mostra uma linha longa: é a **chave pública**.
Guarde uma cópia da chave privada em local seguro (pendrive/cofre). Se perder, as senhas
precisam ser enviadas de novo. Para ver a pública de novo: `python robo_xml.py --mostrar-chave-publica`.

## 3. Portal (Vercel)

1. Vercel > **Add New Project** > importe este repositório > **Root Directory: `web`**.
2. **Environment Variables** (as mesmas do `.env.example`):
   - `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`
   - `SUPABASE_SERVICE_ROLE_KEY` (nunca com o prefixo `NEXT_PUBLIC_`)
   - `XML_CHAVE_PUBLICA`: a linha mostrada pelo `gerar_chaves.bat`
3. **Deploy**.
4. **Domínio**: Vercel > Settings > Domains > `xml.lotivisse.com.br`. No painel do domínio
   lotivisse.com.br, crie o registro **CNAME** `xml` apontando para `cname.vercel-dns.com`
   (a Vercel mostra o valor exato).
5. Supabase > Authentication > URL Configuration: em *Site URL* coloque `https://xml.lotivisse.com.br` e em
   *Redirect URLs* acrescente `https://xml.lotivisse.com.br/auth/confirmar` (o link do "Esqueci minha senha"
   volta por aí). Se o site tiver outro endereço, pode fixá-lo na variável `NEXT_PUBLIC_SITE_URL`.
   O e-mail de redefinição usa o envio do próprio Supabase (poucos por hora); para volume maior, configure
   um SMTP em Authentication > Emails.

## 4. Robô (seu PC)

1. Copie `robo/config.exemplo.json` para `robo/config.json` e preencha:
   - a pasta dos arquivos não precisa ser preenchida: o robô usa **Documentos\RPA XML LotiVisse deste
     computador** (com OneDrive, a pasta Documentos dele). Para outro lugar, acrescente
     `"pastas": {"destino": "D:\\Clientes\\XML"}`. Se o destino não aceitar gravação, escolha outro
     no config.json antes de iniciar o robô;
   - **robô que não envia ao Google Drive:** acrescente `"so_neste_computador": true` em `pastas`. Sem isso, os
     pedidos ficam em "Aguardando o Drive" até a pasta do Drive ser configurada. **Faça antes de atualizar um robô
     que já funciona só neste computador**;
   - `portal.supabase_url` e `portal.chave_service_role`;
   - `portal.nome_robo`: um nome para este PC (aparece no portal).
2. Crie o ambiente virtual `.venv` na raiz e instale as dependências conforme o
   [README](../README.md#robô-instalação-e-uso). Abra o Chrome pelo `abrir_chrome.bat` (porta 9222, perfil próprio).
3. Use `robo\iniciar_robo.bat --conferir-banco` e confira a URL efetiva. Inicie com
   `robo\iniciar_robo.bat --confirmar-banco https://SEU-PROJETO.supabase.co`, usando a URL esperada.
   Deixe a janela aberta. No portal, em **Agendamentos**, aparece "Robô ligado".

## 5. Primeiro teste (validação no ATF real)

1. Preencha a planilha modelo com uma ou duas empresas suas.
2. Da raiz do repositório, rode sem o portal com
   `.venv\Scripts\python.exe robo\robo_xml.py --local empresas.xlsx --competencia 09/2026` e acompanhe no Chrome.
3. Se alguma etapa não for reconhecida (login ou lista de notas depois do *Pesquisar*), o robô espera
   você concluir no Chrome (modo assistido) e salva um pacote em `<destino>/_diagnostico/`.
   Com esse pacote ajustamos o roteiro, e a partir daí fica automático.

## 6. Monitoramento de Faturamento MEI

1. **Integração por escritório.** Confira o histórico de migrações. Os contratos
   de contexto de 16/11 precedem `20261123180000_reserva_tarefas_nfse.sql` e
   `20261123181000_reserva_tarefas_atf.sql`. O robô atualizado usa as filas e
   retornos por tentativa. Os contratos antigos permanecem disponíveis durante
   a transição. Use as migrações pendentes do ambiente como procedimento de
   atualização, após homologação e autorização.
2. O robô reenvia somente históricos validados de
   `Arquivos por empresa v2/portal/org_<uuid>--<rotulo>/sefaz_pb/ie_<ie>--<rotulo>/Dossiê MEI/`.
   Dados locais ou anteriores sem identidade não são distribuídos por IE entre escritórios.
   Para conferir o destino e reenviar, use `python robo_xml.py --conferir-banco` e,
   após confirmar o ambiente pretendido,
   `python robo_xml.py --enviar-mei --confirmar-banco https://SEU-PROJETO.supabase.co`.
3. O JSON é a fonte local; a planilha pode ser reconstruída após falha. A reserva da caixa
   ATF não é liberada apenas porque o processo parou ou a fila retomou uma tarefa.
   Procedimentos e limites: [ATF/MEI](../robo/ATF.md) e
   [plano de implantação](../docs/planos/integracao-isolamento-escritorios.md).
4. No portal, **Monitoramento MEI** lista todos os MEIs do maior para o menor faturamento no ano (barras na
   mesma escala, com as linhas de 80%, do limite e de +20%); ao clicar, o painel do MEI mostra o uso dos
   limites de faturamento e de compras, o gráfico mês a mês/acumulado e os **lançamentos manuais**.

## 7. Nomes das empresas

Os nomes da planilha são corrigidos ao entrar ("lidi@ne silv4" vira "Lidiane Silva"; LTDA, ME, EPP e MEI ficam
em maiúsculas). Em **Empresas**, o botão **Renomear** troca o nome; o nome renomeado não muda mais com a
planilha. A pasta no PC do robô segue o nome: depois de renomear, os arquivos novos vão para a pasta com o
nome novo.

## 8. E-mails pela Brevo (acesso e alertas de MEI)

O portal manda três e-mails, todos pela API da Brevo: **conta criada** (link para a pessoa criar a própria senha),
**esqueci minha senha** e **alerta de limite do MEI** (para todas as pessoas do escritório; cada uma pode desligar
em Meu perfil). Os documentos não vão por e-mail: chegam ao cliente pela pasta sincronizada no Drive.

1. **Domínio na Brevo:** em *Senders, Domains & Dedicated IPs > Domains*, adicione `lotivisse.com.br` e crie no
   DNS do domínio os registros que a Brevo mostrar (código da Brevo, DKIM e DMARC). Espere ficar *Authenticated*;
   sem isso os e-mails caem no spam.
2. **Remetente:** em *Senders*, cadastre por exemplo `avisos@lotivisse.com.br` com o nome LotiVisse.
3. **Chave:** em *SMTP & API > API Keys*, gere uma chave. Ela vai só na Vercel (não mande por chat nem e-mail).
4. **Vercel > Settings > Environment Variables** (depois, faça um *Redeploy*):
   - `BREVO_API_KEY` = a chave do passo 3;
   - `EMAIL_REMETENTE` = `avisos@lotivisse.com.br`; `EMAIL_REMETENTE_NOME` = `LotiVisse` (opcional);
   - `CRON_SECRET` = uma senha longa qualquer (protege o alerta diário);
   - `NEXT_PUBLIC_SITE_URL` = `https://xml.lotivisse.com.br` (endereço dos links dos e-mails).
5. **Supabase:** rode de novo o `schema.sql` (tabela `xml_mei_alertas` e a opção `alertas_mei` das pessoas). Em
   *Authentication > Providers > Email*, aumente *Email OTP Expiration* para `86400` (o link de criar senha vale 24 h).
6. **Teste:**
   - em Equipe, crie um colaborador **sem** senha provisória: chega o e-mail "Seu acesso à LotiVisse";
   - no login, use "Esqueci minha senha": chega o e-mail "Crie sua senha nova" (o link abre em qualquer navegador);
   - alerta de MEI: roda todo dia às 8h (Brasília) pelo *Cron Job* da Vercel e logo depois de cada lançamento
     manual. Para rodar na hora: `curl -H "Authorization: Bearer SEU_CRON_SECRET" https://xml.lotivisse.com.br/api/cron/alertas-mei`.
     Na primeira vez, saem os alertas de todos os MEIs que já estão perto ou acima do limite;
   - entrega parada: o robô confere a cada 10 minutos e o portal manda um e-mail por falha aos **administradores da
     LotiVisse** (nunca ao escritório). O agendamento das 8h confere também, para o dia em que o robô estiver desligado.

**Login e porta (SMTP) não são usados pelo portal**: ele fala com a Brevo pela API, só com a chave. O SMTP é
opcional, para os e-mails que o próprio Supabase manda (o "esqueci minha senha" quando a Brevo não está na
Vercel): em *Supabase > Authentication > Emails > SMTP Settings*, ative o SMTP próprio com host
`smtp-relay.brevo.com`, porta `587`, usuário = o login SMTP da Brevo (*SMTP & API > aba SMTP*, algo como
`xxxx@smtp-brevo.com`), senha = uma **chave SMTP** gerada nessa mesma aba (é diferente da chave de API) e o mesmo
remetente `avisos@lotivisse.com.br`.

Sem a Brevo configurada, o portal continua funcionando: "Esqueci minha senha" usa o e-mail padrão do Supabase e
a criação de acesso exige a senha provisória.

## 9. Segurança (conferir uma vez)

1. **Supabase > Authentication > Sign In / Providers > Email:** desligue **"Allow new users to sign up"**. As contas
   são criadas só pela tela Equipe; com o cadastro aberto, qualquer pessoa conseguiria criar um login (não veria
   nenhum dado, mas ocuparia a base). Em *Password*, deixe o mínimo de 8 caracteres.
2. **Rode de novo o `schema.sql`:** ele traz as regras novas (escritório suspenso não enxerga nada nem pela API, o
   estado do robô só para o administrador, freio de tentativas de login e de "esqueci minha senha", índices).
3. **Chaves:** `SUPABASE_SERVICE_ROLE_KEY`, `BREVO_API_KEY` e `CRON_SECRET` ficam só na Vercel; nunca em código,
   chat ou e-mail. Se alguma vazar, gere outra e troque na Vercel.
4. **PC do robô:** o `config.json` tem a chave `service_role` e a chave privada das senhas do ATF. Use um usuário
   do Windows com senha, mantenha o disco cifrado (BitLocker) e guarde a cópia da chave privada fora do PC.

5. **Sessão:** o portal encerra a sessão após **15 minutos sem uso** (aviso 2 minutos antes; vale para todas as
   abas e para a aba esquecida aberta). No plano Pro do Supabase dá para reforçar no servidor, em *Authentication >
   Sessions* (*Inactivity timeout*), com um valor igual ou maior.

O que o portal já faz: cabeçalhos de segurança (não abre dentro de outro site, CSP, HSTS), páginas do painel sem
cache compartilhado, cada escritório só enxerga os próprios dados (regras no banco), 5 senhas erradas por e-mail
bloqueiam o login por 15 minutos, no máximo 2 links de senha nova por e-mail a cada 15 minutos, o agendamento
diário dos alertas exige o `CRON_SECRET` e os links dos e-mails só levam para páginas do próprio site.

## 10. Google (busca)

O site já publica `https://xml.lotivisse.com.br/robots.txt` e `/sitemap.xml`, título e descrição, imagem de
compartilhamento e os dados estruturados (o que é o site). A área logada e as telas de senha ficam fora da busca.

1. Entre em **search.google.com/search-console** > *Adicionar propriedade* > **Prefixo do URL** >
   `https://xml.lotivisse.com.br`.
2. Verifique pela **Tag HTML**: copie só o código do `content="..."` e crie na Vercel a variável
   `GOOGLE_SITE_VERIFICATION` com esse código; faça o *Redeploy* e clique em *Verificar*.
   (Se o domínio estiver no Search Console como *Domínio*, a verificação por DNS também serve.)
3. Em **Sitemaps**, envie `sitemap.xml`. Em **Inspeção de URL**, cole o endereço da página inicial e clique em
   *Solicitar indexação*. O Google costuma levar de alguns dias a algumas semanas para mostrar o site.
4. Ajuda muito ter links apontando para o site: no site principal da LotiVisse, no Instagram/LinkedIn e no
   perfil da empresa no Google (Google Meu Negócio).

## Robô de XML na VPS
Siga `servidor/LEIAME.md`. A separação atual por nome (`pastas.por_escritorio`) ainda é usada pelo Monitor Fiscal;
ATF/NFS-e usam UUID. Os scripts de instalação/Drive ainda exigem adaptação antes da troca: rode o
`supabase/schema.sql` de novo para a fila do portal informar o escritório de cada tarefa.

### Antes de liberar a V1: todos os escritórios na entrega confirmada

No Supabase, em **SQL Editor**, rode `select * from xml_rotas_faltando();`. A V1 só pode ser liberada com o resultado vazio.
Cada linha é um escritório ativo que ainda recebe alguma coisa pela cópia automática, que não confirma a chegada por pedido.
Enquanto isso, o pedido dele diz "este pedido não acompanha a chegada". Cada monitor ativo tem a própria linha: `nfe_recebidas`, `nfe_emitidas` e `nfce_monitor`.
Antes da migração `20261231170000_monitores_abrir.sql`, os três aparecem numa linha só, `monitores`, que não some.

### Limpeza de 60 dias: por enquanto, só a lista

No servidor, na pasta `robo/` do programa, `python limpeza.py --conferir-drive --csv lista.csv` mostra quantos meses poderiam sair do servidor e por que os outros ficam.
Ele não apaga nada. Mande o resultado para a decisão sobre a limpeza.

## 11. NFS-e pelo Portal Nacional (certificado A1)

As notas de serviço vêm da **API oficial do Portal Nacional da NFS-e** (ADN, `adn.nfse.gov.br`), gratuita, em lote
e sem captcha. O acesso é o **certificado digital A1 (e-CNPJ)** da empresa; o da matriz serve às filiais.

1. **Banco:** rode o `supabase/schema.sql` de novo no *SQL Editor* (cria os certificados, as empresas da NFS-e e a
   fila própria; não apaga nada).
2. **Portal:** nada novo na Vercel. O certificado e a senha são cifrados com a mesma `XML_CHAVE_PUBLICA` das senhas
   do ATF: só o robô, com a chave privada, abre.
3. **Robô:** `git pull` e `pip install -r requirements.txt`. O robô atende a fila da NFS-e antes da do ATF (não usa o Chrome).
4. **Uso:**
   1. Em **Certificados**, envie o .pfx e a senha de cada empresa. O portal confere a senha, lê o CNPJ e a validade e
      avisa quando faltar 30 dias para vencer.
   2. Em **Agendar > Portal Nacional (NFS-e)**, envie a planilha modelo da NFS-e (CNPJ, nome e os serviços).
   3. Cada empresa ganha, em `Arquivos por empresa v2/portal/org_<uuid>--<rotulo>/nfse_nacional/cnpj_<cnpj>--<rotulo>/<MMAAAA>/`, as pastas `NFS-e Emitidas` e
      `NFS-e Recebidas` (XML e PDF), o `Retenções NFS-e AAAA-MM.xlsx` e o mês inteiro num XML só (`NFS-e Emitidas MMAAAA.xml`
      e o das recebidas), no envelope ABRASF que a importação da Domínio lê.
5. **Teste sem o portal:** na primeira execução, use `robo\testar_nfse.bat --criar-contexto-local`
   para gravar o identificador local no `config.json`. Nas próximas, use `robo\testar_nfse.bat`.
   O atalho pede o arquivo .pfx e a senha a cada execução.

**Procuração (desde 01/11/2026):** em Certificados, marque "Certificado do escritório (procuração)" ao enviar o
e-CNPJ do escritório ou o e-CPF do contador. Ele vale para todas as empresas que deram procuração eletrônica ao
escritório no e-CAC; as empresas com certificado próprio continuam usando o delas. Rode o `supabase/schema.sql` de novo.

O robô guarda as notas já recebidas em
`<destino>/Arquivos por empresa v2/_cache/nfse/<portal|local>/<uuid>/<cnpj>`:
a próxima busca traz só o que for novo. O diretório anterior `robo/nfse_cache` permanece preservado e não é importado automaticamente. Endereços e regras da API: `robo/NFSE.md`.

## 12. Monitor Fiscal · NFC-e (cupons de venda emitidos)

O robô descobre as NFC-e de cada série pela numeração, na SVRS, com o certificado A1 da empresa, e baixa o DANFE
da consulta pública da SEFAZ (captcha pelo 2Captcha). Hoje atende o RN. Detalhes: `robo/NFCE.md`.

1. **Banco:** rode `supabase/migrations/20261202120000_monitor_nfce.sql` no *SQL Editor* (ou o `schema.sql`
   inteiro de novo). Cria as tabelas `xml_nfce_*` e as funções da fila; não apaga nada.
2. **Portal:** nada novo na Vercel.
3. **Robô:** `git pull` e `pip install -r requirements.txt` (entra a biblioteca `pypdf`). No `config.json`, em
   `monitor_nfce`, ponha a chave da API do 2Captcha em `doiscaptcha_chave`. Sem ela, o robô entrega só as chaves,
   a situação e o protocolo.
4. **Uso:** em **Monitor Fiscal > NFC-e (65) > Adicionar empresa**, informe o CNPJ, a chave de uma NFC-e de cada
   série e envie um XML autorizado de uma NFC-e da empresa (modelo do XML de importação). A empresa precisa do A1
   dela (ou da matriz) em **Certificados**.
5. **Entrega:** PDF da SEFAZ, DANFC-e e XML de importação em `<MMAAAA>/NFC-e Emitidas`; no portal, o XML de cada
   nota e o ZIP da competência (`NFC-e AAAA-MM importacao.zip`) para a Domínio. Teste a importação de uma
   competência numa empresa de teste antes de usar: o XML de importação não tem assinatura.

### Páginas por assunto e Bing (Edge)

- Cada busca importante tem uma página própria: `/baixar-xml-nfe-sefaz`, `/baixar-nfse-em-lote`,
  `/relatorio-retencoes-nfse` e `/limite-faturamento-mei`. Os textos ficam em `lib/assuntos.ts`; para criar uma página
  nova, acrescente um item na lista (endereço, título, descrição, blocos e perguntas). Ela entra sozinha no sitemap,
  nos links do rodapé e da página inicial.
- **Edge/Bing:** em **bing.com/webmasters**, entre com a conta Google e escolha *Importar do Google Search Console*
  (traz o site e o sitemap). Vale para Bing, Edge, DuckDuckGo e Yahoo.
- Depois de publicar páginas novas, peça a indexação delas no Search Console e no Bing (*Inspeção de URL*).
- **Assistentes de IA (ChatGPT, Perplexity, Claude, Gemini):** o site publica `/llms.txt` (resumo do que a LotiVisse faz,
  com os links das páginas) e `/llms-full.txt` (texto completo das páginas). Os dois saem de `lib/assuntos.ts` e se
  atualizam sozinhos. Nenhum site consegue obrigar uma IA a recomendá-lo; o que mais ajuda é estar indexado no Google e
  no Bing e ser citado em outros sites (diretórios de software, artigos, vídeos, clientes).

**Ordem das atualizações dos monitores, uma por vez:** (1) `20261231140000_monitores_pasta.sql`, que não muda nada sozinha e funciona com o robô anterior; (2) robô (`sudo lotivisse atualizar xml`);
(3) `20261231150000_reconsulta_termina.sql`; (4) `20261231160000_monitores_portal.sql`; (5) portal, com as telas "Entrega na pasta da Domínio" e "Notas do Monitor Fiscal que não entraram na pasta";
(6) por último, `20261231170000_monitores_abrir.sql`, que destrava as três rotas sem ligar nenhuma. Antes do passo 6, confira no servidor que o robô em execução é o do passo 2: `grep -c xml_monitor_pedido_fechar <pasta do programa>/robo/publicador_monitor.py`
precisa mostrar 1 ou mais (0 é robô antigo, que não atenderia "Entregar este mês"), e o último reinício do serviço precisa ser depois da atualização.

**Busca de nota que não consta no acervo, uma atualização por vez:** (1) `20261231180000_monitores_busca.sql`, que funciona com o robô anterior; (2) robô (`sudo lotivisse atualizar xml`); (3) portal. Com o portal novo e o robô antigo, a busca fica
"Na fila" e, depois de 25 horas, a tela diz que o robô não respondeu. Não apague linhas de `xml_monitor_buscas`: são elas que impedem uma nota procurada fora da numeração de mudar o ponto de onde o robô continua.

**Ligar os monitores de um escritório, um escritório por vez:** a rota do ATF (`sefaz_pb`) já precisa estar em `nova`. Ponha a rota do monitor em `preparando`; em Empresas, Pastas no Drive, confirme as pastas que apareceram, inclusive as de empresa que só está no monitor;
ponha a rota em `nova`; depois da primeira passada do robô, resolva em "Notas do Monitor Fiscal que não entraram na pasta" as inscrições a indicar e confira um mês na pasta. **Não tem volta de versão:** ligada a rota de um monitor em qualquer escritório, o robô não pode voltar a uma versão
anterior a esta: ele não conhece a rota e para o envio de **todos** os escritórios. Para parar só um escritório, use `pausada`.

**Atualização `20261231150000_reconsulta_termina.sql` (NFC-e e NF-e emitidas):** atualize o robô primeiro (`sudo lotivisse atualizar xml`) e só depois
rode a migração no *SQL Editor*, logo em seguida: até lá, em escritório com 500 notas ou mais, "Consultar de novo" se repete a cada 15 minutos. Na ordem contrária, o robô antigo baixa de novo, e paga de novo, o documento de cada nota que o banco mandar conferir.

## 13. Monitor Fiscal · NF-e (55) emitidas (notas de saída)

O robô descobre as NF-e que a empresa emite pela numeração de cada série, na SVRS, com o certificado A1 da empresa,
e baixa o XML pela chave na API do Meu Danfe (R$ 0,03 na primeira busca de cada nota). O DANFE sai do XML. Hoje
atende o RN. Detalhes: `robo/NFE_EMITIDAS.md`; serviços e chaves: `docs/APIS-E-REQUISITOS.md`.

1. **Banco:** rode no *SQL Editor* `supabase/migrations/20261206120000_monitor_nfe_emitidas.sql` e depois
   `supabase/migrations/20261207120000_nfe_emitidas_xml_qualquer_data.sql` (ou o `schema.sql` inteiro de novo). Cria
   as tabelas `xml_nfe_emit_*` e as funções da fila; não apaga nada.
2. **Portal:** nada novo na Vercel.
3. **Robô:** `git pull`. No `config.json`, em `portal`, ponha `"monitor_nfe_emitidas": true`, e em
   `monitor_nfe_emitidas` ponha `"meudanfe_chave": "<API Key do Meu Danfe>"` (Área do Cliente › API / Integração).
   Reinicie o robô. Nenhuma biblioteca nova. Mantenha créditos no Meu Danfe.
4. **Uso:** em **Monitor Fiscal › NF-e (55) › NF-e Emitidas › Ligar captura de empresa**, informe o CNPJ e a chave (ou
   o XML) de uma NF-e emitida de cada série, do mês atual ou dos 2 anteriores. A empresa precisa do A1 dela (ou da
   matriz) em **Certificados**.
5. **Entrega:** XML e DANFE em `<MMAAAA>/NF-e Emitidas`; no portal, o XML de cada nota e o ZIP da competência.
