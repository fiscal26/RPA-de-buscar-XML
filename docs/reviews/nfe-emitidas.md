# NF-e (55) emitidas: captura por nota de referência

Branch `nfe-emitente`, criada de `homologacao` em `46486d0` (já com o PR #70). Não é para juntar antes do teste
da Dra. Marcella na máquina dela.

## Pedido

Capturar as NF-e que os clientes **emitem**, como a NFC-e: o escritório informa uma nota de referência por série
(chave ou XML), o robô descobre a numeração e traz as notas. Na tela, dentro de Monitor Fiscal › NF-e (55), com a
separação entre recebidas (entrada) e emitidas (saída).

## Viabilidade, fonte por fonte

| Fonte | Para quê | Conclusão |
|---|---|---|
| NFeDistribuicaoDFe (Ambiente Nacional) | XML completo | **Não serve ao emitente**: NT 2014.002 v1.40, regra H17 e rejeição 641. Só traz as emitidas quando o CNPJ do escritório está no autXML (caminho alternativo, não feito aqui) |
| NFeConsultaProtocolo 4.00, SVRS NF-e | descobrir a chave pela numeração, situação, protocolo | Mesmo serviço da NFC-e validada no RN; o RN usa a SVRS também para NF-e. Confirmar com uma nota real (script, passos 1 a 3) |
| Portal DF-e da SVRS, consulta completa com certificado | XML autorizado | A SVRS anuncia o botão "Download Arquivo da NF-e" para certificado relacionado com a nota. O caminho das páginas não pôde ser visto daqui (a rede desta sessão não chega à SVRS): o robô procura o percurso e o script mostra cada passo |
| Portal Nacional da NF-e (consulta completa) | XML | A consulta completa só mostra dados (sem download desde 2019) e passou a exigir login; descartado |
| Consulta pública da SEFAZ-RN com captcha (como a NFC-e) | DANFE | Desnecessária quando o XML vem; não usada |

## O que foi feito

- **Robô:** `nfe_emitidas.py` (rodada da empresa: séries, situação, XML, arquivos) reaproveitando `nfce.descobrir`;
  `nfe_svrs_portal.py` (download pelo portal da SVRS, com conferência do XML); fila paralela
  `Monitor NF-e emitidas` em `robo_xml.py` com reserva por `tentativa_id`; `config.py` com `monitor_nfe_emitidas`
  (desligado por padrão em `portal`). `nfce.ClienteSvrs` ganhou o endereço como atributo de classe (sem mudar o NFC-e).
- **Banco:** migração `20261206120000_monitor_nfe_emitidas.sql`, espelhada no `schema.sql`. O XML fica fora da
  leitura do navegador (só as rotas do servidor o leem).
- **Portal:** abas "NF-e Recebidas / NF-e Emitidas" no topo da NF-e (55); lista de empresas com captura;
  página da empresa com "Captura por série" (série ligada/pausada, referência, até onde foi conferida, números vagos,
  campo da chave e botão "Enviar XML", aviso "Falta nota de referência"), números do período, filtros, tabela das
  notas (destinatário, natureza, total, situação, motivo de "Sem XML", XML/DANFE) e ZIP dos XML da competência.
  No menu, NF-e (55) passou a dizer "Recebidas e emitidas".
- **Script de teste real:** `servidor/testar_nfe_emitidas.py` (senha do A1 pela tela; registros fora do Git).

Não foi pedida a Inscrição Estadual: a consulta da SVRS e o download não usam a IE. Quando o escritório envia o
XML, a IE é lida e mostrada só para conferência.

## Testes

| Verificação | Resultado |
|---|---|
| `python -m pytest -q` (robo, suíte inteira) | 273 aprovados, 22 pulados |
| `python -m pytest -q tests/test_nfe_emitidas.py` | 12 aprovados |
| `node --test tests/*.test.cjs` (web) | 147 aprovados, incluindo 4 de banco (PGlite) e 4 de regras das emitidas |
| `npm run typecheck` e `npm run build` | aprovados |
| `npm run test:interface` (Chromium, sessão fictícia) | 25 aprovados, incluindo "NF-e (55) separa recebidas e emitidas…" e as rotas novas em 360/390/430 px nos temas claro e escuro |
| Conferência visual | 1024 e 1280 px e celular (390 px), claro e escuro |

**Não testado:** nenhuma consulta real à SVRS nem ao portal (a rede desta sessão bloqueia os dois e não há
certificado aqui). É o primeiro passo do teste local.

## Antes de juntar na homologação

1. Rodar o script com uma NF-e real do RN (passos 1 a 3 e `--xml`).
2. Ajustar o percurso do portal da SVRS com o resumo que o script mostra, se o XML não vier.
3. Testar o portal local com a migração num Supabase de teste.
4. Parecer do JaozinDoTI.
