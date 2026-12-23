# Revisão do Monitor Fiscal NFC-e

A revisão partiu de `91dbbe9`. As correções foram publicadas em `2031f05`, na
branch `nfce-monitor-fiscal`. O PR #67 passou a apontar para `homologacao`, que
incluiu o motor ATF/MEI do PR #63 no merge `06dc214`.
[PR #67 e revisão do JaozinDoTI](https://github.com/fiscal26/RPA-de-buscar-XML/pull/67#issuecomment-7389509807)

## Correções e evidências

| Falha reproduzida | Correção | Resultado do teste |
| --- | --- | --- |
| O cursor avançava, mas a pausa descartava as seis chaves descobertas antes da consulta de situação. | O robô envia as chaves pendentes junto com o cursor da série. O banco grava os dois na mesma transação e a próxima rodada prioriza a situação dessas chaves. | Passaram os cenários de limite de consultas e rejeição 656. As seis chaves foram retomadas sem perda nem duplicação. |
| Uma conclusão atrasada alterava o estado da reserva seguinte, inclusive se o nome do robô se repetisse. | A fila gera um `tentativa_id` por reserva. As funções de confirmação, devolução e conclusão exigem a tentativa vigente. O robô confirma a reserva antes de gravar os arquivos ou alterar os metadados do destino. | A tentativa vencida ficou impedida de gravar notas, avançar o cursor, devolver a reserva seguinte e criar o destino dos documentos. A tentativa vigente concluiu normalmente. |
| Nomes de escritórios equivalentes após normalização e empresas com mesmo nome e código resolviam para a mesma pasta. | A fila retorna `org_id`. O armazenamento V2 usa o UUID do escritório e o CNPJ para localizar o destino em `nfce_monitor`. | Três identidades fictícias ficaram em três pastas distintas, incluindo o mesmo CNPJ em dois escritórios. O arquivo legado continuou íntegro no caminho original. |

A migração `20261202120000_monitor_nfce.sql` está espelhada em `schema.sql`. A
validação em PGlite cobriu banco novo, reaplicação e atualização a partir da
versão anterior da migração, com preservação de um XML legado. Pelos testes de
permissão, as operações do robô ficaram restritas a `service_role` e a leitura
autenticada continuou limitada ao próprio escritório.

## Testes executados

| Verificação | Resultado |
| --- | --- |
| `node --test tests/*.test.cjs` em `web` | 131 aprovados, incluindo os cinco testes da migração NFC-e em PGlite |
| `python -m pytest -q -rs robo/tests --ignore=robo/tests/test_atf_simulado.py --ignore=robo/tests/test_gravador.py` | 262 aprovados |
| `python -m pytest -q -rs robo/tests/test_nfce.py robo/tests/test_nfce_documentos.py` após mover a confirmação para antes da criação do destino | 15 aprovados |
| `python -m pytest -q -rs robo/tests/test_atf_simulado.py robo/tests/test_gravador.py -k "rodada_um_login_xml_pelas_mensagens or extrato_em_popup or grava_passos_sem_senha or guarda_o_arquivo_baixado"` com Chromium | 4 aprovados |
| `npm run test:interface` em cópias isoladas com Chromium e sessão fictícia | 15 aprovados no PR #67 e 18 na integração local com o #64, incluindo teclado e o submenu a 390 e 320 px |
| `npm run typecheck` e `npm run build` em `web` | Aprovados com configuração fictícia |

No ensaio local robô → banco → ZIP, seis chaves foram registradas antes da
pausa. A retomada confirmou cinco autorizadas e uma cancelada. Um leitor
independente verificou o CRC dos cinco XML do pacote e conferiu o total de
**R$ 600,00**. O aceite desse formato pelo importador Domínio permanece pendente.

## Retomada antes do merge

1. Atualizar `homologacao` após o merge do #64 e incorporar a conciliação de
   `web/app/painel/layout.tsx`, `web/components/MenuLateral.tsx` e o CSS do submenu.
   A referência validada ficou no checkout local `codex/pr67-integracao` em
   `e72c6bd`. Ela preserva os grupos Operação, Empresas e Administração e o
   seletor NF-e (55) / NFC-e (65) em Monitor Fiscal.
2. Revalidar navegação e build contra a base publicada. O preview da Vercel do
   PR #67 corresponde à branch publicada para revisão.
   [Preview da Vercel](https://rpa-de-buscar-xml-git-nfce-monitor-fiscal-gury1.vercel.app)
3. Importar o ZIP em uma empresa de teste na Domínio. Conferir quantidade, total
   da competência, exclusão da cancelada e ausência de duplicação ao repetir o
   ensaio. Registrar o resultado no PR para a decisão de merge.

A ativação operacional requer a migração revisada, o robô com o contrato de
reserva atualizado e a conferência do compartilhamento das pastas V2 no Drive.
Os procedimentos do módulo e de implantação ficam em [robo/NFCE.md](../../robo/NFCE.md)
e [web/IMPLANTACAO.md](../../web/IMPLANTACAO.md).

## Integração com a homologação após o #64 (04/12/2026)

O #64 entrou em `homologacao` no merge `c400130`. A branch do #67 recebeu essa base, e a conciliação da
navegação foi refeita sobre o menu atual. A integração local `e72c6bd` tinha sido feita sobre uma versão
anterior do #64.

- **`web/app/painel/layout.tsx`:** fica a versão da homologação (grupos Operação, Empresas e
  Administração; "Monitoramento MEI" em Operação; pular para o conteúdo). "Monitor Fiscal" ganha os
  filhos **NF-e (55)** e **NFC-e (65)**.
- **`web/components/MenuLateral.tsx`:** fica a versão da homologação (grupos com `--itens`, menu
  recolhível com a escolha guardada), acrescida do componente `Modulos` do #67 (botão com
  `aria-expanded` e filho ativo pelo caminho mais específico).
- **CSS do submenu:**
  - `.lateral-pai` tem as mesmas medidas dos outros itens (2,5rem, 0,875rem, ícone de 18 px) e o hover
    do menu (`--lateral-hover`);
  - no menu recolhido, o texto do botão some como os demais, e a lista NF-e/NFC-e só aparece quando o
    menu abre pelo mouse ou pelo teclado.
- **Cartão sem moldura:** as tabelas da NFC-e direto no cartão (lista de empresas e notas) usam a classe
  explícita `cartao-solto` (o #64 retirou a regra por `:has()`), só quando há linhas.
- **Teste de interface:** a verificação dos grupos (do #64) passou a ler links e o botão de módulos, na
  ordem.

### Validação no código combinado

| Verificação | Resultado |
| --- | --- |
| `node --test tests/*.test.cjs` (`web`) | 136/136 |
| `npm run build` (`web`) | ok |
| `python -m pytest -q` (`robo`, suíte inteira) | 261 passed, 22 skipped, sem erros |
| `npm run test:interface` (Chromium, sessão fictícia) | 18/18, inclusive "Monitor Fiscal abre NF-e e NFC-e pelo teclado e entrega o ZIP da competência" (1440/390/320 px, 13 XML, R$ 10.244,40) e "Menu lateral recolhe…" |

Conferido também em captura: menu aberto, recolhido, aberto pelo mouse (com o submenu) e no celular.

### Aceite na Domínio

A Dra. Marcella informou em 04/12/2026 que a importação do ZIP de teste na Domínio passou. Esse era o
item 3 da retomada antes do merge.

### Ainda necessário para ativar (fora do merge)

- aplicar a migração `20261202120000_monitor_nfce.sql` no Supabase;
- atualizar o robô na VPS e ligar `portal.monitor_nfce`;
- configurar a chave do 2Captcha no `config.json` do servidor;
- conferir o compartilhamento das pastas V2 no Drive.
