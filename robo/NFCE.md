# Monitor Fiscal · NFC-e (65): cupons de venda emitidos

Nenhum serviço da SEFAZ lista as NFC-e de um CNPJ. O robô descobre as notas de cada série pela numeração, com o
certificado A1 da própria empresa (ou o da matriz), confere a situação de cada uma e, se a empresa quiser, baixa o
DANFE da consulta pública e monta o DANFC-e de bobina e o XML de importação para o sistema contábil.

Primeiro caso validado: RN (autorizador SVRS), em 30/11 e 01/12/2026, com o emissor Softcom. As demais UFs da
SVRS estão prontas e desligadas (`monitor_nfce.ufs_liberadas`); fora do RN vêm chave, situação e protocolo, sem DANFE.
Veja a seção 8 de `docs/APIS-E-REQUISITOS.md`.

## Serviços usados

| Serviço | Endereço | Para quê |
|---|---|---|
| NFeConsultaProtocolo 4.00 (SVRS NFC-e) | `https://nfce.svrs.rs.gov.br/ws/NfeConsulta/NfeConsulta4.asmx` | achar as chaves e a situação, com o A1 (mTLS) |
| Consulta por chave da SEFAZ-RN | `https://nfce.sefaz.rn.gov.br/portalDFE/NFCe/ConsultaNFCe.aspx` | DANFE em PDF ("Imprimir DANFE NFC-e"), captcha numérico de 6 dígitos |
| 2Captcha | `https://2captcha.com` | resolver o captcha (a chave da API fica em `monitor_nfce.doiscaptcha_chave`) |

## Como a busca funciona

- **A chave verdadeira volta na rejeição.** O robô monta a chave da série e do número com o código numérico (cNF)
  inventado e consulta o protocolo. A SVRS responde **613** (ou 562) com a chave verdadeira entre colchetes;
  **217** quer dizer que o número não existe. O mês e o tipo de emissão da chave não importam: a nota é achada só
  pela série e pelo número, e o mês verdadeiro vem dentro da chave devolvida (é ele que define a competência).
- **Índice por série** (tabelas `xml_nfce_series` e `xml_nfce_notas`): número já achado não é procurado de novo.
  **Número vago** (sem nota no meio da sequência) é conferido de novo em toda rodada, porque o emissor pode usá-lo
  depois. Caso real: a nº 2566 foi emitida em 12/11/2026, entre a 2577 e a 2578.
- **Primeira vez:** olha `historico` números (padrão 300) para trás da nota de referência. Depois, só para a
  frente, do maior número conhecido até `tolerancia` números seguidos sem nota (padrão 5).
- **Situação:** cada nota nova, as dos últimos 2 dias (prazo de cancelamento) e, quando o cliente pede
  "Reconsultar", as autorizadas dos últimos 120 dias. 100/150 = autorizada; 101/151/155 = cancelada.
  Cancelada vale mais que autorizada no banco. Se a rodada parar antes de consultar a situação, o banco
  grava a chave como pendente na mesma transação do avanço da série. A próxima rodada tenta essas pendências
  antes de procurar novos números. A reserva identifica cada tentativa e é conferida antes de publicar
  arquivos, concluir ou devolver a consulta.
- **Fora da sequência:** número menor autorizado depois de um maior, ou número vago que ganhou nota.

## Cuidados com a SVRS

- Uma consulta a cada `intervalo` segundos (padrão 2), no máximo `limite_consultas` por empresa e por rodada
  (padrão 150). Ao bater o limite, a rodada termina com o progresso salvo e a próxima sai em 15 minutos.
- Rejeição **656** (consumo indevido) ou HTTP 403/429/503: para na hora, salva o que achou e espera 61 minutos.
- No teste real, 319 consultas seguidas (uma por segundo) não tiveram bloqueio.

## Documentos (consulta pública, com captcha)

- Só para as notas autorizadas, até `documentos_por_rodada` (padrão 30) por empresa e por rodada; o resto fica
  para a próxima. O uso do 2Captcha foi aprovado em 01/12/2026, só para este DANFE.
- O PDF da SEFAZ traz, por item, código, CFOP, NCM, CST/CSOSN e ICMS. O robô lê esse PDF (`nfce_rn_consulta.py`),
  confere as contas (itens menos desconto = total; pagamentos = valor pago) e guarda o resultado em `conferencia`.
- **DANFC-e de bobina** (80 mm) montado com os dados do PDF, com aviso de que foi reproduzido da consulta pública.
- **XML de importação** (`nfce_xml_importacao.py`): nfeProc 4.00 **sem assinatura**, com o protocolo verdadeiro,
  `verAplic` = `LOTIVISSE-CONSULTA` e aviso em `infCpl`. Os campos fixos do emitente vêm do XML autorizado de
  referência que o escritório envia no portal. **Não é o XML autorizado** e não o substitui.
- Nota cujas contas não fecham fica **fora do pacote** da competência até o PDF ser lido de novo
  (botão "Ler o PDF de novo" no portal).

## Onde ficam os arquivos

`<destino>/Arquivos por empresa v2/portal/<org_UUID>/nfce_monitor/<cnpj_CNPJ>/<MMAAAA>/NFC-e Emitidas/`,
no mês da emissão. Os sufixos legíveis dos diretórios são rótulos. As identidades são o UUID do escritório e o
CNPJ da empresa. Os arquivos do caminho anterior continuam disponíveis onde foram gravados. Confira o
compartilhamento de leitura da pasta v2 no Drive antes de ativar a entrega para clientes. Os arquivos incluem
`<chave>_sefaz.pdf`, `<chave>_bobina.pdf` e `<chave>-nfce.xml` (só das notas conferidas). O ZIP da competência
(`NFC-e AAAA-MM importacao.zip`) sai pelo portal, montado com os XML de importação gravados no banco.

## Configuração (`config.json`)

```json
"monitor_nfce": { "ambiente": "1", "intervalo": 2.0, "limite_consultas": 150, "historico": 300, "tolerancia": 5,
                  "documentos_por_rodada": 30, "doiscaptcha_chave": "<chave da API>" },
"portal": { "monitor_nfce": true, "paralelo_nfce": 2 }
```

Sem `doiscaptcha_chave`, o robô entrega só as chaves, a situação e o protocolo, e avisa na mensagem da empresa.

## Testes locais (sem o portal)

- `servidor/testar_chave_nfce.py --competencia MM/AAAA`: a busca de uma série com o A1, numa pasta local.
- `servidor/testar_captcha_nfce.py --captcha manual|2captcha --xml-referencia <xml>`: DANFE, DANFC-e e XML de
  importação de uma lista de chaves.
- `python -m pytest -q tests/test_nfce.py tests/test_nfce_documentos.py`: SVRS e consulta pública de mentira.
