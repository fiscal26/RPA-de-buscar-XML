# Monitor Fiscal · NF-e (55) emitidas: notas de saída da empresa

O Monitor Fiscal NF-e já traz as notas de **entrada** (a empresa é destinatária) pela Distribuição DF-e. As notas
que a própria empresa **emite** não vêm por esse caminho: o Ambiente Nacional não entrega ao emitente as notas
que ele mesmo emitiu (NT 2014.002, regra H17: "A NF-e não deve ser disponibilizada para o emitente";
rejeição **641** "NF-e indisponível para o emitente"). Por isso a captura segue o mesmo modelo do NFC-e
(`NFCE.md`): uma nota de referência por série e a numeração percorrida com o certificado A1 da empresa.

## O que funciona e o que ainda depende do teste real (RN)

| Etapa | Serviço | Situação |
|---|---|---|
| Descobrir as notas pela numeração | NFeConsultaProtocolo 4.00 da **SVRS NF-e** (`nfe.svrs.rs.gov.br`), autorizadora da NF-e do RN | Mesmo serviço e mesmo programa da SVRS que já funcionam na NFC-e do RN (613/562 com a chave verdadeira, 217 = número sem nota, 656 = parar). **Falta confirmar com uma NF-e real** (`servidor/testar_nfe_emitidas.py`, passos 1 a 3) |
| Situação e protocolo | O mesmo serviço | Mesmo retorno da NFC-e (100/150 autorizada; 101/151/155 cancelada; 110/301/302/303 denegada) |
| XML autorizado | Consulta completa do **Portal DF-e da SVRS** (`dfe-portal.svrs.rs.gov.br/Nfe/Consulta`), botão "Download Arquivo da NF-e", para quem apresenta certificado digital relacionado com a nota (aviso da SVRS de 07/08/2019). Desde 10/2025 as consultas de pessoa jurídica no portal são feitas com certificado, sem reCAPTCHA | O percurso dentro do portal (formulários e botões) **nunca foi visto com um certificado real**. `nfe_svrs_portal.py` procura o campo da chave, o botão de download, a consulta completa e o acesso com certificado, e só aceita o nfeProc da própria chave, com protocolo de autorização e do mesmo emitente. O passo 4 do script de teste mostra o percurso para ajustarmos. **Teste real de 06/12/2026 (RN): o portal manda para o login gov.br (`sso.acesso.gov.br`, HTTP 400) e o robô não passa.** Próxima tentativa: consulta completa do Portal Nacional (`servidor/testar_nfe_completa_an.py`, abre o navegador com o A1 e anota captcha, login, abas e download) |
| DANFE | Gerado do XML (`pdf_fiscal`, o mesmo do Monitor NF-e) | Pronto |
| Sem XML | — | A nota aparece com chave, situação e protocolo, e o motivo fica em "Sem XML". O escritório pode enviar o XML pela tela |

Alternativa para o XML (fora deste trabalho): se o emissor da empresa colocar o CNPJ do escritório no grupo
**autXML** das notas, o Ambiente Nacional entrega essas notas ao escritório pela Distribuição DF-e, com o A1 do
escritório. Quando a empresa já faz isso, a captura por série serve só para conferir a numeração.

Notas com mais de **180 dias** saem da consulta completa da SEFAZ (fica só o resumo). Com o Meu Danfe (abaixo) o
robô pede o XML de notas de qualquer data; o XML também pode ser enviado pela tela.

## XML pelo Meu Danfe (em uso desde 06/12/2026)

No teste real de 06/12 a API do Meu Danfe trouxe o XML e o PDF de uma nota emitida, só pela chave, e custa
R$ 0,03 na primeira busca de cada chave (bem menos que o Serpro direto, R$ 0,66). É o caminho que o robô usa agora
(`meudanfe.py`):

- `PUT https://api.meudanfe.com.br/v2/fd/add/{chave}` com o cabeçalho `Api-Key`, repetido até a situação sair de
  WAITING/SEARCHING (OK, NOT_FOUND ou ERROR), com pelo menos 1 segundo entre os pedidos da mesma chave (regra do
  Meu Danfe; o robô espera 2). Depois `GET /v2/fd/get/xml/{chave}` devolve o XML.
- O robô só aceita o XML que é o nfeProc autorizado da própria chave e do mesmo emitente. O Meu Danfe remonta o
  XML a partir da base do Serpro (protocolo antes da nota, sem a assinatura digital do emitente); a Dra. Marcella
  decidiu em 06/12/2026 aceitá-lo assim, sem marcação no painel.
- Não paga duas vezes: o robô só pede as autorizadas que ainda não estão na pasta (migração
  `20261207120000_nfe_emitidas_xml_qualquer_data.sql`, que também tira o limite de 180 dias), e o Meu Danfe não
  cobra de novo uma nota que já está em "Minhas NFs".
- API Key inválida, substituída ou sem créditos: a rodada para de pedir as outras notas e o motivo aparece no painel.
- O DANFE continua saindo do XML, pelo gerador do robô (`pdf_fiscal`).

Configuração do robô: `monitor_nfe_emitidas.meudanfe_chave` no config.json (ou a variável `MEUDANFE_API_KEY`, que
vale mais). Sem a API Key, o robô volta a tentar o Portal DF-e da SVRS. Teste local: `servidor/testar_meudanfe.py`.

## Caminho do XML decidido em 06/12/2026: autXML + Serpro (NFE.io)

Testes reais de 06/12: o Portal DF-e da SVRS exige login gov.br e o Portal Nacional pede hCaptcha, que recusa
navegador controlado por programa (e o 2Captcha deixou de oferecer hCaptcha em 2025). O robô não tenta contornar
captcha. A Dra. Marcella escolheu:

| Notas | Caminho | Módulo | Teste local |
|---|---|---|---|
| Novas (depois que o cliente põe o CNPJ do escritório no autXML do emissor) | Distribuição DF-e com o A1 do **escritório**; o Ambiente Nacional entrega o procNFe completo a quem está no autXML (NT 2014.002) | `nfe_autxml.py` (`separar`, `rodada`) | `servidor/testar_autxml.py` |
| Antigas, direto no Serpro (escolha de 06/12 14h) | API Consulta NF-e do Serpro: token OAuth (Consumer Key/Secret) e consulta pela chave; devolve JSON no leiaute da NF-e (não é o XML assinado). Endereços do gateway padrão, ajustáveis por `--base` | `serpro_nfe.py` (`ClienteSerpro.nota`, `resumir`) | `servidor/testar_serpro.py` |
| Antigas (antes do autXML) | Consulta pela chave na NFE.io, base do Serpro (V3 devolve o nfeProc como o Serpro entrega). Cobrada por consulta; só as que estão "sem XML" | `nfeio.py` (`ClienteNfeio.xml`) | `servidor/testar_nfeio.py` |

Segredos: senha do A1 pedida na tela; Chave de Dados da NFE.io na variável `NFEIO_CHAVE`, credenciais do Serpro em
`SERPRO_CONSUMER_KEY`/`SERPRO_CONSUMER_SECRET`, ou na tela. Nada no Git.

Ainda falta (depois do teste real dela): ligar as duas fontes à fila do robô e ao painel (origem da nota: autXML,
Serpro ou enviada), guardar a Chave de Dados cifrada na configuração do escritório e, se o CNPJ do escritório
também estiver no Monitor Fiscal, não gravar as notas do autXML como "recebidas" do escritório.

## Como a busca funciona

Igual ao NFC-e (`nfce.descobrir`): na primeira vez olha `historico` números para trás da referência (padrão 100,
menor que na NFC-e porque a NF-e tem menos notas por dia); depois só para a frente, até `tolerancia` números
seguidos sem nota (padrão 5). Número vago é conferido de novo a cada rodada. A nota de referência precisa ser do
mês atual ou dos 2 anteriores (a série precisa estar em uso). Cada série pode ser pausada na tela.

## Onde ficam os arquivos

`<destino>/Arquivos por empresa v2/portal/<org_UUID>/nfe_emitidas/<cnpj_CNPJ>/<MMAAAA>/NF-e Emitidas/`:
`<chave>.xml` (o XML autorizado, assinado pela SEFAZ) e `<chave>.pdf` (DANFE). No portal, o XML de cada nota
e o ZIP da competência (`NF-e emitidas AAAA-MM.zip`).

## Banco

Migração `web/supabase/migrations/20261206120000_monitor_nfe_emitidas.sql` (espelhada no `schema.sql`):
tabelas `xml_nfe_emit_monitor`, `xml_nfe_emit_series`, `xml_nfe_emit_notas` e as funções
`xml_nfe_emit_pegar_monitor`, `_confirmar`, `_devolver`, `_concluir`, `_consultar_agora`, `_pedir_reconsulta`,
`_resumo`. Mesmo contrato de reserva (`tentativa_id`) do NFC-e. Não mexe nas tabelas do NFC-e nem da NF-e de entrada.

## Configuração (`config.json`)

```json
"monitor_nfe_emitidas": { "ambiente": "1", "intervalo": 2.0, "limite_consultas": 150, "historico": 100,
                          "tolerancia": 5, "xml_por_rodada": 30, "baixar_xml": true, "pdf": true },
"portal": { "monitor_nfe_emitidas": true, "paralelo_nfe_emitidas": 2 }
```

`portal.monitor_nfe_emitidas` vem **desligado** por padrão: ligue depois de rodar a migração.

## Testes

- `python -m pytest -q tests/test_serpro_nfe.py`: token, renovação, 404 e erros do Serpro, com gateway de mentira.
- `python -m pytest -q tests/test_nfe_autxml.py tests/test_nfeio.py`: autXML (separação por cliente, NSU, 656) e
  NFE.io (cabeçalho sem Bearer, 404, mensagens de erro), com serviços de mentira.
- `python -m pytest -q tests/test_nfe_an_consulta.py`: leitura das páginas da consulta completa do Portal Nacional
  (captcha, campo da chave, abas, contagem de produtos), sem levar dados da nota para a tela.
- `python -m pytest -q tests/test_nfe_emitidas.py`: SVRS e portal de mentira (descoberta, 656, XML enviado,
  XML recusado, saída para gov.br, tarefa com o A1 cifrado, gravação no portal).
- `servidor/testar_nfe_emitidas.py --pfx <A1> --chave <NF-e emitida> [--xml]`: teste real, sem portal e sem banco.
