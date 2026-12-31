# Estratégia de testes por risco

Começar pela pergunta que o caso precisa responder. Usar dados sintéticos, diretório temporário e destino local separado. Um teste pulado ou com falha esperada não prova que a funcionalidade está pronta.

| Momento | Evidência necessária |
|---|---|
| Edição | Casos dos componentes e contratos tocados. |
| PR | Tipagem e build se afetar o portal. Migração a partir da base e banco novo se afetar dados. Regressão dirigida do fluxo alterado. |
| Etapa | Percurso completo no ambiente integrado, incluindo indisponibilidade, retomada e isolamento relevantes. |
| Candidato | Regressão ampla de fluxos essenciais no mesmo SHA. Relatar testes não executados e justificativa. |
| Homologação | Operações autorizadas em ambiente real, com conferência de arquivos e resultado no sistema consumidor. |

Preservar testes de produto, integridade, autorização e isolamento. Separar do aceite da rota nova os casos exclusivos do legado. Remover duplicatas ou testes de função retirada quando o contrato substituto estiver demonstrado. Não afrouxar o resultado esperado para aceitar um defeito. H2 permanece como pendência PO-78-P4 na base, sem consumir a rodada de migração.

## Contraprova T05 / 02-F · 24/12/2026

Base `7b332f4`. Ensaio local independente com PostgreSQL 17.7, funções reais do schema, ponte HTTP local, rclone e comandos da unidade de [drive.sh](../../servidor/drive.sh). XML de CT-e fictício e PDF de teste renderizado localmente. O cancelamento é do **pedido de coleta**, não um evento de cancelamento da nota fiscal. A tabela registra o resultado observado antes da migração.

| Cenário | Após o publicador | Após a cópia periódica | Banco |
|---|---|---|---|
| Pedido válido | XML e PDF | XML e PDF | Duas entregas confirmadas |
| Pedido cancelado antes do envio | Nenhum | **XML e PDF** | Duas entregas canceladas |
| Escritório suspenso | Nenhum | Nenhum | Duas entregas pendentes |

### Prova que deve substituir o comportamento antigo

1. Reutilizar o laboratório de [rota](../../robo/tests/test_spec03_rota_drive.py) e [entrega](../../robo/tests/test_spec02_entrega_e2e_pg.py). Criar um escritório de teste, uma empresa e um mês. Reservar CT-e, salvar XML e PDF, registrar os dois e confirmar os vínculos no banco.
2. Em bancos limpos, repetir os três cenários. Aplicar o cancelamento após registro e antes do primeiro envio. Tornar os documentos elegíveis para o timer, com mais de dois minutos e menos de 35 dias. Executar publicador e unidade, repetir o ciclo e comparar bytes, quantidade, hora de alteração e estado por arquivo.
3. Exigir uma entrega válida por versão, zero arquivos do pedido cancelado e zero saídas durante a suspensão. Liberar o escritório e conferir a retomada conforme a decisão vigente. Confirmar que outra origem e outro escritório continuam atendidos.
4. No novo caminho, repetir sem a cópia antiga na origem e com o timer ativo para os demais. Nenhum gatilho pode ser desligado para provar que a configuração é instalável. O auxiliar `rota_futura` serve para explorar uma transição ainda indisponível. Não conta como aceite do corte.

### Verificações complementares

- ZIPs com chaves sobrepostas, versões conflitantes e arquivo do escritório modificado. Verificar o conjunto final no destino, além da seleção em memória.
- Queda antes e depois da gravação, antes do recibo e atualização de um documento regravável. Conferir número de consultas fiscais e ausência de gravação indevida.
- Monitor por numeração. Em simulação, 999 ficou inconclusivo e voltou a ser consultado. 526 foi tratado como salto e não houve nova tentativa no dia seguinte. Registrar a semântica observada na SVRS em V08 antes de concluir sobre incidência real. Validar a regra com PO-78-37.

Comandos dirigidos a partir da raiz, com dependências de teste instaladas. Conferir no resumo se o laboratório PostgreSQL exigido pelos testes está disponível.

```bash
python -m pytest -q robo/tests/test_spec03_rota_drive.py -k 'banco_so_aceita or escritorio_sem_rota'
python -m pytest -q robo/tests/test_spec03_selecao.py -k 'solto_e_depois_zip or duas_versoes_dentro'
cd web
node --test tests/drive-rotas-db.test.cjs
```

Esses comandos dão evidência parcial. O roteiro combinado de CT-e acima é uma contraprova de revisão, a incorporar no PR funcional da migração.
