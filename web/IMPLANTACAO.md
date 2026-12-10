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
   volta por aí). Configure `NEXT_PUBLIC_SITE_URL` com a origem HTTPS de cada ambiente que envia
   links de recuperação ou convite, por exemplo `https://xml.lotivisse.com.br`. Use somente o
   endereço base do portal. A recuperação fica indisponível até o endereço e a lista de redirects
   do Supabase estarem configurados.
   O e-mail de redefinição usa o envio do próprio Supabase (poucos por hora); para volume maior, configure
   um SMTP em Authentication > Emails.

## 4. Robô (seu PC)

1. Copie `robo/config.exemplo.json` para `robo/config.json` e preencha:
   - a pasta dos arquivos não precisa ser preenchida: o robô usa **Documentos\RPA XML LotiVisse deste
     computador** (com OneDrive, a pasta Documentos dele). Para outro lugar, acrescente
     `"pastas": {"destino": "D:\\Clientes\\XML"}`. Se o destino não aceitar gravação, escolha outro
     no config.json antes de iniciar o robô;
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

### Cadastro e retomada de acesso

Antes de cadastrar **sem senha provisória**, o portal exige a origem HTTPS válida em
`NEXT_PUBLIC_SITE_URL`, a configuração de envio da Brevo e um `EMAIL_REMETENTE` com formato válido.
A verificação local não comprova que a chave é aceita nem que o remetente foi verificado pelo provedor.
Sem essas pré-condições, nenhum escritório, login ou perfil é criado pelo formulário sem senha.
Com senha provisória, o cadastro continua disponível mesmo sem envio ou origem: passe a senha por
outro meio e confira o aviso na tela. A senha nunca é enviada no e-mail de convite.

Se o envio ou a geração do link falhar depois do cadastro, o cadastro fica salvo e a tela informa
**envio não confirmado**, com o próximo passo: **Equipe > Reenviar convite** ou **Senha > Definir senha**.
O reenvio também atende cadastros antigos; não cria outro usuário nem troca a senha vigente.
O reenvio é do **gestor**, para colaboradores do próprio escritório cujo link venceu ou não chegou, e só
enquanto a pessoa ainda **não entrou** no portal. O administrador não reenvia (usa **Senha** ou orienta o
"Esqueci minha senha"). Quem já criou a senha troca em **Senha** (gestor) ou em "Esqueci minha senha", na tela
de entrada. A tela só diz "Reative o acesso" ou "já entrou" quando o cadastro confirma isso; se a leitura
falhar, avisa que não conseguiu consultar e não envia nada. "Já entrou" vem do último acesso registrado pelo
Supabase Auth; não há campo novo no banco.

O reenvio usa o freio de recuperação existente (2 links por e-mail a cada 15 minutos, **o mesmo limite do
"Esqueci minha senha"**: um reenvio conta como um pedido dessa pessoa). Ao atingir o limite, a tela orienta
aguardar ou definir senha provisória. Diferente do login e do "Esqueci minha senha", que continuam
liberados se o controle falhar, o reenvio **não envia nada** quando o controle de limite está
indisponível: a tela pede para tentar de novo ou definir senha provisória. Esse controle depende da tabela
`xml_tentativas` do `schema.sql`; sem ela, só a senha provisória libera a entrada.
Na tela de entrada, quem pede o terceiro link de "Esqueci minha senha" em 15 minutos vê a orientação de
conferir o spam, aguardar e **falar com o administrador do portal**. A mensagem é a mesma exista ou não a
conta, porque o limite conta qualquer e-mail digitado antes de consultar o cadastro. Para mudar a cota, altere
só o número em `REGRAS` de `web/lib/freio.ts` (sem SQL).
O rótulo **Ativo** significa acesso liberado administrativamente; não confirma entrega de convite
nem criação de senha. Não há migração nem novo estado persistido de ativação neste recorte.

**Gate operacional por ambiente:** conferir origem HTTPS canônica, Site URL e Redirect URLs do Supabase
(incluindo o retorno `/auth/confirmar?proximo=/redefinir-senha` conforme as regras de correspondência
do provedor), validade/expiração dos links, remetente verificado e envio disponível. O fallback nativo
do Supabase precisa de e-mail/SMTP e usa PKCE no mesmo navegador do pedido. Sem Brevo, o cadastro
administrativo exige senha provisória; a recuperação pública pode usar o mecanismo nativo.
Uma confirmação da API de e-mail não comprova recebimento na caixa postal.

Aceite local com serviços simulados: veja [testes de acesso](tests/INTERFACE.md#cadastro-convite-e-recuperação).
Configuração real e entrega externa devem ser verificadas separadamente antes da integração autorizada.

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
     Na primeira vez, saem os alertas de todos os MEIs que já estão perto ou acima do limite.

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
