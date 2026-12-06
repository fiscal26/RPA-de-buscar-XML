# LotiVisse XML: serviços externos, APIs e o que o sistema precisa para funcionar

Referência única dos serviços que o portal (`web/`) e o robô (`robo/`) usam, das chaves de configuração e dos passos
de implantação. Situação em 06/12/2026. Detalhes de cada módulo nos `.md` citados em cada linha.

## 1. Documentos fiscais que o sistema captura

| Documento | Lado | Como o robô obtém | Certificado / login | Detalhes |
|---|---|---|---|---|
| NF-e (55) **recebidas** (destinadas) | Entrada | Distribuição DF-e do Ambiente Nacional (`NFeDistribuicaoDFe`) e Ciência da Operação (`NFeRecepcaoEvento4`) | A1 da empresa | `robo/NFE.md` |
| NF-e (55) **emitidas** (saída) | Saída | Descoberta pela numeração de cada série na SVRS (`NfeConsultaProtocolo4`) e XML pela chave na **API do Meu Danfe** | A1 da empresa (SVRS) + API Key do Meu Danfe | `robo/NFE_EMITIDAS.md` |
| NFC-e (65) emitidas | Saída | Descoberta pela numeração na SVRS NFC-e e DANFE da consulta pública da SEFAZ-RN (captcha numérico pelo 2Captcha) | A1 da empresa + chave do 2Captcha | `robo/NFCE.md` |
| NFS-e | Entrada e saída | API do ADN (Portal Nacional da NFS-e) | A1 da empresa | `robo/NFSE.md` |
| NF-e, NFC-e, CT-e, faturas, extrato, omissão, certidão, Dossiê MEI | PB | ATF da SEFAZ-PB (navegador Chrome) | Login e senha do contador no ATF | `robo/ATF.md` |

## 2. Serviços e APIs externos

### Usados pelo robô (VPS)

| Serviço | Endereço | Para quê | Credencial | Custo |
|---|---|---|---|---|
| Ambiente Nacional da NF-e | `www1.nfe.fazenda.gov.br` (Distribuição DF-e), `www.nfe.fazenda.gov.br` (eventos) | NF-e recebidas, Ciência da Operação | A1 da empresa (TLS mútuo) | Grátis; limite de 20 consultas/hora por CNPJ (656 = esperar 1 hora) |
| SVRS NF-e | `nfe.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx` | Descobrir as NF-e emitidas (613 devolve a chave verdadeira) e consultar situação/protocolo | A1 da empresa | Grátis |
| **Meu Danfe (API v2)** | `api.meudanfe.com.br/v2` | XML da NF-e emitida pela chave (`PUT fd/add/{chave}` até OK, depois `GET fd/get/xml/{chave}`); cabeçalho `Api-Key` | API Key (Área do Cliente › API / Integração) | R$ 0,03 na primeira busca de cada chave; a mesma chave não é cobrada de novo. Créditos pré-pagos |
| SVRS NFC-e | `nfce.svrs.rs.gov.br` | Descobrir as NFC-e emitidas | A1 da empresa | Grátis |
| Consulta pública NFC-e RN | `nfce.sefaz.rn.gov.br` | DANFE e itens da NFC-e | — | Grátis |
| 2Captcha | `2captcha.com` | Captcha numérico da consulta pública da NFC-e | Chave da API do 2Captcha | Pago por captcha |
| ADN · NFS-e | `adn.nfse.gov.br` | NFS-e emitidas e recebidas, DANFSe | A1 da empresa | Grátis |
| ATF SEFAZ-PB | `www4.sefaz.pb.gov.br` | Serviços da PB | Login/senha do ATF (cifrados pelo portal) | Grátis |
| Supabase | `supabase_url` do portal | Filas, resultados, certificados cifrados | `chave_service_role` | Plano do Supabase |
| Google Drive (rclone) | — | Cópia dos arquivos a cada 10 minutos (`servidor/drive.sh`) | Conta Google configurada no rclone | — |

**Ficam de reserva (código e teste local prontos, não ligados ao robô):** API Consulta NF-e do Serpro
(`robo/serpro_nfe.py`, `servidor/testar_serpro.py`, ~R$ 0,66 por consulta, devolve JSON), Consulta Irrestrita da NFE.io
(`robo/nfeio.py`, `servidor/testar_nfeio.py`) e autXML com o A1 do escritório (`robo/nfe_autxml.py`,
`servidor/testar_autxml.py`, entrega o XML original e assinado das notas novas em que o cliente põe o CNPJ do escritório
no autXML).

### Usados pelo portal (Vercel)

| Serviço | Para quê | Variável de ambiente na Vercel |
|---|---|---|
| Supabase | Banco, login, regras por escritório | `NEXT_PUBLIC_SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY` |
| Brevo | E-mails (alertas MEI, convites) | `BREVO_API_KEY`, `EMAIL_REMETENTE`, `EMAIL_REMETENTE_NOME` |
| CNPJá (API aberta) | Dados cadastrais e MEI pelo CNPJ | — |
| Cron da Vercel | Alertas diários | `CRON_SECRET` |
| Cifragem das senhas | O portal cifra senhas e certificados com a chave pública do robô | `XML_CHAVE_PUBLICA` |
| Site | Endereço e verificação do Google | `NEXT_PUBLIC_SITE_URL`, `GOOGLE_SITE_VERIFICATION` |
| Ampliação para outras UFs (seção 8) | Estados da SVRS aceitos no cadastro, além do RN | `NFE_EMITIDAS_UFS_LIBERADAS`, `NFCE_UFS_LIBERADAS` (vazias = só o RN) |

## 3. Configuração do robô (`config.json` na VPS, fora do Git)

| Seção · chave | O que é |
|---|---|
| `portal.supabase_url`, `portal.chave_service_role`, `portal.nome_robo` | Conexão com o portal |
| `portal.filas` | Filas atendidas (`sefaz`, `nfse`) |
| `portal.monitor_nfe` / `monitor_nfce` / `monitor_nfe_emitidas` | Liga cada Monitor Fiscal (`true`/`false`) |
| `portal.paralelo_*` | Quantas empresas ao mesmo tempo em cada fila |
| `chaves.privada` | Chave privada que abre senhas e certificados cifrados pelo portal |
| `monitor_nfce.doiscaptcha_chave` | Chave da API do 2Captcha |
| **`monitor_nfe_emitidas.meudanfe_chave`** | **API Key do Meu Danfe.** A variável de ambiente `MEUDANFE_API_KEY`, se existir, vale mais. Sem ela, o robô tenta o Portal DF-e da SVRS, que pede login gov.br e hoje não entrega o XML |
| `monitor_nfe_emitidas.ufs_liberadas`, `monitor_nfce.ufs_liberadas` | Estados da SVRS atendidos além do RN (seção 8). Vazio = só o RN. Sigla que não usa a SVRS impede o robô de iniciar, com a lista das aceitas |
| `monitor_nfe_emitidas.xml_por_rodada`, `intervalo_meudanfe`, `historico`, `tolerancia`, `pdf` | Ritmo e limites da captura das emitidas |

Segredos (senha do A1, API Keys, chave do 2Captcha) nunca vão no chat nem no Git. Nos testes locais, o script pede na
tela (sem mostrar) ou lê de uma variável de ambiente.

## 4. Banco (Supabase)

Rodar no SQL Editor, nesta ordem, as migrações que ainda não foram aplicadas (ou o `web/supabase/schema.sql` inteiro,
que pode ser rodado de novo sem perder dados):

1. `20261202120000_monitor_nfce.sql`: Monitor NFC-e.
2. `20261206120000_monitor_nfe_emitidas.sql`: tabelas `xml_nfe_emit_*` e funções da fila das NF-e emitidas.
3. `20261207120000_nfe_emitidas_xml_qualquer_data.sql`: o robô passa a pedir o XML das emitidas de qualquer data (antes,
   só 180 dias). Nota que já tem XML na pasta não é pedida de novo, então não é paga duas vezes.
4. `20261207130000_saldos_api.sql`: painel de saldos das APIs pagas.

## 5. Novidades de 06/12/2026: NF-e (55) emitidas

- **Descoberta:** a SVRS não lista as notas de um CNPJ, então o robô parte de uma nota de referência de cada série e
  testa os números seguintes (e 100 para trás na primeira vez). Teste real com o A1 de um cliente do RN: 26 notas achadas.
- **XML:** o Ambiente Nacional recusa entregar ao emitente as próprias notas (rejeição 641), o Portal DF-e da SVRS pede
  gov.br e o Portal Nacional pede hCaptcha. O caminho escolhido foi a API do Meu Danfe: R$ 0,03 por nota, só a chave.
- **O XML do Meu Danfe é remontado** a partir da base oficial (Serpro): traz a nota completa e o protocolo de
  autorização, mas o protocolo vem antes da nota e **não há a assinatura digital do emitente**. A Dra. Marcella decidiu
  aceitar assim, sem marcação no painel. O robô confere a chave, o protocolo (100/150) e o CNPJ do emitente.
- **DANFE:** gerado pelo robô a partir do XML (`pdf_fiscal`), sem custo.
- **Erros:** API Key inválida ou substituída, ou créditos esgotados, param os downloads da rodada e o motivo aparece
  no painel. Nota não encontrada, ou busca que não terminou, fica para a próxima rodada.
- **Painel:** Monitor Fiscal › NF-e (55) › abas Recebidas e Emitidas. Cada empresa mostra séries, notas, situação, XML,
  DANFE e o ZIP da competência.
- **Testes locais no Windows:** `servidor/testar_meudanfe.py --chave "chave1,chave2"`. No PowerShell, as chaves vão
  entre aspas. Guia: `como-testar-no-windows.md` nos arquivos do projeto.

## 6. Painel de saldos das APIs pagas (acesso de administrador)

Na Visão geral, o administrador vê o saldo de cada API paga; quando algum precisa de atenção, aparece um aviso na faixa
do robô que leva aos cartões.

| Serviço | Como o saldo chega | Alerta |
|---|---|---|
| Meu Danfe | Não há consulta de saldo na API. O robô grava os XML baixados no mês (estimativa: R$ 0,03 cada) e o aviso de créditos esgotados (402) ou de API Key recusada | "Créditos esgotados" ou "Precisa de atenção" |
| 2Captcha | O robô lê o saldo a cada 30 minutos (`res.php?action=getbalance`), se `monitor_nfce.doiscaptcha_chave` estiver no config.json | Baixo abaixo de US$ 3; esgotado até US$ 0,05; sem leitura há 2 h = robô parado |
| Brevo | O portal lê `GET /v3/account` com a `BREVO_API_KEY`, só no servidor | Baixo abaixo de 50 envios |

Banco: migração `20261207130000_saldos_api.sql` (tabela `xml_api_saldos`, só o administrador lê; só o robô grava, pela
função `xml_api_registrar_saldo`). Código: `web/lib/saldos-api.ts`, `web/app/painel/SaldosApi.tsx`,
`robo/robo_xml.py` (`registrar_saldos`, `registrar_uso_meudanfe`).

## 7. Ajustes visuais de 06/12/2026 (PR #72): o que foi feito e como

Capturas (dados fictícios da bateria de testes) em `docs/capturas/2026-12-06/`.

| O que mudou | Como foi feito | Captura |
|---|---|---|
| Agendamentos: o botão "i" no fim da linha virou a seta ">" da seleção de empresas do Monitor NFC-e. A lista do Monitor NF-e (recebidas) ganhou a mesma seta | `web/app/painel/agendamentos/page.tsx` e `web/app/painel/monitor/TabelaMonitor.tsx` passaram a usar o ícone `seta` com a classe `botao secundario botao-icone` (área de toque de 44 px) e a dica "Ver detalhes" / "Ver notas". O ícone `info`, sem uso, saiu de `web/components/Icones.tsx` | `agendamentos-claro.png`, `agendamentos-escuro.png` |
| Menu lateral com ícones no estilo do símbolo LV (opção B, escolhida entre três propostas em `icones-menu-opcoes.png`) | `Icones.tsx` ganhou o conjunto `marca` (formas cheias e retas) e `<Icone variante="marca">`; `MenuLateral.tsx` usa essa variante. As cores vêm só dos tokens `--logo-l` (petróleo do "L") e `--logo-seta` (ocre do "V"), em `web/app/globals.css`, com estados de foco, passagem do mouse e página atual nos temas claro e escuro | `menu-claro.png`, `menu-escuro.png` |
| Painel de saldos das APIs pagas (seção 6) | Robô grava pela função `xml_api_registrar_saldo`; o portal lê a tabela `xml_api_saldos` (só administrador) e o Brevo no servidor. Cartões com estados suficiente, baixo, esgotado, precisa de atenção e sem leitura; aviso na faixa do robô leva à seção `#saldos`, no fim da Visão geral, para não empurrar os agendamentos para fora da tela | `saldos-claro.png`, `saldos-escuro.png` |

Método: testes escritos antes do código (TDD); conferência na bateria de interface (`test:interface`, 26 verificações:
seta, ícones, cartões, alerta, toque de 44 px, sem rolagem lateral em 390 px) e capturas em 2x nos dois temas.

## 8. Ampliação para os demais estados da SVRS (preparada, desligada)

Pronta desde 06/12/2026, para ligar depois que o RN estiver validado na main. Sem configuração, nada muda: só o RN.

**Estados autorizados pela SVRS** (a consulta da numeração só existe nela; NF-e e NFC-e são listas diferentes):

| Documento | Estados na SVRS | Fora da SVRS |
|---|---|---|
| NF-e (55) | AC, AL, AP, CE, DF, ES, PA, PB, PI, RJ, RN, RO, RR, SC, SE, TO (16) | AM, BA, GO, MG, MS, MT, PE, PR, RS e SP (próprias); MA (SVAN) |
| NFC-e (65) | as 16 da NF-e + BA, MA e PE (19) | AM, GO, MG, MS, MT, PR, RS e SP |

Fontes: página oficial de serviços da NFC-e da SVRS (dfe-portal.svrs.rs.gov.br/Nfce/Servicos), que lista como
autorizadoras próprias da NFC-e AM, GO, MS, MT, PR, RS e SP; a tabela de autorizadores da biblioteca NFePHP
(sped-nfe, `storage/autorizadores.json`) para as demais. A página oficial da NF-e (nfe.fazenda.gov.br) é bloqueada na
nuvem: conferir a UF lá antes de ligar. MG ficou fora da NFC-e porque as duas fontes divergem.

**Como ligar um estado** (ex.: PB), nas duas pontas:
1. Vercel: `NFE_EMITIDAS_UFS_LIBERADAS=PB` (ou `NFCE_UFS_LIBERADAS=PB`) e novo deploy. O cadastro passa a aceitar a chave
   da PB e a mensagem de UF não atendida lista os estados ligados.
2. VPS: `"ufs_liberadas": ["PB"]` em `monitor_nfe_emitidas` (ou `monitor_nfce`) no config.json e reiniciar o robô.
3. Testar com uma empresa real do estado antes de ligar o próximo.

**O que funciona fora do RN:**
- NF-e emitidas: tudo (numeração e situação na SVRS; XML pelo Meu Danfe, que é nacional; DANFE gerado do XML).
- NFC-e: chave, situação e protocolo. O DANFE e o XML de importação dependem da consulta pública com captcha, que hoje
  existe só para a SEFAZ-RN; fora do RN o robô avisa na mensagem e não tenta.

Código: `robo/nfce.py` (`SVRS_NFE`, `SVRS_NFCE`, `ufs_atendidas`), `robo/config.py` (`_conferir_ufs`),
`web/lib/ufs-svrs.ts`. Testes: `robo/tests/test_ufs_svrs.py`, `web/tests/ufs-svrs.test.cjs`.

## 9. Pendências conhecidas

- Ciência da Operação: `CERTIFICATE_VERIFY_FAILED` em `www.nfe.fazenda.gov.br` (falta cadeia ICP-Brasil na VPS); notas
  recebidas ficam "Só resumo".
- Monitor Fiscal das recebidas (`nfe.monitorar`) para de ler a fila quando o 137 vem no meio dela.
- A1 do escritório (usado no autXML) vence em 22/12/2026.
- NF-e e NFC-e emitidas atendem hoje só o RN; os demais estados da SVRS estão prontos e desligados (seção 8).
