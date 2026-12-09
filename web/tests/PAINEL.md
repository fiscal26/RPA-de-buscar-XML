# Aceite da Visão geral e saldos — PR 76

Após instalar as dependências de `web`, execute:

```sh
npm run test:painel
npm run test:saldos:nativo
node --test tests/*.test.cjs
npm run test:interface
npm run typecheck
npm run build
```

Os dois primeiros comandos são opt-in e precisam de Docker no socket local
`/var/run/docker.sock`, imagens `postgres:17` e `postgrest/postgrest:v13.0.7`, Python 3 e Chromium
(ou `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH`). As imagens podem ser obtidas antes com `docker pull`.
Não executam contra o banco configurado na máquina: os containers têm rede própria, nomes aleatórios,
credenciais fictícias, porta HTTP ligada somente a `127.0.0.1` e são removidos com seus volumes ao terminar.

A suíte do painel executa Next e SDK Supabase originais sobre PostgreSQL/PostgREST **nativos** com
`schema.sql`, migração e RLS. A base local concede leitura padrão antes de criar as tabelas;
os `REVOKE`/grants por coluna do esquema são mantidos e verificados, sem ampliar acesso depois. A sessão e os JWT são fixtures locais; não há GoTrue real nem prova nova
de autenticação. Apenas na cópia temporária são substituídos sessão/middleware e transporte de consulta
à Brevo. O preload recusa `fetch` externo; o navegador principal também recusa origens externas.
Falhas de fonte e respostas incompletas são injetadas pelo proxy local, identificadas nos cenários.
A simulação dos provedores não afirma disponibilidade ou crédito em conta real.

São verificados:

- Mais de 50 agendamentos; falha antiga, sucesso de outra competência, resolução somente de um serviço,
  nova execução aberta, duas origens, mesmo CNPJ em organizações diferentes e destino da execução.
- Indicadores históricos coerentes, estados desconhecidos, falha/incompletude de fontes, paginação dos
  agendamentos antigos e limite exato/excesso de 5.000 tarefas.
- Apuração MEI existente (maior entre notas/cartão), ranking e abertura do detalhe anual e tabela mensal.
- Créditos Brevo por modalidade/período, sem soma; estimativa Meu Danfe explicitamente identificada.
- Produtor Python original de saldo → HTTP/RPC → tabela → cartão: leitura válida, falha, recuperação e
  legado sem idade. O teste carrega via AST apenas os métodos originais necessários, evitando importar
  automação gráfica. O provedor é fictício e o transporte usa HTTP local para o PostgREST nativo.

`test:saldos:nativo` também verifica atualização com saldo legado, reaplicação do procedimento
**esquema + migração**, grants e leitura/escrita direta por papel. Não prova esquema isolado como
procedimento suportado nem composição SQL do B01 ausente. A verificação de versão distingue a migração
B03 `20261209230000` da versão B01 `20261207140000` relatada na revisão.

Resultados, logs e capturas da suíte ficam no diretório `/tmp/xml-painel-*` impresso no final.
A contraprova do candidato anterior usa
`PAINEL_REF=433377e76bf8a0081c444cf88b9a0117bd0e4de6 npm run test:painel` e deve falhar no primeiro
cenário: a pendência antiga não aparece. Os testes locais não substituem revisão independente,
histórico real de migrações ou aceite de produção.
