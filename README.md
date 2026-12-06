# LotiVisse XML — robô de notas fiscais (SEFAZ-PB e NFS-e do Portal Nacional)

Robô que entra no **ATF da SEFAZ-PB com o login do contador**, pesquisa cada empresa pela
**inscrição estadual** e salva numa pasta do seu computador os XML da competência e os PDF de
faturas, extrato de pagamentos, omissão e inadimplência e certidão de débitos. As **NFS-e** (emitidas
e recebidas, com o relatório de retenções) vêm pela API oficial do **Portal Nacional**, com o certificado
A1 da empresa: veja `robo/NFSE.md` e a seção 11 do `web/IMPLANTACAO.md`. O **Monitor Fiscal** traz as NF-e destinadas
(`robo/NFE.md`) e as **NFC-e emitidas** pela numeração das séries, com DANFE, DANFC-e e XML de importação
(`robo/NFCE.md` e a seção 12 do `web/IMPLANTACAO.md`).

**Instalação VPS existente (Hostinger, Ubuntu):** configuração atual em `servidor/LEIAME.md`.
A atualização dessa instalação e da cópia para o Drive será preparada na etapa operacional;
a integração desta branch ainda não está ativada.

Nesta branch, ATF/MEI e NFS-e usam identidade por escritório; o Monitor Fiscal ainda
aguarda sua etapa de integração. A ativação Windows/VPS, Drive e Domínio depende
das validações de implantação do [plano de integração](docs/planos/integracao-isolamento-escritorios.md).

```text
<destino>/Arquivos por empresa v2/
  portal/org_<uuid>--<rotulo>/
    sefaz_pb/ie_<inscricao>--<rotulo>/
      empresa.json
      092026/<servico>/              ZIP/XML, PDFs dos serviços e PDFs das notas
      Dossiê MEI/                   Faturamento MEI 2026.json e .xlsx
    nfse_nacional/cnpj_<cnpj>--<rotulo>/
      empresa.json
      092026/                       XML/PDF individuais, lotes mensais e retenções
  local/contexto_<uuid>--<rotulo>/   contexto persistente do modo local
  _cache/                          cópia incremental da NFS-e por escritório/CNPJ
  _caixas_atf/                      reserva do login enquanto a resposta está pendente
  _travas/                         proteção das operações nos arquivos
  _sem_empresa/                    anexos de outra empresa/período, por contexto e execução
  _nao_identificados/               originais que precisam de conferência
  _relatorios/                     resultado do modo local, por contexto e execução
  _diagnostico/                    telas e passos, por contexto e execução
```

O nome e o código são rótulos; a identidade usa o UUID completo do escritório e o
seu documento fiscal. Novas competências usam **MMAAAA**. Uma competência existente
em **AAAA-MM** continua no mesmo caminho; encontrar os dois formatos interrompe a
operação para conferência. Nenhuma pasta anterior é importada, movida ou apagada.

Um ZIP cujas notas pertencem ao mesmo destino permanece intacto. ZIPs mistos são
separados pelo conteúdo, e o original fica em conferência quando não pode ser
publicado inteiro para um destino válido. Totais e PDFs consideram somente as
notas atribuídas à empresa/tipo, sem duplicar receita em consultas repetidas.
Detalhes de reserva, histórico MEI e recuperação: [robo/ATF.md](robo/ATF.md).

O robô é ativado pelo **portal web**: o cliente envia a planilha modelo na área de agendamento,
escolhe a competência e o horário, e o robô no seu PC executa.

| Peça | Onde roda | Pasta |
|---|---|---|
| Portal LotiVisse XML (login, agendamento, acompanhamento) | Vercel + Supabase próprio, em `xml.lotivisse.com.br` | `web/` |
| Robô (ATF, download, organização das pastas) | Seu PC, com o Chrome | `robo/` |
| Planilha modelo | Portal e robô | `modelos/modelo_empresas_sefaz_pb.xlsx` |

Passo a passo de implantação: **[web/IMPLANTACAO.md](web/IMPLANTACAO.md)**.

Serviços externos, APIs, chaves de configuração e migrações: [docs/APIS-E-REQUISITOS.md](docs/APIS-E-REQUISITOS.md).

## Planilha modelo

O modelo já vem com **X** em todas as opções (ATIVA e serviços) nas linhas 2 a 101: o cliente
preenche só os dados das empresas. Linha sem dados de empresa é ignorada. As colunas são achadas
pelo nome do cabeçalho. O robô de XML usa:

| Coluna | Uso |
|---|---|
| ATIVA | X (ou S, ou em branco) = ativa; N = ignorada |
| ID, ID_FILIAL | códigos do escritório; o ID entra no nome da pasta |
| CNPJ | opcional; ajuda a conferir os XML |
| INSCRICAO ESTADUAL | **obrigatória**: é por ela que o ATF pesquisa (dígito verificador da PB conferido) |
| NOME FANTASIA | nome da pasta |
| LOGIN, SENHA | acesso do contador ao ATF. A senha só precisa vir uma vez por login |
| NF-e Saida, NF-e Entrada, NFC-e | **X** (ou S, SIM) = baixar esse XML; apagar o X = não baixar |
| CT-e | **X** = baixar o XML dos CT-e em que a empresa é **remetente** e em que é **destinatária** (duas consultas, duas pastas) |
| Download Faturas, Extrato de Pagamentos, Omissão e Inadimplência, Certidão de Débitos, Conferência Cartão de Credito | **X** = emitir o PDF desse serviço |
| Dossiê MEI | **X** = entradas e saídas do mês (aba Docs fiscais do dossiê). O robô confere o *Optante SIMEI* na Identificação: quem não é MEI fica de fora |

## Serviços com PDF na hora (gravações de 18/10/2026)

Feitos na mesma sessão do login do contador, **enquanto o ATF prepara os XML** (não usam Minhas
Mensagens). Cada tela é aberta pelo campo **Função** do topo (como na gravação) ou, se não der, pelo
endereço direto; a IE vai no Número, **Pesquisar** confere a empresa (sem nome = IE não existe no ATF).

| Serviço | Função | O que o robô faz |
|---|---|---|
| Faturas | ARR_278 (Emissão de DAR > Lançamentos Espontâneos) | *Avançar*; marca **todos** os lançamentos, menos os *DIFERIDO - VALOR MINIMO* (o ATF não emite); Tipo de Emissão como vier (PIX); *Emitir*. Sem lançamento (aviso "Não existem ocorrências de lançamentos"): "não existem débitos em aberto" |
| Extrato de Pagamentos | ARR_087 | Período de Pagamento do **1º ao último dia** da competência, Tipo de Imposto *Todos*, *Consultar* |
| Omissão e Inadimplência | COB_187 | *Consultar*: o **PDF completo** (todas as páginas) |
| Certidão de Débitos | DIA_061 | *Submeter* (com o login, como em todo o robô) |
| Dossiê MEI | DEC_381 (a mesma consulta do cartão) | Lê *Optante SIMEI* e *Início atividade* na Identificação (SIMEI NÃO = "não é MEI", nada é consultado) e a tabela **Totais docs fiscais eletrônicos** da aba Docs fiscais (DEC_382): NFEs, NFAEs, NFCEs, NF Avulsa ATF e BPe, com Qte. e valor de Entradas e Saídas, os TOTAIS e o Cartão. **Todas as linhas são guardadas, mesmo zeradas** ("---" = não se aplica); o mês sem quantidade nem valor fica **sem movimento**. **Notas e cartão são acompanhados separados** (o cartão pode estar ou não dentro das notas): cada um com o seu acumulado no ano e a sua % do limite — R$ 81.000,00, ou R$ 6.750,00 por mês de atividade no ano de início (LC 123/2006, art. 18-A, §§ 1º e 2º). **Cliente novo:** na competência, o robô busca também os meses do ano que ainda não estão no acompanhamento (de janeiro, ou do início da atividade, até a competência), na mesma tela, só trocando o período; `--mei-ano` busca o ano todo de novo. Vai para `Dossiê MEI/Faturamento MEI <ano>.json` e para a planilha do ano (abas *Faturamento*, *Por documento* e *Tabela do ATF*) |
| Conferência Cartão de Crédito | DEC_381 (Dossiê do Contribuinte) | IE, *Consultar*, aba **Docs fiscais**, período do 1º ao último dia, *Consultar*; clica em **"- Cartão:"**, que abre uma janela nova (*Detalhamento por Administradora*), e salva essa página em PDF. Cartão com 0 / 0,00 (ou sem o link): "não existem operações com cartão no período", sem abrir a janela |

O ATF mostra o PDF no visualizador do Chrome; o robô guarda o arquivo antes de ele ir para a tela e
fecha as janelas que o ATF abrir. Se vier ZIP, fica ZIP. Rodar de novo guarda o arquivo novo ao lado
("(2)"), sem repetir arquivo igual.

## Roteiro no ATF

O ATF **não entrega o XML na hora**: a consulta com *Tipo de Exibição = XML* gera, minutos depois,
uma mensagem com o anexo em **Minhas Mensagens** (sino do topo; SEG_064). Por isso o robô trabalha
em **rodadas de um login** (até 15 empresas):

1. **Login** (Usuário, Senha, *Avançar*) com o login do contador, uma vez para a rodada inteira.
2. **Envia as consultas**, uma por empresa e por XML marcado:
   - *NF-e Saída / Entrada:* menu *NF-e* > *Consulta NF-e por Emitentes/Destinatários* (FIS_1322).
     *Limpar*; *Data de Emissão* do 1º ao último dia da competência; IE no bloco **Emitente** (saída)
     **ou** **Destinatário** (entrada), nunca nos dois; **Pesquisar** do bloco (o nome da empresa
     precisa aparecer; se não aparecer, a IE não existe no ATF e a empresa fica com erro);
     *Tipo de Exibição* = XML; *Consultar*. O ATF responde "O resultado será enviado para sua caixa
     de mensagens do ATF".
   - *NFC-e:* menu *NFC-e* > *Consulta por Emitente* (FIS_1484), IE no bloco **Emitente**, mesmo final.
   - *CT-e:* Função **FIS_1192** (*Consulta Genérica de Conhecimentos de Transporte Eletrônicos*), Data
     inicial/final, IE no bloco **Remetente** numa consulta e no **Destinatário** em outra (um bloco por vez),
     Formato XML, *Consultar*.
     A resposta vem em Minhas Mensagens com 4 filhas; a do clipe traz o "Arquivo Compactado XML CTe".
3. **Recolhe as mensagens** (sino; SEG_064). Cada consulta gera **3 mensagens** no mesmo segundo; só a
   final ("Tarefa executada com sucesso") importa: com o anexo *"Dados referentes ao ano de ..."* (o
   XML) ou sem anexo (= não existem dados no período). O robô abre as mensagens enviadas **depois do
   clique em Consultar** (hora do próprio ATF), baixa o anexo e volta pelo *Voltar*. A caixa só pode
   ser consultada de 1 em 1 minuto: o robô espera 65 s entre uma leitura e outra.
   **Até 3 leituras por rodada:** se a mensagem com o XML não aparecer, a rodada fica pendente e o robô
   **segue para as próximas tarefas**. No final ele lê a caixa **mais uma vez** para as pendentes (uma
   enquanto houver pendência, outra rodada do mesmo login é bloqueada pela reserva da caixa). Se
   mesmo assim faltar, o robô **para de vez**, com tudo o que funcionou salvo (no portal, essas tarefas
   ficam "Baixando…" até essa última leitura).
4. **Distribui pelo conteúdo:** as mensagens têm todas o mesmo assunto e chegam fora de ordem, então cada
   XML vai para a empresa pela IE/CNPJ de dentro dele (emitente → NF-e Saída/NFC-e; destinatário →
   NF-e Entrada). Uma venda entre duas empresas da rodada vai para as duas. Resposta de outra
   competência ("Período solicitado") é ignorada; XML de empresa fora da rodada (consulta feita à mão
   no mesmo login) vai para `_sem_empresa` e não conta como resposta.
5. **ATF lento:** se Minhas Mensagens não abrir, o robô espera 30 s e tenta de novo; depois de
   **3 tentativas** ele anuncia o erro e **para**, salvando antes o que já tinha sido baixado
   (as tarefas em andamento e a reserva ficam para conferência antes da retomada).
6. Empresa/tipo sem XML: **Sem notas** exige ausência confirmada no HTML ou numa resposta válida.
   Anexo ausente/ilegível não comprova ausência de notas: fica como erro de conferência.
   Se nem a leitura final trouxer a resposta, o resultado indica erro e a reserva permanece.

**Proteção do login do contador:** se o ATF recusar um login, o robô não tenta de novo com a mesma
senha nas outras empresas (tentativas repetidas podem bloquear o acesso). Elas ficam como
"Login recusado" até a senha ser atualizada.

Se alguma etapa não for reconhecida, o robô salva um pacote de diagnóstico e passa ao **modo
assistido**: você conclui no Chrome e ele captura o arquivo baixado.

## Segurança das senhas do ATF

- O portal **cifra a senha assim que lê a planilha**, com a chave pública do robô (RSA-OAEP 3072).
- No banco fica só a versão cifrada, uma por login. O navegador nem consegue ler essa coluna.
- **Só o robô, no seu PC, tem a chave privada** (`robo/chaves/robo_privada.pem`, fora do Git).
  A senha não vai para logs nem para o diagnóstico.
- Ao trocar de login, o robô sai do ATF e apaga os cookies da SEFAZ-PB.

Faça uma cópia de segurança da chave privada: sem ela, as senhas precisam ser enviadas de novo.

## Robô: instalação e uso

No Prompt de Comando do Windows, a partir da raiz do repositório:

```cmd
py -m venv .venv
.venv\Scripts\python.exe -m pip install -r robo\requirements.txt
if not exist robo\config.json copy robo\config.exemplo.json robo\config.json
```

Preencha o endereço e a chave do Supabase em `robo/config.json`. Na primeira instalação,
gere as chaves com `.venv\Scripts\python.exe robo\robo_xml.py --gerar-chaves`.

```cmd
robo\abrir_chrome.bat
robo\iniciar_robo.bat --conferir-banco
robo\iniciar_robo.bat --confirmar-banco https://SEU-PROJETO.supabase.co
```

Confira se o endereço mostrado é o do projeto de XML esperado e substitua
`SEU-PROJETO` pelo identificador desse projeto. Deixe a janela do robô aberta.

**Teste sem o portal**, direto da planilha (bom para a calibração):

```cmd
.venv\Scripts\python.exe robo\robo_xml.py --local empresas.xlsx --competencia 09/2026
.venv\Scripts\python.exe robo\robo_xml.py --local empresas.xlsx --competencia 01/2026-09/2026
.venv\Scripts\python.exe robo\robo_xml.py --local empresas.xlsx --competencia 09/2026 --mei-ano
```

Gera um relatório em `<destino>/_relatorios/`.

### Gravador de passos (para ajustar o robô à tela real)

Se o robô travar numa tela, grave você mesmo o caminho:

1. Abra o Chrome pelo `abrir_chrome.bat`.
2. Rode `gravar_passos.bat` (ele pergunta o nome do serviço) ou `py robo_xml.py --gravar faturas`.
3. No Chrome, faça o caminho completo no ATF: login, NF-e, a consulta (datas, IE, Pesquisar, XML,
   Consultar), Minhas Mensagens, abrir a mensagem e baixar o anexo.
4. Volte ao PowerShell e aperte **Ctrl+C**. Fica um arquivo só, `robo/gravacoes/gravacao_<serviço>_<data>.zip`,
   com os passos, um print de cada tela visitada e os arquivos baixados.

O arquivo traz cada clique e campo preenchido com o endereço exato do elemento na página e a lista de
campos de cada tela. **A senha não é gravada** (aparece como `***`). Com ele, o robô passa a repetir
exatamente os seus passos. O arquivo que você baixar durante a gravação (o XML) também fica nessa pasta:
com o Chrome ligado à automação, o download iria para uma pasta temporária e sumiria.

### Como o ATF é por dentro (da gravação de 17/10/2026)

- Login: `SEGf_Login.jsp`, campos `edtNoLogin` (#login) e `edtDsSenha` (#senha), botão `btnAvancar`.
- O ATF é dividido em quadros: cabeçalho (`cabecalho.htm`, botões "Mensagens" e "Encerrar Sessão"),
  menu (`SEGf_Menu.jsp`) e conteúdo.
- Consulta NF-e: `fis/FISf_ConsultarNFeXml2.do?limparSessao=true` — `edtDtInicial`, `edtDtFinal`,
  `cmbTpDoccmpEmit`/`cmbTpDoccmpDest`, `cmbTpExibicao` (HTML/TXT/XML) e `btnConsultar` (#btnConsulta, com reCAPTCHA).
  O Número, o Pesquisar e o Nome/Razão Social de cada bloco ficam num **quadro próprio**:
  `componentes/CodDescLstBS.jsp?id=FISf_ConsultarNFeXml2_cmpEmit` (ou `_cmpDest`), com
  `hidNrDocumentocmpEmit`, `btnPesquisar` e `hidNoHumanoInstcmpEmit`.
- Minhas Mensagens: `seg/SEGf_MinhasMensagens.do`. Cada consulta é uma mensagem **mãe**
  (`javascript:abrirFilhas('<id>',3)`, "(3 Mensagens)") com 3 **filhas**; a filha final abre em
  `SEGf_LerMensagem.do?hidsqMensagem=<filha>&sqMensagemPai=<mãe>` e tem o anexo
  `javascript:mostrarArquivo(0)` ("Dados referentes ao ano de ..."). A filha com anexo tem o ícone de
  clipe: o robô abre só ela. Sem anexo, a filha final diz "Mensagem: Nenhum registro satisfaz a
  pesquisa." (sem notas na competência) e o robô para de abrir as demais.

### Diagnóstico

Quando uma etapa não é reconhecida, o robô salva em `<destino>/_diagnostico/` uma pasta com
`tela.png`, `campos.txt` (campos, botões, opções e links, **sem valores digitados**), `texto.txt`
e `log.txt`. É com esse pacote que ajustamos o roteiro.

## Situação do piloto

- [x] Planilha modelo do escritório, lida igual no portal e no robô
- [x] Portal: login, agendamento por competência e horário, acompanhamento, cancelamento, empresas e logins
- [x] Banco próprio: fila com agendamento futuro, agrupamento por login, regras de acesso por cliente
- [x] Robô: login do contador, telas FIS_1322 e FIS_1484, blocos Emitente/Destinatário, captura do download, modo assistido
- [x] Fluxo de Minhas Mensagens: consulta com Tipo de Exibição XML, recolha dos anexos, distribuição pelo conteúdo
- [x] Roteiro conferido com as telas reais: login, consulta, aviso do Consultar, Minhas Mensagens e Ler Mensagem
- [x] Faturas, extrato de pagamentos, omissão e inadimplência e certidão de débitos (pelas gravações)
- [ ] **Primeira rodada no ATF real** dos 4 serviços de PDF
- [x] Primeira rodada no ATF real dos XML (NF-e e NFC-e)

## Testes

Na raiz do repositório, com a `.venv` preparada. Use uma pasta temporária curta e
exclusiva; os testes de caminhos mantêm o limite operacional do Windows.

```powershell
$base = Join-Path $env:TEMP ('at-' + [guid]::NewGuid().ToString('N').Substring(0, 6))
.\.venv\Scripts\python.exe -B -m pytest -q --basetemp $base robo/tests
```

Para incluir Chrome no Windows, configure `CHROME_TESTE` com o caminho do executável.
O teste abre um perfil descartável, sem interface, e um servidor ATF somente local.

Inclui um **ATF simulado** num Chrome de verdade, com o menu, as telas FIS_1322/FIS_1484, os blocos
Emitente/Destinatário (recusa os dois juntos) e a entrega atrasada em Minhas Mensagens, fora de ordem,
com mensagem antiga e consulta manual de outra empresa no meio. Prova também que a rodada usa um login
só e que uma senha recusada não é tentada de novo.
