// Executa uma cópia temporária sem credenciais; MEI usa escritas apenas em memória fictícia.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const net = require('node:net');
const { spawn } = require('node:child_process');
const { chromium } = require('@playwright/test');
const { AxeBuilder } = require('@axe-core/playwright');
const root = path.resolve(__dirname, '..');
const pasta = fs.mkdtempSync(path.join(os.tmpdir(), 'xml-interface-'));
const ambiente = path.join(pasta, 'web');
let servidor, navegador;
const resultados = [];
const aguardar = (ms) => new Promise((r) => setTimeout(r, ms));
async function teste(nome, verificar) { await verificar(); resultados.push(nome); console.log(`✓ ${nome}`); }
async function portaLivre() {
  const s = net.createServer(); await new Promise((r) => s.listen(0, '127.0.0.1', r));
  const porta = s.address().port; await new Promise((r) => s.close(r)); return porta;
}
async function acessivel(page, seletor = 'main') {
  const r = await new AxeBuilder({ page }).include(seletor).withTags(['wcag2a', 'wcag2aa', 'wcag21aa']).analyze();
  assert.deepEqual(r.violations.map((v) => ({ id: v.id, alvos: v.nodes.map((n) => n.target) })), []);
}
(async () => {
  fs.cpSync(root, ambiente, { recursive: true, filter: (file) => {
    const partes = path.relative(root, file).split(path.sep);
    return !partes.some((p) => ['node_modules', '.next', '.vercel', '.git'].includes(p) || p.startsWith('.env'));
  }});
  fs.symlinkSync(path.join(root, 'node_modules'), path.join(ambiente, 'node_modules'), 'dir');
  fs.copyFileSync(path.join(__dirname, 'fixtures/interface-session.ts.txt'), path.join(ambiente, 'lib/sessao.ts'));
  fs.writeFileSync(path.join(ambiente, "lib/supabase/admin.ts"), 'import { interfaceDb } from "../sessao"; export function clienteAdmin() { return interfaceDb; }');
  fs.writeFileSync(path.join(ambiente, 'middleware.ts'), 'import { NextResponse } from "next/server"; export function middleware() { return NextResponse.next(); }');
  const porta = await portaLivre();
  const url = `http://127.0.0.1:${porta}`;
  const log = fs.openSync(path.join(pasta, 'servidor.log'), 'w');
  servidor = spawn(process.execPath, [path.join(root, 'node_modules/next/dist/bin/next'), 'dev', '--hostname', '127.0.0.1', '--port', String(porta)], {
    cwd: ambiente, stdio: ['ignore', log, log], env: { PATH: process.env.PATH, NODE_ENV: 'development', NEXT_TELEMETRY_DISABLED: '1',
      NEXT_PUBLIC_SUPABASE_URL: 'https://exemplo.invalid', NEXT_PUBLIC_SUPABASE_ANON_KEY: 'chave-ficticia', NEXT_PUBLIC_SITE_URL: url },
  });
  let pronto = false;
  for (let i = 0; i < 90; i++) {
    if (servidor.exitCode !== null) throw Error('O servidor local encerrou durante a inicialização.');
    try { if ((await fetch(`${url}/login`)).ok) { pronto = true; break; } } catch {}
    await aguardar(1000);
  }
  assert.ok(pronto, 'Servidor local não iniciou.');
  const executablePath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH || (fs.existsSync('/usr/bin/chromium') ? '/usr/bin/chromium' : undefined);
  navegador = await chromium.launch({ executablePath, args: ['--no-sandbox'] });
  const contexto = await navegador.newContext({ viewport: { width: 1440, height: 1000 }, locale: 'pt-BR', reducedMotion: 'reduce' });
  const page = await contexto.newPage();
  const erros = []; page.on('pageerror', (e) => erros.push(e.message));
  await teste('Visão geral mostra a operação e mantém tabela e navegação acessíveis em cinco larguras', async () => {
    await page.goto(`${url}/painel`);
    await page.getByRole('heading', { name: 'Visão geral', exact: true }).waitFor();
    await page.keyboard.press('Tab');
    assert.equal(await page.evaluate(() => document.activeElement.textContent.trim()), 'Pular para o conteúdo');
    await page.keyboard.press('Enter');
    assert.equal(await page.evaluate(() => document.activeElement.id), 'conteudo-painel');
    await page.getByRole('heading', { name: 'Robô de consultas Online', exact: true }).waitFor();
    assert.ok(await page.getByText('Última comunicação', { exact: false }).isVisible());
    const pendencias = page.getByRole('region', { name: 'Pendências', exact: true });
    assert.ok(await pendencias.getByText('Mercado Sol', { exact: true }).isVisible());
    assert.equal(await pendencias.getByRole('link', { name: 'Agendar de novo para Mercado Sol' }).getAttribute('href'), '/painel/agendar');
    const atalhos = page.getByRole('navigation', { name: 'Atalhos', exact: true });
    assert.deepEqual(await atalhos.getByRole('link').allTextContents(), ['Cadastrar empresa', 'Enviar certificado', 'Agendamentos', 'Monitor Fiscal', 'Monitoramento MEI']);
    const certificados = page.getByRole('region', { name: 'Certificados digitais', exact: true });
    assert.ok(await certificados.getByText('Vencidos', { exact: true }).isVisible());
    assert.ok(await certificados.getByRole('list', { name: 'Certificados que vencem primeiro' }).getByText('Papelaria Boa Vista').isVisible());
    assert.ok(await page.getByRole('region', { name: 'MEI perto do limite', exact: true }).isVisible());
    assert.ok(await page.getByRole('region', { name: 'Atividade recente', exact: true }).getByRole('link').first().isVisible());
    const taxa = page.getByRole('region', { name: 'Indicadores de processamento' }).locator('div', { has: page.getByText('Taxa de sucesso', { exact: true }) });
    assert.match(await taxa.innerText(), /159 de 160 finalizadas sem erro/);
    assert.match(await taxa.innerText(), /99%/);
    const tabela = page.getByRole('region', { name: 'Agendamentos recentes' });
    for (const [width, height] of [[1366,768], [1440,900], [1920,1080], [2560,1440], [390,844]]) {
      await page.setViewportSize({ width, height });
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${width}px`);
      const { y } = await tabela.boundingBox();
      if (width > 390) assert.ok(y < height, `A tabela começa abaixo da primeira dobra em ${width}px`);
    }
    assert.equal(await tabela.evaluate(el => el.scrollWidth <= el.clientWidth), true);
    // Revisão do PR 64 (P3): em tela estreita, Origem e Agendado em seguem a própria célula, não a posição da coluna.
    const celulas = await tabela.evaluate((el) => {
      const linha = el.querySelector('tbody tr');
      const origem = [...linha.cells].find((c) => c.dataset.label === 'Origem');
      const agendado = [...linha.cells].find((c) => c.dataset.label === 'Agendado em');
      return { origemRotulo: getComputedStyle(origem, '::before').content, agendadoColuna: getComputedStyle(agendado).gridColumnStart,
        agendadoLargura: Math.round(agendado.getBoundingClientRect().width), linhaLargura: Math.round(linha.getBoundingClientRect().width) };
    });
    assert.equal(celulas.origemRotulo, 'none');
    assert.equal(celulas.agendadoColuna, '1');
    assert.ok(celulas.agendadoLargura > celulas.linhaLargura * 0.7, JSON.stringify(celulas));
    await tabela.getByRole('link', { name: /Ver execução de 10\/2026 · SEFAZ/ }).waitFor();
    await tabela.getByRole('link', { name: /Ver execução de 10\/2026 · NFS-e/ }).waitFor();
    // no celular o menu fica numa gaveta fechada (teste próprio adiante); a ordem dos grupos se confere no computador
    await page.setViewportSize({ width: 1440, height: 1000 });
    const menu = page.getByRole('navigation', { name: 'Painel', exact: true });
    assert.ok(await menu.evaluate(el => el.scrollWidth <= el.clientWidth));
    for (const [grupo, links] of [
      ['Operação', ['Início', 'Agendar', 'Agendamentos', 'Monitor Fiscal', 'Monitoramento MEI']],
      ['Empresas', ['Empresas', 'Certificados']],
      ['Administração', ['Equipe']],
    ]) {
      // itens do grupo, na ordem: links e o botão de um item com módulos (Monitor Fiscal: NF-e e NFC-e)
      const nomes = await menu.getByRole('group', { name: grupo, exact: true }).locator('.lateral-itens > a, .lateral-itens > .lateral-modulos > .lateral-pai').allTextContents();
      assert.deepEqual(nomes, links);
    }
    assert.equal(await menu.getByRole('link', { name: 'Início', exact: true }).getAttribute('aria-current'), 'page');
    await menu.getByRole('link', { name: 'Monitoramento MEI', exact: true }).press('Tab');
    assert.equal(await page.evaluate(() => document.activeElement.textContent), 'Empresas');
    await acessivel(page, '.lateral');
    await tabela.focus();
    await page.keyboard.press('End');
    assert.ok(await tabela.evaluate(el => el === document.activeElement));
    const passos = page.locator('details', { has: page.getByText('Primeiros passos', { exact: true }) });
    assert.equal(await passos.getAttribute('open'), null);
    await passos.locator('summary').press('Enter');
    assert.equal(await passos.getAttribute('open'), '');
    assert.ok(await passos.getByRole('link', { name: 'Cadastrar a equipe' }).isVisible());
    await acessivel(page);
    await page.setViewportSize({ width: 1440, height: 1000 });
  });
  await teste('Conectividade distingue offline de ausência de sinal e segue as permissões do perfil', async () => {
    for (const [headers, estado] of [
      [{ 'x-interface-sinal': 'offline' }, 'Offline'],
      [{ 'x-interface-sinal': 'ausente' }, 'Sem comunicação'],
      [{ 'x-interface-papel': 'usuario' }, null],
    ]) {
      const sessao = await navegador.newContext({ extraHTTPHeaders: headers });
      try {
        const p = await sessao.newPage();
        await p.goto(`${url}/painel`);
        await p.getByRole('heading', { name: 'Visão geral', exact: true }).waitFor();
        if (estado) await p.getByRole('heading', { name: `Robô de consultas ${estado}`, exact: true }).waitFor();
        else {
          assert.equal(await p.getByRole('heading', { name: /Robô de consultas/ }).count(), 0);
          const menu = p.getByRole('navigation', { name: 'Painel', exact: true });
          assert.equal(await menu.getByRole('group').count(), 2);
          assert.equal(await menu.getByText('Administração', { exact: true }).count(), 0);
          assert.equal(await menu.getByRole('link', { name: 'Equipe', exact: true }).count(), 0);
        }
        if (estado === 'Offline') {
          await p.locator('details', { has: p.getByText('Primeiros passos', { exact: true }) }).locator('summary').click();
          assert.equal(await p.getByRole('link', { name: 'Ligar o robô', exact: true }).locator('../..').locator('span').first().innerText(), 'Concluído');
        }
      } finally { await sessao.close(); }
    }
  });
  await teste('Gestão MEI verifica lote, permite desmarcar e confirma só a seleção, sem dados reais', async () => {
    await page.goto(`${url}/painel/mei/gerenciar`);
    await page.getByRole('button', {name:'Trazer MEIs cadastrados', exact:true}).click();
    await page.getByRole('progressbar',{name:'Verificação dos CNPJs'}).waitFor();
    const selecionar=page.getByRole('checkbox',{name:'Incluir Mercado Sol no monitoramento',exact:true});await selecionar.uncheck();
    assert.ok(await page.getByRole('button',{name:'Incluir 1 MEI selecionado'}).isEnabled());
    await acessivel(page);
    await page.getByRole('button',{name:'Incluir 1 MEI selecionado'}).click();
    await page.getByText(/Empresas incluídas: 1/).waitFor();
    const filtragem=page.getByRole('combobox',{name:'Acompanhamento',exact:true});await filtragem.selectOption('ativo');
    assert.equal(await page.locator('#empresas-mei article').count(),1);
    assert.ok((await page.locator('#empresas-mei article').innerText()).includes('Ateliê Ponto Fino'));
    await page.getByRole('button',{name:'Confirmar decisão'}).count();
    const empresa=page.locator('#empresas-mei article').first();await empresa.getByText('Alterar acompanhamento',{exact:true}).click();
    await empresa.getByRole('combobox',{name:'Decisão',exact:true}).selectOption('ignorar');
    await empresa.getByRole('textbox',{name:'Motivo (opcional)'}).fill('CNPJ incluído por engano');
    await empresa.getByRole('button',{name:'Confirmar decisão'}).click();
    await filtragem.selectOption('ignorado');await page.getByText('CNPJ incluído por engano',{exact:false}).first().waitFor();
    await page.reload();await page.getByRole('combobox',{name:'Acompanhamento',exact:true}).selectOption('ignorado');
    assert.equal(await page.locator('#empresas-mei article').count(),1);
    await page.setViewportSize({width:390,height:844});await acessivel(page);
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    await page.screenshot({path:path.join(pasta,'mei-celular.png'),fullPage:true});
    await page.setViewportSize({width:1440,height:1000});
    await page.screenshot({path:path.join(pasta,'mei-computador.png'),fullPage:true});
    const capturas='/tmp/xml-mei-capturas';fs.mkdirSync(capturas,{recursive:true});for(const nome of ['mei-celular.png','mei-computador.png'])fs.copyFileSync(path.join(pasta,nome),path.join(capturas,nome));
  });
  await teste('Cadastro individual NFS-e salva sem certificado e chega à seleção para agendar', async()=>{
    await page.goto(`${url}/painel/empresas/nova`);
    const org=page.getByRole('combobox',{name:'Escritório',exact:true});await org.fill('Horizonte');await org.press('Enter');
    await page.getByRole('textbox',{name:'CNPJ',exact:true}).fill('37335118000180');
    await page.getByRole('textbox',{name:'CNPJ',exact:true}).blur();
    await page.waitForFunction(()=>document.querySelector('#empresa-nome')?.value==='Prestadora Sugerida');
    await page.getByRole('textbox',{name:'Nome da empresa',exact:true}).fill('Prestadora Cadastro Individual');
    await page.getByRole('button',{name:'Salvar empresa',exact:true}).click();
    await page.getByRole('heading',{name:'Empresa cadastrada',exact:true}).waitFor();
    await page.getByRole('link',{name:'Agendar consultas desta empresa'}).click();
    await page.getByRole('group',{name:'Empresas cadastradas',exact:true}).waitFor();
    assert.ok(await page.getByRole('checkbox',{name:/Prestadora Cadastro Individual/}).isChecked());
    await page.getByRole('button',{name:'Conferir empresas',exact:true}).click();await page.getByRole('heading',{name:'Confira as empresas escolhidas'}).waitFor();
    await page.goto(`${url}/painel/empresas`);await page.getByRole('searchbox',{name:'Buscar empresas'}).fill('Prestadora Cadastro Individual');
    await page.waitForFunction(()=>document.querySelectorAll('.empresas-tabela tbody tr').length===1);
    assert.equal(await page.locator('.empresas-tabela tbody tr').count(),1);
  });
  await teste('Cadastro SEFAZ reutiliza login, preserva campos após erro e agenda sem planilha no celular', async()=>{
    await page.goto(`${url}/painel/empresas/nova?origem=sefaz&org=org-1`);
    await page.setViewportSize({width:390,height:844});
    await page.getByRole('textbox',{name:'Nome da empresa',exact:true}).fill('Comercio Cadastro Individual');
    await page.getByRole('combobox',{name:'Login já cadastrado',exact:true}).click();await page.getByRole('option',{name:'contador.exemplo',exact:true}).click();
    await page.getByRole('textbox',{name:'Inscrição estadual da Paraíba'}).fill('161234569');
    await acessivel(page);assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
    const telas='/workspace/capturas-cadastro-individual';fs.mkdirSync(telas,{recursive:true});
    await page.evaluate(()=>scrollTo(0,0));await page.screenshot({path:path.join(telas,'celular.png'),fullPage:true});
    await page.setViewportSize({width:1440,height:1000});await page.evaluate(()=>scrollTo(0,0));await page.screenshot({path:path.join(telas,'computador.png'),fullPage:true});await page.setViewportSize({width:390,height:844});
    await page.getByRole('checkbox',{name:'NF-e Entrada',exact:true}).uncheck();
    await page.getByRole('textbox',{name:'Inscrição estadual da Paraíba'}).fill('111111111');
    await page.getByRole('button',{name:'Salvar empresa',exact:true}).click();await page.getByRole('alert').waitFor();
    assert.equal(await page.getByRole('textbox',{name:'Nome da empresa',exact:true}).inputValue(),'Comercio Cadastro Individual');
    assert.equal(await page.getByRole('textbox',{name:'Inscrição estadual da Paraíba'}).inputValue(),'111111111');
    assert.equal(await page.locator('input[name=acesso_id]').inputValue(),'acesso-1');
    assert.equal(await page.getByRole('checkbox',{name:'NF-e Entrada',exact:true}).isChecked(),false);
    await page.getByRole('textbox',{name:'Inscrição estadual da Paraíba'}).fill('161234569');
    await page.getByRole('button',{name:'Salvar empresa',exact:true}).click();await page.getByRole('heading',{name:'Empresa cadastrada',exact:true}).waitFor();
    await page.getByRole('link',{name:'Agendar consultas desta empresa'}).click();
    await page.getByRole('button',{name:'Conferir empresas',exact:true}).click();await page.getByRole('heading',{name:'Confira as empresas escolhidas'}).waitFor();
    await page.getByRole('button',{name:'Confirmar agendamento',exact:true}).click();await page.getByRole('link',{name:/Acompanhar/}).first().waitFor();
    await page.setViewportSize({width:1440,height:1000});
  });
  await teste('Listas de empresas do agendamento mantêm nome e documento legíveis ao buscar e marcar', async () => {
    for (const [origem, grupo, busca] of [
      ['sefaz', 'Empresas SEFAZ cadastradas', 'Procurar empresa SEFAZ'],
      ['nfse', 'Empresas cadastradas', 'Procurar empresa'],
    ]) {
      await page.goto(`${url}/painel/agendar?origem=${origem}&fonte=cadastro&org=org-1`);
      const lista = page.getByRole('group', { name: grupo, exact: true });
      const buscar = page.getByRole('searchbox', { name: busca, exact: true });
      await buscar.fill('Restaurante Sabor da Terra');
      const empresa = lista.getByRole('checkbox', { name: /Restaurante Sabor da Terra/ });
      await empresa.waitFor();
      for (const width of [1329, 960, 390]) {
        await page.setViewportSize({ width, height: 900 });
        const medidas = await empresa.evaluate((checkbox) => {
          const linha = checkbox.closest('label');
          const nome = linha.querySelector('.nome-empresa').getBoundingClientRect();
          const documento = linha.querySelector('.doc').getBoundingClientRect();
          const limite = linha.getBoundingClientRect();
          return { largura: nome.width, separado: nome.right <= documento.left || nome.bottom <= documento.top,
            contido: documento.right <= limite.right && nome.right <= limite.right };
        });
        assert.ok(medidas.largura > 120 && medidas.separado && medidas.contido, `${origem}, ${width}px: ${JSON.stringify(medidas)}`);
      }
      await buscar.press('Tab');
      assert.ok(await empresa.evaluate((el) => el === document.activeElement));
      await empresa.press('Space');
      assert.ok(await empresa.isChecked());
      await buscar.fill('Mercado Sol');
      await lista.getByRole('checkbox', { name: /Mercado Sol/ }).waitFor();
      assert.equal(await lista.locator('input:checked').count(), 1);
      await acessivel(page);
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
  });
  await teste('Formulário vazio identifica os campos, preserva o foco e remove o erro após a correção', async () => {
    await page.goto(`${url}/login`);
    assert.equal(await page.locator('.validacao-resumo').count(), 0);
    await page.getByRole('button', { name: 'Entrar', exact: true }).click();
    await page.locator('.validacao-resumo').waitFor();
    assert.equal(await page.locator('#email').getAttribute('aria-invalid'), 'true');
    assert.equal(await page.locator('#email').getAttribute('aria-describedby'), 'email-erro');
    assert.equal(await page.locator('#email').evaluate((e) => e === document.activeElement), true);
    await page.locator('#email').fill('marina@example.invalid');
    assert.equal(await page.locator('#email').getAttribute('aria-invalid'), 'false');
    assert.equal(await page.locator('#email').getAttribute('aria-describedby'), null);
  });
  await teste('Organização pode ser buscada e escolhida por teclado; a escolha vai ao formulário', async () => {
    await page.goto(`${url}/painel/agendar?origem=nfse`);
    const org = page.getByRole('combobox', { name: 'Organização' });
    await org.fill('Horizonte'); await org.press('ArrowDown'); await org.press('Enter');
    assert.equal(await page.locator('input[name=org_id]').inputValue(), 'org-1');
    assert.equal(await org.inputValue(), 'Contabilidade Horizonte');
    await org.fill('Escritório 02');
    assert.equal(await page.locator('input[name=org_id]').inputValue(), '');
    await org.press('Enter');
    assert.equal(await page.locator('input[name=org_id]').inputValue(), 'org-2');
    await org.fill('Horizonte'); await org.press('Enter');
  });
  await teste('Certificado vencido é ignorado pelas setas e Escape devolve o foco', async () => {
    const cert = page.getByRole('combobox', { name: 'Certificado', exact: true });
    await cert.click();
    const lista = page.getByRole('listbox', { name: 'Certificado', exact: true }); await lista.waitFor();
    const caixa = await lista.boundingBox(); assert.ok(caixa.y >= 0 && caixa.y + caixa.height <= 1000);
    await cert.press('Home');
    for (let i = 0; i < 4; i++) await cert.press('ArrowDown');
    const ativo = await cert.getAttribute('aria-activedescendant');
    assert.equal(await page.locator(`[id="${ativo}"]`).getAttribute('aria-disabled'), null);
    assert.ok(!(await page.locator(`[id="${ativo}"]`).innerText()).includes('vencido'));
    await cert.press('Escape'); assert.equal(await cert.getAttribute('aria-expanded'), 'false');
    assert.ok(await cert.evaluate((el) => el === document.activeElement));
    await acessivel(page);
  });
  await teste('Prévia NFS-e lê o cadastro e leva o foco à conferência sem gravar agendamento', async () => {
    await page.getByRole('radiogroup', { name: 'Empresas', exact: true }).getByText('Escolher entre as cadastradas', { exact: true }).click();
    await page.locator('input[name=cnpjs]').first().check();
    await page.getByRole('button', { name: 'Conferir empresas', exact: true }).click();
    await page.locator('.conferencia-planilha').waitFor();
    assert.ok(await page.locator('.conferencia-planilha').evaluate((e) => e === document.activeElement));
    assert.ok(await page.getByRole('button', { name: 'Confirmar agendamento' }).isVisible());
  });
  await teste('Grade pagina 62 empresas, busca, abre o detalhe e mantém progresso real', async () => {
    await page.goto(`${url}/painel/agendamentos/execucao-outubro`);
    await page.locator('.grade-listagem').waitFor();
    assert.equal(await page.locator('.grade-tarefas tbody tr').count(), 25);
    const progress = page.getByRole('progressbar', { name: 'Tarefas processadas' });
    assert.equal(await progress.getAttribute('max'), '248'); assert.equal(await progress.getAttribute('value'), '160');
    await page.getByRole('button', { name: 'Próxima', exact: true }).click();
    assert.ok((await page.locator('.listagem-rodape').innerText()).includes('26–50 de 62'));
    await page.getByRole('searchbox', { name: 'Buscar empresa nesta execução' }).fill('Mercado Sol');
    await page.waitForFunction(() => document.querySelectorAll('.grade-tarefas tbody tr').length === 1);
    const detalhe = page.locator('summary[aria-label^="NF-e Entrada: Erro"]');
    await detalhe.click(); assert.ok(await page.getByText(/O ATF não entregou o XML em Minhas Mensagens/).isVisible());
  });
  await teste('Totais do Monitor Fiscal acompanham o filtro e a tabela funciona no celular', async () => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.getByRole('searchbox', { name: 'Buscar empresa nesta execução' }).fill('');
    await page.waitForFunction(() => document.querySelectorAll('.grade-tarefas tbody tr').length === 25);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await acessivel(page);
    await page.goto(`${url}/painel/monitor`);
    assert.equal(await page.locator('.tabela-monitor tbody tr').count(), 25);
    const filtro = page.getByRole('searchbox', { name: 'Filtrar empresas monitoradas' });
    const total = (nome) => page.locator('.monitor-numeros .numero-cartao').filter({ hasText: nome }).locator('.valor');
    assert.equal(await total('Notas encontradas').innerText(), '99');
    await filtro.fill('Mercado Sol');
    await page.waitForFunction(() => document.querySelectorAll('.tabela-monitor tbody tr').length === 1);
    assert.equal(await total('Notas encontradas').innerText(), '5');
    assert.equal(await total('Notas no mês').innerText(), '3');
    assert.equal((await total('Compras no mês').innerText()).replace(/\s+/g, ' '), 'R$ 10.119,00');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
    await acessivel(page);
    await filtro.fill('Empresa Exemplo');
    await page.getByText('26 de 1001', { exact: true }).waitFor();
    assert.equal(await total('Notas encontradas').innerText(), '78');
    await page.getByRole('button', { name: 'Próxima', exact: true }).click();
    assert.equal(await page.locator('.tabela-monitor tbody tr').count(), 1);
    assert.equal(await total('Notas encontradas').innerText(), '78');
    await filtro.fill('Pesquisa sem resultado');
    await page.getByText('Nenhuma empresa encontrada.', { exact: false }).waitFor();
    assert.equal(await total('Notas encontradas').innerText(), '0');
    assert.equal(await total('Notas no mês').innerText(), '0');
    await filtro.fill('65.264.879/0001-74');
    await page.getByRole('link', { name: 'Notas de Empresa além do limite', exact: true }).waitFor();
    assert.equal(await total('Notas encontradas').innerText(), '1');
    assert.equal(await total('Notas no mês').innerText(), '1');
    assert.equal((await total('Compras no mês').innerText()).replace(/\s+/g, ' '), 'R$ 275,25');
    await filtro.fill('');
    await page.getByText('1001 de 1001', { exact: true }).waitFor();
    assert.equal(await total('Notas encontradas').innerText(), '99');
    await filtro.fill('Mercado Sol');
    await page.getByRole('link', { name: 'Notas de Mercado Sol', exact: true }).click();
    await page.getByRole('heading', { name: /Mercado Sol/ }).waitFor();
    await page.getByRole('region', { name: 'Notas fiscais encontradas', exact: true }).waitFor();
  });
  await teste('Reprocessamento MEI mostra as fontes cadastradas e as fontes que entraram na fila', async () => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    for (const [empresa, fontes] of [['MEI de serviços', 'NFS-e'], ['MEI de comércio', 'SEFAZ'], ['MEI misto', 'NFS-e e SEFAZ']]) {
      await page.goto(`${url}/painel/mei`);
      await page.getByText(empresa, { exact: true }).click();
      const fontesDoCadastro = page.getByText('Fontes do reprocessamento', { exact: false });
      assert.equal(await fontesDoCadastro.locator('strong').innerText(), fontes);
      await page.getByLabel('Mês inicial', { exact: true }).fill('2024-01');
      await page.getByLabel('Mês final', { exact: true }).fill('2024-01');
      await page.getByRole('button', { name: 'Reprocessar período' }).click();
      const fontesDaFila = page.getByText('Fontes na fila', { exact: false });
      assert.equal(await fontesDaFila.locator('strong').innerText(), fontes);
    }
  });
  await teste('Tema escuro é o padrão, tema claro persiste e o menu fecha com Escape', async () => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.locator('.perfil-botao').click();
    assert.equal(await page.getByText('Usar como aplicativo', { exact: true }).count(), 0);
    const tema = page.getByRole('button', { name: /Tema escuro/ });
    assert.equal(await tema.getAttribute('aria-pressed'), 'true');
    assert.equal(await page.locator('html').getAttribute('data-tema'), 'escuro');
    await tema.click();
    assert.equal(await page.locator('html').getAttribute('data-tema'), 'claro');
    await page.reload();
    assert.equal(await page.locator('html').getAttribute('data-tema'), 'claro');
    await page.locator('.perfil-botao').click();
    await tema.click();
    assert.equal(await page.locator('html').getAttribute('data-tema'), 'escuro');
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('.perfil-botao').getAttribute('aria-expanded'), 'false');
    await acessivel(page);
  });
  await teste('Menu lateral recolhe, abre ao passar o mouse ou com Tab e lembra a escolha', async () => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.goto(`${url}/painel`);
    const menu = page.getByRole('navigation', { name: 'Painel', exact: true });
    const largura = () => menu.evaluate((el) => Math.round(el.getBoundingClientRect().width));
    const conteudo = () => page.locator('main').evaluate((el) => Math.round(el.getBoundingClientRect().left));
    const aberto = await largura();
    await menu.getByRole('button', { name: 'Recolher menu', exact: true }).click();
    assert.equal(await page.locator('html').getAttribute('data-menu'), 'recolhido');
    await page.mouse.move(900, 500);
    await page.waitForTimeout(400);
    assert.ok(await largura() < 70, `recolhido: ${await largura()}px`);
    assert.ok(await conteudo() < aberto, 'o conteúdo ganha o espaço do menu');
    // os itens continuam com nome para leitores de tela
    await menu.getByRole('link', { name: 'Agendamentos', exact: true }).waitFor();
    const antes = await conteudo();
    await menu.hover();
    await page.waitForTimeout(500);
    assert.ok(await largura() > 180, `aberto no hover: ${await largura()}px`);
    assert.equal(await conteudo(), antes, 'abrir no hover não empurra a página');
    assert.ok(await menu.getByText('Monitor Fiscal', { exact: true }).isVisible());
    await page.mouse.move(900, 500);
    await page.waitForTimeout(400);
    assert.ok(await largura() < 70);
    await page.reload();
    assert.equal(await page.locator('html').getAttribute('data-menu'), 'recolhido');
    assert.ok(await largura() < 70, 'a escolha persiste ao recarregar');
    await menu.getByRole('link', { name: 'Início', exact: true }).focus();
    await page.keyboard.press('Tab');
    await page.waitForTimeout(500);
    assert.ok(await largura() > 180, 'abre ao navegar com o teclado');
    await acessivel(page, '.lateral');
    await menu.getByRole('button', { name: 'Manter menu aberto', exact: true }).click();
    assert.equal(await page.locator('html').getAttribute('data-menu'), 'aberto');
    await page.mouse.move(900, 500);
    await page.waitForTimeout(300);
    assert.equal(await largura(), aberto);
    // sem escolha da pessoa, em tela de notebook o menu já vem recolhido; ao alargar a janela, volta a abrir
    await page.evaluate(() => localStorage.removeItem('menu'));
    await page.setViewportSize({ width: 1200, height: 800 });
    await page.reload();
    await page.mouse.move(900, 500);
    await page.waitForTimeout(400);
    assert.ok(await largura() < 70, `notebook: ${await largura()}px`);
    await menu.getByRole('button', { name: 'Manter menu aberto', exact: true }).waitFor({ state: 'attached' });
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.waitForTimeout(400);
    assert.equal(await largura(), aberto);
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await menu.getByRole('button', { name: /menu/ }).isVisible(), false, 'no celular o menu não recolhe');
    await page.setViewportSize({ width: 1440, height: 1000 });
  });
  await teste('Celular: menu em gaveta abre pelo botão, fecha com Esc e ao trocar de página', async () => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`${url}/painel`);
    const menu = page.getByRole('navigation', { name: 'Painel', exact: true });
    const botao = page.getByRole('button', { name: 'Abrir menu', exact: true });
    assert.equal(await menu.isVisible(), false, 'a gaveta começa fechada');
    assert.equal(await botao.getAttribute('aria-expanded'), 'false');
    // o logotipo não encosta no sino nem no avatar
    const caixas = await page.evaluate(() => ['.barra .marca', '.sino-botao', '.perfil-botao'].map((s) => document.querySelector(s).getBoundingClientRect().toJSON()));
    assert.ok(caixas[0].right + 8 <= caixas[1].left, JSON.stringify(caixas));
    await botao.click();
    await page.getByRole('button', { name: 'Fechar menu', exact: true }).waitFor();
    assert.ok(await menu.isVisible());
    assert.ok(await menu.evaluate((el) => el.contains(document.activeElement)), 'o foco entra na gaveta');
    assert.equal(await menu.getByRole('link', { name: 'Início', exact: true }).getAttribute('aria-current'), 'page');
    await page.keyboard.press('Escape');
    await page.waitForTimeout(300);
    assert.equal(await menu.isVisible(), false);
    assert.equal(await page.evaluate(() => document.activeElement.id), 'botao-menu-painel', 'o foco volta ao botão');
    await botao.click();
    await menu.getByRole('link', { name: 'Empresas', exact: true }).click();
    await page.waitForURL('**/painel/empresas');
    await page.waitForTimeout(300);
    assert.equal(await menu.isVisible(), false, 'fecha ao abrir outra página');
    await botao.click();
    await acessivel(page, '.lateral');
    await page.locator('.lateral-fundo').click({ position: { x: 370, y: 400 } });
    await page.waitForTimeout(300);
    assert.equal(await menu.isVisible(), false, 'fecha ao tocar fora');
    await page.setViewportSize({ width: 1440, height: 1000 });
  });
  await teste('Celular: telas sem rolagem lateral em 360, 390 e 430 px, nos temas claro e escuro', async () => {
    const rotas = ['/painel', '/painel/agendar', '/painel/agendamentos', '/painel/agendamentos/execucao-outubro', '/painel/empresas',
      '/painel/empresas/nova', '/painel/certificados', '/painel/monitor', '/painel/monitor/emitidas', '/painel/monitor/emitidas/emit-1', '/painel/monitor/nfce', '/painel/mei', '/painel/mei/161234567',
      '/painel/mei/gerenciar', '/painel/equipe', '/painel/perfil'];
    for (const tema of ['escuro', 'claro']) {
      const sessao = await navegador.newContext({ viewport: { width: 360, height: 800 }, locale: 'pt-BR', reducedMotion: 'reduce' });
      await sessao.addInitScript((t) => localStorage.setItem('tema', t), tema);
      const p = await sessao.newPage();
      for (const width of [360, 390, 430]) {
        await p.setViewportSize({ width, height: 800 });
        for (const rota of rotas) {
          await p.goto(`${url}${rota}`);
          await p.locator('main h1').first().waitFor();
          const [rolagem, largura] = await p.evaluate(() => [document.documentElement.scrollWidth, innerWidth]);
          assert.ok(rolagem <= largura, `${rota} em ${width}px (${tema}): ${rolagem}px`);
        }
      }
      await sessao.close();
    }
  });
  await teste('Seleção do ATF baixa chaves e hashes após confirmação da entrega', async () => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(`${url}/painel/agendamentos/execucao-outubro`);
    const aguardando = page.getByRole('row', { name: /Padaria Central/ });
    await aguardando.getByLabel(/NF-e Saída:.*Ver detalhe/).click();
    assert.equal(await aguardando.getByRole('button', { name: 'Baixar seleção de XMLs' }).count(), 0);
    const concluida = page.getByRole('row', { name: /Ateliê Ponto Fino/ });
    await concluida.getByLabel(/NF-e Saída:.*Ver detalhe/).click();
    const [download] = await Promise.all([
      page.waitForEvent('download'), concluida.getByRole('button', { name: 'Baixar seleção de XMLs' }).click(),
    ]);
    assert.equal(download.suggestedFilename(), 'selecao-xml-2026-10-nfe_saida.json');
    assert.deepEqual(JSON.parse(fs.readFileSync(await download.path(), 'utf8')), {
      empresa: '160012345', tipo: 'nfe_saida', competencia: '2026-10', selecionados: {
        ['1'.repeat(44)]: { arquivo: 'NF-e Saida 2026-10.zip', sha256: 'a'.repeat(64) },
        ['2'.repeat(44)]: { arquivo: 'NF-e Saida 2026-10.xml', sha256: 'b'.repeat(64) },
      },
    });
    await page.setViewportSize({ width: 1440, height: 1000 });
  });
  await teste('Celular: cartões das tabelas usam a largura toda e nada sai pela borda', async () => {
    await page.setViewportSize({ width: 360, height: 800 });
    await page.goto(`${url}/painel/empresas`);
    // antes, as células herdavam a largura percentual das colunas (13%) e "Origem e serviços" quebrava letra por letra
    const empresa = await page.locator('.empresas-tabela tbody tr').first().evaluate((tr) => {
      const linha = tr.getBoundingClientRect().width;
      return [...tr.querySelectorAll('td.col-origem, td.col-acesso, td.col-mei')].map((td) => td.getBoundingClientRect().width / linha);
    });
    assert.ok(empresa.every((f) => f > 0.8), JSON.stringify(empresa));
    await page.goto(`${url}/painel/agendamentos/execucao-outubro`);
    const grade = page.getByRole('region', { name: 'Tarefas por empresa e serviço' });
    const sobra = await grade.evaluate((el) => {
      const borda = el.getBoundingClientRect().right;
      return Math.max(...[...el.querySelectorAll('.tarefa-detalhe summary, .celula-tarefa')].map((x) => x.getBoundingClientRect().right - borda));
    });
    assert.ok(sobra <= 0, `"Ver detalhe" passa ${sobra}px da borda`);
    // rótulo e valor na mesma linha (ficha), não em duas colunas de rótulos
    const ficha = await grade.locator('tbody td[data-label]:not([data-vazio])').first().evaluate((td) => {
      const r = td.getBoundingClientRect(), s = td.querySelector('summary, .celula-tarefa').getBoundingClientRect();
      return { largura: r.width / td.closest('tr').getBoundingClientRect().width, mesmaLinha: s.top - r.top < 20 };
    });
    assert.ok(ficha.largura > 0.9 && ficha.mesmaLinha, JSON.stringify(ficha));
    await page.goto(`${url}/painel/agendamentos`);
    const titulo = page.getByRole('region', { name: 'Lista de agendamentos' }).locator('tbody tr').first().locator('td.cel-titulo');
    assert.equal(await titulo.evaluate((td) => getComputedStyle(td, '::before').content), 'none');
    assert.equal(await titulo.evaluate((td) => td.getBoundingClientRect().top - td.closest('tr').getBoundingClientRect().top < 20), true, 'a competência abre o cartão');
    const detalhe = page.getByRole('region', { name: 'Lista de agendamentos' }).locator('tbody tr').first().locator('td.cel-acoes a');
    assert.equal(await detalhe.evaluate((a) => a.classList.contains('secundario') && a.querySelectorAll('svg path').length === 1), true,
      'detalhes do agendamento usam a seta, como na seleção de empresas do Monitor NFC-e');
    await acessivel(page);
    await page.setViewportSize({ width: 1440, height: 1000 });
  });
  await teste('Computador: quadros lado a lado terminam juntos e a tabela da equipe vai até a borda', async () => {
    for (const width of [1024, 1280, 1920]) {
      await page.setViewportSize({ width, height: 900 });
      await page.goto(`${url}/painel`);
      const [cert, mei] = await page.evaluate(() => ['titulo-certificados', 'titulo-mei'].map((id) =>
        Math.round(document.getElementById(id).closest('section').lastElementChild.getBoundingClientRect().bottom)));
      assert.ok(Math.abs(cert - mei) <= 1, `Visão geral em ${width}px: certificados ${cert}, MEI ${mei}`);
      await page.goto(`${url}/painel/perfil`);
      const colunas = await page.locator('.colunas-quadros > div').evaluateAll((cols) => cols.map((c) => Math.round(c.lastElementChild.getBoundingClientRect().bottom)));
      assert.ok(Math.abs(colunas[0] - colunas[1]) <= 1, `Meu perfil em ${width}px: ${colunas}`);
      const equipe = await navegador.newContext({ viewport: { width, height: 900 }, extraHTTPHeaders: { 'x-interface-equipe': 'completa' } });
      const pe = await equipe.newPage();
      await pe.goto(`${url}/painel/equipe`);
      const linhas = await pe.getByRole('region', { name: 'Integrantes da equipe' }).first().evaluate((el) =>
        [...el.querySelectorAll('tbody tr')].map((tr) => [Math.round(tr.lastElementChild.getBoundingClientRect().right), Math.round(tr.getBoundingClientRect().right)]));
      assert.ok(linhas.length >= 2 && linhas.every(([celula, linha]) => celula === linha && linha === linhas[0][1]), `Equipe em ${width}px: ${JSON.stringify(linhas)}`);
      await equipe.close();
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
  });
  await teste('Fila: pausar e retomar, cancelar em coleta, parada pendente e antecipar a repetição', async () => {
    const contexto = await navegador.newContext({ viewport: { width: 1440, height: 1000 }, extraHTTPHeaders: { 'x-interface-fila': '1' }, reducedMotion: 'reduce' });
    const p = await contexto.newPage();
    const falhas = []; p.on('pageerror', (e) => falhas.push(e.message));
    const capturar = async (nome) => { if (process.env.CAPTURAS) await p.screenshot({ path: path.join(process.env.CAPTURAS, `${nome}.png`), fullPage: true }); };
    await p.goto(`${url}/painel/agendamentos/00000000-0000-4000-8000-0000000000f1`);
    await p.getByText('Aguardando a entrega anterior: 2', { exact: true }).waitFor();
    await capturar('andamento');
    await p.getByRole('button', { name: 'Cancelar agendamento', exact: true }).click();
    const dialogo = p.getByRole('dialog', { name: 'Cancelar este agendamento?' });
    assert.match(await dialogo.innerText(), /2 empresas não serão coletadas, 1 empresa em coleta será interrompida e 1 empresa deixa de esperar o Drive\./);
    await acessivel(p, 'dialog[open]'); await capturar('cancelar');
    await dialogo.getByRole('button', { name: 'Cancelar agendamento', exact: true }).click();
    const falhou = p.getByRole('alert').filter({ hasText: 'Não foi possível cancelar. O agendamento continua como estava.' });
    await falhou.waitFor();
    assert.doesNotMatch(await falhou.innerText(), /técnica/);
    await p.getByRole('button', { name: 'Pausar agendamento', exact: true }).click();
    await p.getByText(/Pausando: 1 empresa que já começou está terminando\. 2 empresas esperam você retomar\./).waitFor();
    await acessivel(p); await capturar('pausado');
    await p.setViewportSize({ width: 390, height: 844 });
    assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await capturar('pausado-celular');
    await p.getByRole('button', { name: 'Retomar agendamento', exact: true }).click();
    await p.getByRole('button', { name: 'Pausar agendamento', exact: true }).waitFor();
    await p.setViewportSize({ width: 1440, height: 1000 });
    await p.goto(`${url}/painel/agendamentos/00000000-0000-4000-8000-0000000000f2`);
    await p.getByText('Cancelando: 2', { exact: true }).waitFor();
    assert.equal(await p.getByRole('button', { name: /Pausar|Cancelar/ }).count(), 0);
    await p.goto(`${url}/painel/agendamentos/00000000-0000-4000-8000-0000000000f3`);
    await p.getByRole('button', { name: 'Reprocessar agora (1)', exact: true }).waitFor();
    await acessivel(p); await capturar('repeticao');
    assert.equal(await p.getByText(/fora do reprocessamento/).count(), 0, 'antecipar ainda alcança todas');
    await p.goto(`${url}/painel/agendamentos/00000000-0000-4000-8000-0000000000f5`);
    await p.getByText(/2 empresas têm erros que ficaram fora do reprocessamento/).waitFor();
    assert.equal(await p.getByRole('button', { name: /Reprocessar/ }).count(), 0);
    await acessivel(p); await capturar('fora-da-repeticao');
    await p.goto(`${url}/painel/agendamentos/00000000-0000-4000-8000-0000000000f7`);
    const suspensao = p.getByRole('status').filter({ hasText: 'A coleta de 2 empresas foi cancelada porque o escritório foi suspenso.' });
    await suspensao.waitFor();
    assert.equal(await suspensao.getByRole('link', { name: 'faça um novo pedido' }).getAttribute('href'), '/painel/agendar');
    await p.getByText('Concluído: 3', { exact: true }).waitFor(); await p.getByText('Cancelado: 3', { exact: true }).waitFor();
    for (const tema of ['claro', 'escuro']) for (const width of [390, 1440]) {
      await p.evaluate((x) => { document.documentElement.dataset.tema = x; }, tema); await p.setViewportSize({ width, height: 900 });
      assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      await acessivel(p); await capturar(`suspenso-${tema}-${width}`);
    }
    assert.deepEqual(falhas, []);
    await contexto.close();
  });
  await teste('Entrega parada: motivo, caminho certo e tentar agora', async () => {
    const contexto = await navegador.newContext({ viewport: { width: 1440, height: 900 }, extraHTTPHeaders: { 'x-interface-fila': '1' }, reducedMotion: 'reduce' });
    const p = await contexto.newPage();
    const falhas = []; p.on('pageerror', (e) => falhas.push(e.message));
    const capturar = async (nome) => { if (process.env.CAPTURAS) await p.screenshot({ path: path.join(process.env.CAPTURAS, `${nome}.png`), fullPage: true }); };
    await p.goto(`${url}/painel/agendamentos/00000000-0000-4000-8000-0000000000f8`);
    const faixa = p.locator('.entrega-parada');
    await faixa.getByText(/A entrega de 3 empresas ao Drive está parada desde 15\/11\/2026/).waitFor();
    assert.equal(await faixa.getByRole('listitem').count(), 3);
    await faixa.getByText(/^Ateliê Ponto Fino: O Drive já tem/).waitFor();
    assert.equal(await faixa.getByText('estão guardados').count(), 0, 'um deles se perdeu');
    assert.equal(await faixa.getByRole('link', { name: 'Fazer um novo pedido' }).getAttribute('href'), '/painel/agendar');
    const botao = faixa.getByRole('button', { name: 'Tentar agora', exact: true });
    for (const tema of ['claro', 'escuro']) for (const width of [390, 1440]) {
      await p.evaluate((x) => { document.documentElement.dataset.tema = x; }, tema); await p.setViewportSize({ width, height: 900 });
      assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
      assert.ok((await botao.boundingBox()).height >= 44, 'alvo de toque');
      await acessivel(p); await capturar(`entrega-parada-${tema}-${width}`);
    }
    await botao.click();
    await faixa.getByText('Pedido recebido. O robô tenta de novo na próxima passada.').waitFor();
    assert.equal(await botao.count(), 0);
    await p.goto(`${url}/painel/agendamentos/00000000-0000-4000-8000-0000000000f9`);
    await botao.click();
    const erro = faixa.getByRole('alert');
    await erro.waitFor();
    await faixa.getByText('Os arquivos já coletados estão guardados.').waitFor();
    assert.equal(await erro.innerText(), 'Não foi possível avisar o robô. Ele continua tentando sozinho.');
    await acessivel(p); await capturar('entrega-parada-erro');
    assert.deepEqual(falhas, []);
    await contexto.close();
  });
  await teste('Agendar com outro pedido em andamento pergunta o que fazer; repetir pedido concluído pede confirmação', async () => {
    const contexto = await navegador.newContext({ viewport: { width: 390, height: 844 }, extraHTTPHeaders: { 'x-interface-fila': '1' }, reducedMotion: 'reduce' });
    const p = await contexto.newPage();
    const envios = []; p.on('request', (r) => { if (r.headers()['next-action']) envios.push(r.postData() ?? ''); });
    const conferir = async (n) => {
      await p.goto(`${url}/painel/agendar?origem=sefaz&fonte=cadastro&org=org-1`);
      for (let i = 0; i < n; i++) await p.locator('input[name=empresas]').nth(i).check();
      await p.getByRole('button', { name: 'Conferir empresas', exact: true }).click();
      await p.getByRole('group', { name: 'Já existe um pedido em andamento' }).waitFor();
    };
    await conferir(2);
    assert.ok(await p.getByRole('radio', { name: 'Esperar terminar' }).isChecked(), 'esperar é o padrão: não mexe no que está rodando');
    await p.getByRole('radio', { name: 'Cancelar o atual' }).focus();
    await p.getByRole('radio', { name: 'Cancelar o atual' }).check();
    await acessivel(p); assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    if (process.env.CAPTURAS) await p.locator('.conferencia-planilha').screenshot({ path: path.join(process.env.CAPTURAS, 'escolha-celular.png') });
    await p.getByRole('button', { name: 'Confirmar agendamento', exact: true }).click();
    const aviso = p.getByRole('group', { name: /Este pedido já foi concluído em 15\/11\/2026/ });
    await aviso.waitFor(); assert.ok(await aviso.evaluate((e) => e === document.activeElement), 'o foco vai ao aviso');
    assert.equal(await p.getByRole('button', { name: 'Confirmar agendamento' }).count(), 0); await acessivel(p);
    if (process.env.CAPTURAS) await p.locator('.conferencia-planilha').screenshot({ path: path.join(process.env.CAPTURAS, 'nova-consulta-celular.png') });
    assert.match(envios.at(-1), /"escolha":"cancelar"/); assert.match(envios.at(-1), /"novaCaptura":false/);
    await aviso.getByRole('button', { name: 'Consultar de novo' }).click();
    await p.getByRole('link', { name: /Acompanhar/ }).first().waitFor();
    assert.match(envios.at(-1), /"novaCaptura":true/);
    await conferir(3);
    await p.getByRole('button', { name: 'Confirmar agendamento', exact: true }).click();
    const recusa = p.locator('.faixa.erro').filter({ hasText: 'já está em andamento' });
    await recusa.waitFor();
    assert.doesNotMatch(await recusa.innerText(), /técnico/);
    await contexto.close();
  });
  await teste('Suspender escritório pede confirmação; desistir não envia nada e confirmar envia o pedido', async () => {
    // página própria: a base fictícia recusa a escrita do pedido confirmado, e esse é o único erro aceito aqui
    const contexto = await navegador.newContext({ viewport: { width: 1440, height: 1000 } });
    const pagina = await contexto.newPage();
    const falhas = [], envios = [], outros = [];
    pagina.on('pageerror', (e) => falhas.push(e.message));
    pagina.on('request', (r) => {
      if (r.method() !== 'POST') return;
      if (r.headers()['next-action']) envios.push(r.postData() ?? ''); else outros.push(new URL(r.url()).pathname);
    });
    await pagina.goto(`${url}/painel/equipe`);
    const botao = pagina.getByRole('button', { name: 'Suspender escritório' }).first();
    const dialogo = pagina.getByRole('dialog', { name: /Deseja realmente suspender o escritório/ });
    await botao.click();
    await dialogo.waitFor();
    assert.match(await dialogo.innerText(), /todos os trabalhos continuam/);
    assert.match(await dialogo.evaluate((d) => document.getElementById(d.getAttribute('aria-describedby'))?.textContent ?? ''), /coletas que não terminaram serão canceladas.*será preciso um novo pedido.*O que já foi coletado fica guardado/i);
    assert.match(await botao.getAttribute('aria-label'), /^Suspender escritório .+/, 'o botão diz de qual escritório');
    await acessivel(pagina, 'dialog[open]');
    if (process.env.CAPTURAS) await pagina.screenshot({ path: path.join(process.env.CAPTURAS, 'suspender-dialogo.png') });
    await dialogo.getByRole('button', { name: 'Manter ativo' }).click();
    await dialogo.waitFor({ state: 'hidden' });
    await botao.click();
    await pagina.keyboard.press('Escape');
    await dialogo.waitFor({ state: 'hidden' });
    await aguardar(300);
    assert.deepEqual([envios, outros], [[], []], 'desistir (Manter ativo ou Escape) não pode enviar o pedido');
    assert.deepEqual(falhas, []);
    await botao.click();
    const resposta = pagina.waitForResponse((r) => Boolean(r.request().headers()['next-action']));
    await pagina.route('**/painel/equipe', async (rota) => { await aguardar(600); await rota.continue(); });
    await dialogo.getByRole('button', { name: 'Suspender escritório', exact: true }).click();
    const andamento = pagina.getByText('Suspendendo...', { exact: true });
    await andamento.waitFor();
    assert.ok(await andamento.isDisabled(), 'o pedido em andamento não pode ser repetido');
    await resposta;
    await aguardar(300);
    assert.equal(envios.length, 1, 'confirmar envia o pedido uma vez');
    assert.match(envios[0], /suspender/);
    assert.match(envios[0], /org-1/);
    const cartao = pagina.locator('section').filter({ has: pagina.getByRole('heading', { name: 'Contabilidade Horizonte' }) });
    const aviso = cartao.getByRole('alert');
    await aviso.waitFor({ timeout: 7000 });
    assert.match(await aviso.innerText(), /Não foi possível confirmar a alteração/);
    assert.doesNotMatch(await aviso.innerText(), /Comparação: escrita desativada/);
    assert.equal(new URL(pagina.url()).search, '');
    assert.deepEqual(falhas, []);
    assert.deepEqual(outros, []);
    await pagina.reload();
    await botao.waitFor();
    assert.equal(await aviso.count(), 0);
    await contexto.close();
  });
  await teste('Gráfico do MEI tem altura limitada, texto no tamanho real e legenda fora das barras', async () => {
    for (const [width, height] of [[1024, 768], [1280, 800], [1920, 1080], [2560, 1440]]) {
      await page.setViewportSize({ width, height });
      await page.goto(`${url}/painel/mei/161234567`);
      const svg = page.getByRole('img', { name: 'Faturamento e compras por mês' });
      await svg.waitFor();
      const g = await svg.evaluate((el) => ({ altura: el.getBoundingClientRect().height, largura: el.getBoundingClientRect().width,
        vb: el.viewBox.baseVal.width, fonte: el.querySelector('.eixo').getBoundingClientRect().height, textos: el.querySelectorAll('.referencia text').length }));
      assert.ok(g.altura <= 340 && g.altura < height * 0.5, `${width}px: gráfico com ${g.altura}px de altura`);
      assert.ok(Math.abs(g.largura - g.vb) <= 1, `${width}px: o desenho não é ampliado (${g.largura} x ${g.vb})`);
      assert.ok(g.fonte < 18, `${width}px: rótulo do eixo com ${g.fonte}px`);
      assert.equal(g.textos, 0, 'os rótulos das linhas de referência saíram de cima das barras');
    }
    const legenda = page.getByRole('list', { name: 'Linhas de referência' });
    assert.deepEqual((await legenda.getByRole('listitem').allTextContents()).map((t) => t.replace(/\s+/g, ' ').trim()), ['Média do limite de faturamento: R$ 6.750/mês', 'Média do limite de compras: R$ 5.400/mês']);
    // dica de um mês sem consulta (dezembro): o nome do mês numa linha, a observação na linha de baixo
    const area = page.locator('.grafico-area');
    const caixa = await area.boundingBox();
    const dica = page.locator('.dica');
    for (let i = 0; i < 60 && !(await dica.isVisible()); i++) { // o gráfico só reage ao mouse depois de a página carregar por inteiro
      await page.mouse.move(caixa.x + caixa.width - 30 - (i % 2), caixa.y + caixa.height / 2);
      await page.waitForTimeout(100);
    }
    await dica.waitFor();
    const [mes, obs] = await dica.evaluate((el) => [el.querySelector(':scope > b'), el.querySelector(':scope > .suave')].map((x) => x.getBoundingClientRect().toJSON()));
    assert.match(await dica.innerText(), /^Dezembro\nainda não consultado$/);
    assert.ok(obs.top >= mes.bottom - 1, JSON.stringify({ mes, obs }));
    await page.getByRole('tab', { name: 'Acumulado no ano' }).click();
    assert.equal(await legenda.getByRole('listitem').count(), 3);
    await acessivel(page);
    await page.setViewportSize({ width: 1440, height: 1000 });
  });
  await teste('Erro técnico do robô aparece em português simples, com o original recolhido para o suporte', async () => {
    await page.setViewportSize({ width: 1280, height: 800 });
    await page.goto(`${url}/painel/monitor/empresa-3`);
    const main = page.locator('main');
    await main.getByText('Não foi possível contato com o Ambiente Nacional da NF-e.', { exact: true }).waitFor();
    const visivel = await main.evaluate((el) => el.innerText);
    assert.doesNotMatch(visivel, /HTTPSConnectionPool|SSLError|CERTIFICATE_VERIFY_FAILED|asmx/, 'nada técnico à vista');
    const detalhe = main.locator('details.detalhe-tecnico');
    assert.equal(await detalhe.getAttribute('open'), null);
    await detalhe.locator('summary').click();
    assert.match(await detalhe.locator('code').innerText(), /CERTIFICATE_VERIFY_FAILED/);
    await acessivel(page);
    await page.goto(`${url}/painel/monitor`);
    await page.getByRole('searchbox').first().fill('Padaria Central').catch(() => {});
    assert.doesNotMatch(await page.locator('main').evaluate((el) => el.innerText), /HTTPSConnectionPool/);
    await page.setViewportSize({ width: 1440, height: 1000 });
  });
  await teste('Falha de notificações mostra erro e permite tentar novamente', async () => {
    await page.route('**/api/notificacoes', (route) => route.fulfill({ status: 503, body: '{}' }));
    await page.locator('.sino-botao').click();
    await page.getByText('Não foi possível atualizar os avisos.', { exact: true }).waitFor();
    await page.unroute('**/api/notificacoes');
    await page.route('**/api/notificacoes', (route) => route.fulfill({ contentType: 'application/json', body: '{"avisos":[]}' }));
    await page.getByRole('button', { name: 'Tentar novamente', exact: true }).click();
    await page.getByText('Tudo em dia. Nenhum aviso agora.', { exact: true }).waitFor();
    await page.getByRole('button', { name: 'Fechar notificações', exact: true }).click();
    await page.unroute('**/api/notificacoes');
  });
  await teste('Sino mantém XML divergente de competência antiga e abre a conferência da execução', async () => {
    const ctx = await navegador.newContext({ extraHTTPHeaders: { 'x-interface-conferencia-xml': '1' } });
    try {
      const p = await ctx.newPage();
      await p.goto(`${url}/painel`);
      await p.getByRole('button', { name: /^Notificações/ }).click();
      const aviso = p.getByRole('link', { name: /XMLs divergentes em Ateliê Ponto Fino/ });
      await aviso.waitFor();
      assert.equal(await aviso.count(), 1);
      assert.match(await aviso.innerText(), /09\/2026.*Aviso do Sistema\.txt/s);
      assert.match(await aviso.innerText(), /PDF das notas sem divergência ainda está incompleto.*PDFs danificados/s);
      const pdf = p.getByRole('link', { name: /PDF das notas de Ateliê Ponto Fino precisa de atenção/ });
      assert.equal(await pdf.count(), 1);
      assert.match(await pdf.innerText(), /Entrada.*Os XML estão completos/s);
      assert.equal(await aviso.getAttribute('href'), '/painel/agendamentos/xml-conferencia');
      await aviso.click();
      await p.waitForURL(`${url}/painel/agendamentos/xml-conferencia`);
      await p.getByRole('rowheader', { name: /Ateliê Ponto Fino/ }).waitFor();
      await p.locator('summary[aria-label*="Erro. Ver detalhe de Ateliê Ponto Fino"]').click();
      assert.match(await p.locator('.tarefa-texto').innerText(), /XMLs divergentes.*Subtotal parcial de R\$ 89,21/s);

      const respostaParcial = await ctx.request.get(`${url}/api/notificacoes`, {
        headers: { 'x-interface-conferencia-xml': 'falha' },
      });
      assert.ok(respostaParcial.ok());
      const { avisos } = await respostaParcial.json();
      assert.ok(avisos.some((a) => a.titulo === 'Conferência de XMLs com consulta parcial'));
      assert.equal(avisos.filter((a) => a.titulo === 'XMLs divergentes em Ateliê Ponto Fino').length, 1);
    } finally {
      await ctx.close();
    }
  });
  await teste('Sino avisa PDF pendente e PDF refeito, e esquece a competência já resolvida', async () => {
    const ctx = await navegador.newContext({ extraHTTPHeaders: { 'x-interface-pdf-aviso': '1' } });
    try {
      const resposta = await ctx.request.get(`${url}/api/notificacoes`);
      assert.ok(resposta.ok());
      const { avisos } = await resposta.json();
      const pdf = avisos.filter((a) => /^PDF das notas de /.test(a.titulo));
      assert.equal(pdf.length, 2);  // nov/2026: NF-e (pendente) e CT-e (refeito); out/2026 já saiu limpo
      const pendente = pdf.find((a) => /NF-e/.test(a.texto));
      assert.match(pendente.texto, /11\/2026.*PDF de uma nota ainda não foi gerado.*XML estão completos/s);
      assert.equal(pendente.gravidade, 'erro');
      const refeito = pdf.find((a) => /CT-e/.test(a.texto));
      assert.match(refeito.texto, /Um PDF estava danificado e foi refeito/);
      assert.equal(refeito.gravidade, 'alerta');
      assert.ok(pdf.every((a) => a.link === '/painel/agendamentos/xml-pdf-depois'));
      assert.ok(!avisos.some((a) => /10\/2026/.test(a.texto)));
    } finally {
      await ctx.close();
    }
  });
  await teste('Fallback sem Popover nem Anchor Positioning mantém seleção e fechamento', async () => {
    const antigo = await navegador.newContext({ viewport: { width: 390, height: 844 } });
    await antigo.addInitScript(() => {
      delete HTMLElement.prototype.popover;
      const supports = CSS.supports.bind(CSS); CSS.supports = (...args) => args.join(' ').includes('position-area') ? false : supports(...args);
    });
    const p = await antigo.newPage(); await p.goto(`${url}/painel/agendar?origem=nfse`);
    await p.waitForFunction(() => document.querySelector('#nfse-org')?.getAttribute('aria-invalid') === 'false');
    const org = p.getByRole('combobox', { name: 'Organização' }); await org.fill('Horizonte');
    await p.locator('[role=listbox][data-fallback=aberto]').waitFor(); await org.press('Enter');
    assert.equal(await p.locator('input[name=org_id]').inputValue(), 'org-1');
    await org.click(); await org.press('Escape'); assert.equal(await org.getAttribute('aria-expanded'), 'false');
    await antigo.close();
  });
  await teste('Monitor Fiscal abre NF-e e NFC-e pelo teclado e entrega o ZIP da competência', async () => {
    await page.goto(`${url}/painel`);
    const menu = page.getByRole('navigation', { name: 'Painel', exact: true });
    const botao = menu.getByRole('button', { name: 'Monitor Fiscal', exact: true });
    const nfce = menu.getByRole('link', { name: /^NFC-e \(65\)/ });
    const nfe = menu.getByRole('link', { name: /^NF-e \(55\)/ });
    for (const width of [1440, 390, 320]) {
      await page.setViewportSize({ width, height: 900 });
      const larguraInicial = await page.evaluate(() => document.documentElement.scrollWidth);
      if (width < 861) await page.getByRole('button', { name: 'Abrir menu', exact: true }).click(); // no celular, o menu é uma gaveta
      await botao.press('Enter');
      assert.equal(await botao.getAttribute('aria-expanded'), 'true');
      await nfce.waitFor();
      assert.ok(await nfe.isVisible());
      const id = await botao.getAttribute('aria-controls');
      assert.ok(await page.locator(`#${id}`).evaluate(el => el.scrollWidth <= el.clientWidth && el.offsetWidth <= innerWidth));
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth) <= larguraInicial);
      await botao.press('Enter');
      assert.equal(await botao.getAttribute('aria-expanded'), 'false');
      assert.equal(await nfce.count(), 0);
      if (width < 861) await page.keyboard.press('Escape');
    }
    await page.setViewportSize({ width: 1440, height: 900 });
    await botao.press('Enter');
    await nfce.press('Enter');
    await page.getByRole('heading', { name: /NFC-e \(65\).*Cupons de venda/ }).waitFor();
    assert.equal(await nfce.getAttribute('aria-current'), 'page');
    assert.equal(await nfe.getAttribute('aria-current'), null);
    await page.getByRole('link', { name: 'Mercado Sol', exact: true }).click();
    await page.locator('.nfce-topo .menu-acoes > summary').click();
    const pacote = page.getByRole('link', { name: 'Baixar pacote da competência' });
    const resposta = await contexto.request.get(`${url}${await pacote.getAttribute('href')}`);
    assert.equal(resposta.status(), 200);
    const zip = await resposta.body();
    const valores = new Map();
    for (let i = 0; zip.readUInt32LE(i) === 0x04034b50;) {
      const tamanho = zip.readUInt32LE(i + 18);
      const nome = zip.readUInt16LE(i + 26);
      const inicio = i + 30 + nome + zip.readUInt16LE(i + 28);
      const xml = zip.subarray(inicio, inicio + tamanho).toString();
      valores.set(zip.subarray(i + 30, i + 30 + nome).toString(),
        Math.round(Number(xml.match(/<vNF>([0-9.]+)<\/vNF>/)[1]) * 100));
      i = inicio + tamanho;
    }
    assert.equal(valores.size, 13);
    assert.equal([...valores.values()].reduce((a, b) => a + b, 0), 1024440);
    await nfe.press('Enter');
    await page.waitForURL('**/painel/monitor');
    assert.equal(await nfe.getAttribute('aria-current'), 'page');
    assert.equal(await nfce.getAttribute('aria-current'), null);
  });
  await teste('Administrador vê os saldos das APIs pagas e o alerta quando um saldo acaba', async () => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto(`${url}/painel`);
    const secao = page.getByRole('region', { name: 'Saldos das APIs pagas' });
    await secao.waitFor();
    const cartoes = secao.locator('li');
    assert.equal(await cartoes.count(), 3);
    assert.match(await secao.innerText(), /2 serviços pagos precisam de atenção/);
    assert.ok(await page.getByRole('link', { name: '2 serviços pagos precisam de atenção' }).isVisible(), 'aviso no topo leva aos saldos');
    assert.match(await cartoes.nth(0).innerText(), /Meu Danfe[\s\S]*Créditos esgotados[\s\S]*R\$\s?1,20 no mês/);
    assert.match(await cartoes.nth(1).innerText(), /2Captcha[\s\S]*Saldo baixo[\s\S]*US\$\s?1,80/);
    assert.match(await cartoes.nth(2).innerText(), /Brevo[\s\S]*BREVO_API_KEY/);
    const link = cartoes.nth(0).getByRole('link', { name: /Comprar créditos no Meu Danfe/ });
    assert.equal(await link.getAttribute('target'), '_blank');
    assert.ok((await link.boundingBox()).height >= 44, 'link de recarga com área de toque de 44 px');
    await acessivel(page);
    await secao.screenshot({ path: '/tmp/saldos-1280.png' });
    const menu = page.locator('nav#menu-painel');
    assert.equal(await menu.locator('svg.icone-marca').count() >= 8, true, 'menu lateral com os ícones no estilo do símbolo LV');
    await menu.screenshot({ path: '/tmp/menu-1280.png' });
    const nitido = await navegador.newContext({ viewport: { width: 1280, height: 900 }, locale: 'pt-BR', reducedMotion: 'reduce', deviceScaleFactor: 2 });
    const foto = await nitido.newPage();
    fs.mkdirSync('/tmp/capturas-visual', { recursive: true });
    for (const tema of ['escuro', 'claro']) {
      await foto.goto(`${url}/painel`);
      await foto.evaluate((t) => { document.documentElement.dataset.tema = t; }, tema);
      await foto.getByRole('region', { name: 'Saldos das APIs pagas' }).screenshot({ path: `/tmp/capturas-visual/saldos-${tema}.png` });
      await foto.locator('nav#menu-painel').screenshot({ path: `/tmp/capturas-visual/menu-${tema}.png` });
      await foto.goto(`${url}/painel/agendamentos`);
      await foto.evaluate((t) => { document.documentElement.dataset.tema = t; }, tema);
      await foto.getByRole('region', { name: 'Lista de agendamentos' }).screenshot({ path: `/tmp/capturas-visual/agendamentos-${tema}.png` });
    }
    await nitido.close();
    await page.setViewportSize({ width: 390, height: 844 });
    await secao.scrollIntoViewIfNeeded();
    const largura = await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
    assert.ok(largura, 'sem rolagem lateral no celular');
    await page.setViewportSize({ width: 1440, height: 1000 });
  });
  await teste('NF-e (55) separa recebidas e emitidas; emitidas mostram séries, nota sem XML e o ZIP da competência', async () => {
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.goto(`${url}/painel/monitor`);
    const abas = page.getByRole('navigation', { name: 'NF-e recebidas ou emitidas' });
    assert.equal(await abas.getByRole('link', { name: /NF-e Recebidas/ }).getAttribute('aria-current'), 'page');
    await abas.getByRole('link', { name: /NF-e Emitidas/ }).click();
    await page.getByRole('heading', { name: /NF-e \(55\).*Emitidas/ }).waitFor();
    const menu = page.getByRole('navigation', { name: 'Painel', exact: true });
    assert.equal(await menu.getByRole('link', { name: /^NF-e \(55\)/ }).getAttribute('aria-current'), 'page');
    assert.equal(await abas.getByRole('link', { name: /NF-e Emitidas/ }).getAttribute('aria-current'), 'page');
    const tabela = page.getByRole('table', { name: 'Empresas com captura de NF-e emitidas' });
    assert.ok(await tabela.getByText('Falta nota de referência', { exact: true }).isVisible());
    assert.ok(await tabela.getByText('1 sem XML', { exact: true }).isVisible());
    await acessivel(page);
    await tabela.getByRole('link', { name: 'Mercado Sol', exact: true }).click();
    await page.getByRole('heading', { name: 'Captura por série' }).waitFor();
    const serie = page.getByRole('switch', { name: 'Captura da série 1' });
    assert.equal(await serie.getAttribute('aria-checked'), 'true');
    assert.ok(await page.getByText('1 série ativa', { exact: true }).isVisible());
    assert.ok(await page.getByPlaceholder('Adicionar série ou trocar a referência: chave de uma NF-e emitida').isVisible());
    const notas = page.getByRole('table', { name: 'NF-e emitidas pela empresa' });
    assert.ok(await notas.getByText('VENDA DE MERCADORIA').first().isVisible());
    assert.ok(await notas.getByText('Sem XML', { exact: true }).isVisible());
    await acessivel(page);
    const pacote = page.getByRole('link', { name: /NF-e emitidas \d{4}-\d{2}\.zip/ });
    const resposta = await contexto.request.get(`${url}${await pacote.getAttribute('href')}`);
    assert.equal(resposta.status(), 200);
    const zip = await resposta.body();
    let arquivos = 0;
    for (let i = 0; zip.readUInt32LE(i) === 0x04034b50; arquivos++) {
      i += 30 + zip.readUInt16LE(i + 26) + zip.readUInt16LE(i + 28) + zip.readUInt32LE(i + 18);
    }
    assert.equal(arquivos, 5); // 7 do mês: uma cancelada e uma sem XML ficam de fora
    // chave errada aparece no próprio campo, sem sair da página
    await page.getByPlaceholder('Adicionar série ou trocar a referência: chave de uma NF-e emitida').fill('123');
    await page.getByRole('button', { name: 'Salvar', exact: true }).click();
    await page.getByRole('alert').filter({ hasText: 'precisa de 44' }).waitFor();
    for (const width of [1024, 390]) {
      await page.setViewportSize({ width, height: 900 });
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${width}px`);
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
  });
  await teste('Monitores: intervalo sem notas, trecho não procurado, número sem resposta e data estimada aparecem e são explicados', async () => {
    for (const [caminho, tabela] of [['nfce/nfce-pulo', /NFC-e/], ['emitidas/emit-pulo', 'NF-e emitidas pela empresa']]) {
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: 900 });
        await page.goto(`${url}/painel/monitor/${caminho}`);
        const intervalo = page.locator('details', { hasText: 'sem notas do nº 700 ao nº 999' });
        await intervalo.locator('summary').click();
        assert.ok(await intervalo.getByText(/informe a chave da última delas/).isVisible());
        await acessivel(page);
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${caminho} ${width}px`);
        await intervalo.locator('summary').click();
        const salto = page.locator('details', { hasText: 'nº 1004 a 4999 não procurados' });
        await salto.locator('summary').click();
        assert.ok(await salto.getByText(/A numeração da série deu um salto/).isVisible());
        await acessivel(page);
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${caminho} ${width}px`);
        await salto.locator('summary').click();
        const mudo = page.locator('details', { hasText: 'nº 1002 sem resposta da SEFAZ' });
        await mudo.locator('summary').click();
        assert.ok(await mudo.getByText(/A nota pode existir/).isVisible());
        assert.ok(await mudo.getByText(/com nota sem chave: 999\. A SEFAZ informou que a nota existe/).isVisible());
        assert.equal(await mudo.getByText(/não existem/).count(), 0);
        await mudo.locator('summary').click();
        assert.equal(await page.getByText('data estimada', { exact: true }).count(), 1);
      }
      assert.ok(await page.getByRole('table', { name: tabela }).count());
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
  });
  await teste('Monitores: o salto da numeração é avisado e o escritório confirma a ciência pelo teclado', async () => {
    for (const caminho of ['nfce/nfce-pulo', 'emitidas/emit-pulo']) {
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: 900 });
        await page.goto(`${url}/painel/monitor/${caminho}`);
        const alheio = page.locator('details', { hasText: 'salto do nº 6.001 ao nº 6.400' });
        await alheio.locator('summary').click();
        assert.ok(await alheio.getByText('O escritório ainda não confirmou a ciência.').isVisible());
        assert.equal(await alheio.getByRole('button').count(), 0);
        await alheio.locator('summary').click();
        const salto = page.locator('details', { hasText: 'salto do nº 201 ao nº 1.899' });
        assert.ok(await page.locator('.detalhe-vago > summary').evaluateAll((l) => l.every((x) => {
          const quadro = x.closest('li, .faixa-cobertura').getBoundingClientRect();
          return x.getBoundingClientRect().right <= quadro.right;
        })), `selo fora do quadro: ${caminho} ${width}px`);
        await salto.locator('summary').click();
        assert.ok(await salto.getByText(/pulou estes 1\.699 números/).isVisible());
        await acessivel(page);
        assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${caminho} ${width}px`);
        if (process.env.FOTOS) await page.screenshot({ path: path.join(process.env.FOTOS, `salto-${caminho.split('/')[0]}-${width}.png`) });
        if (width === 1440) continue;
        assert.ok(await salto.getByText('aguardando ciência').isVisible());
        const confirmar = salto.getByRole('button', { name: 'Estou ciente do salto do nº 201 ao nº 1.899' });
        await confirmar.focus();
        await page.keyboard.press('Enter');
        await salto.getByText(/Ciência confirmada por Ana Fictícia em 23\/12\/2026/).waitFor();
        assert.ok(await salto.getByText('ciência confirmada', { exact: false }).first().isVisible());
        assert.equal(await salto.getByRole('button').count(), 0);
        await acessivel(page);
      }
    }
    await page.setViewportSize({ width: 1440, height: 1000 });
  });
  await teste('Pastas no Drive: confirma a pasta pelo teclado, explica cada recusa e escolhe a versão da nota', async () => {
    const foto = async (p, nome) => { if (process.env.CAPTURAS) await p.screenshot({ path: path.join(process.env.CAPTURAS, `${nome}.png`), fullPage: true }); };
    const semSobra = (p) => p.evaluate(() => document.documentElement.scrollWidth <= innerWidth);
    const alvos = (p) => p.locator('main button:visible, main summary:visible').evaluateAll((l) => l.filter((b) => b.closest('.pasta, .nota-versoes'))
      .map((b) => Math.round(b.getBoundingClientRect().height)).filter((h) => h < 44));
    const abrir = async (width, cabecalhos = {}, tema = 'escuro') => {
      const ctx = await navegador.newContext({ viewport: { width, height: 900 }, locale: 'pt-BR', reducedMotion: 'reduce', extraHTTPHeaders: { 'x-interface-pastas': '1', ...cabecalhos } });
      const p = await ctx.newPage(); p.on('pageerror', (e) => erros.push(e.message));
      await p.addInitScript((t) => localStorage.setItem('tema', t), tema);
      await p.goto(`${url}/painel/empresas/pastas`);
      await p.getByRole('heading', { name: 'Pastas no Drive', exact: true }).waitFor();
      return p;
    };
    // quem usa: duas larguras, dois temas e os dois papéis
    for (const width of [1440, 390]) for (const tema of ['claro', 'escuro']) for (const papel of ['admin', 'usuario']) {
      const p = await abrir(width, { 'x-interface-papel': papel }, tema);
      assert.ok(await semSobra(p), `${width} ${papel}`);
      assert.deepEqual(await alvos(p), [], `alvo de toque pequeno em ${width} ${papel}`);
      await acessivel(p);
      await foto(p, `pastas-${width}-${tema}-${papel}`);
      assert.equal(await p.getByRole('button', { name: /^Vale esta versão/ }).count() > 0, papel === 'admin');
      await p.context().close();
    }
    let p = await abrir(1440, { 'x-interface-papel': 'usuario' });
    const linha = (nome) => p.getByRole('listitem', { name: nome, exact: true });
    // o escritório vê a versão, mas não escolhe; e não mexe na pasta que já recebeu notas
    await p.getByText('A LotiVisse confere qual versão vale. Até a escolha, a versão 1 continua na pasta.').waitFor();
    await p.getByRole('button', { name: /Todas/ }).click();
    await p.getByRole('searchbox', { name: 'Buscar pastas' }).fill('pa');
    await linha('Padaria Central').getByText(/O robô já entregou notas nela/).waitFor();
    assert.equal(await linha('Padaria Central').getByText('Corrigir nome').count(), 0);
    await linha('Papelaria Boa Vista').getByText('No cadastro, o código é 4. A pasta continua com o código 0004.').waitFor();
    await linha('Papelaria Boa Vista').getByText('Confirmada.', { exact: true }).waitFor(); // de antes desta tela: sem data nem nome inventados
    await p.getByRole('searchbox', { name: 'Buscar pastas' }).fill('');
    await p.getByRole('button', { name: 'Próxima' }).click();
    await p.getByText('26–36 de 36').waitFor();
    await p.getByRole('searchbox', { name: 'Buscar pastas' }).fill('sabor');
    await p.getByText('1–1 de 1', { exact: true }).waitFor();
    await p.getByRole('searchbox', { name: 'Buscar pastas' }).fill('');
    await p.getByRole('button', { name: /Pendentes/ }).click();
    // recusas: o que a pessoa digitou continua no campo
    const mercado = linha('Mercado Sol');
    await mercado.getByText('O código 3 já é da pasta de Padaria Central. Confira na Domínio o código de cada uma.').waitFor();
    await mercado.getByRole('button', { name: 'Confirmar pasta de Mercado Sol' }).click();
    await mercado.getByText('Outra empresa do escritório já usa este código.', { exact: false }).waitFor();
    await mercado.getByLabel('Apelido na Domínio').fill('Falha');
    await mercado.getByRole('button', { name: /^Confirmar pasta/ }).click();
    await mercado.getByText('Não foi possível salvar agora. Tente de novo em alguns minutos.').waitFor();
    assert.equal(await mercado.getByLabel('Apelido na Domínio').inputValue(), 'Falha');
    await foto(p, 'pastas-recusa');
    await mercado.getByLabel('Código na Domínio').fill('0002');
    await mercado.getByLabel('Apelido na Domínio').fill('Mercado');
    await p.keyboard.press('Enter');
    const aviso = p.getByRole('status').filter({ hasText: 'Pasta confirmada: 0002-Mercado.' });
    await aviso.waitFor();
    assert.ok(await aviso.evaluate((el) => el === document.activeElement), 'o foco acompanha a confirmação');
    await mercado.waitFor({ state: 'detached' });
    await acessivel(p);
    await p.context().close();

    p = await abrir(390);
    // a inscrição nova assume a pasta da antiga só depois de confirmar
    const comercial = linha('Comercial São José');
    await comercial.getByRole('button', { name: /^Confirmar pasta/ }).click();
    await comercial.getByRole('button', { name: 'Passar a pasta para esta inscrição' }).click();
    await p.getByRole('dialog', { name: 'Passar a pasta para Comercial São José?' }).getByRole('button', { name: 'Passar a pasta', exact: true }).click();
    await p.getByRole('status').filter({ hasText: 'Pasta confirmada: 99-Comercial São José.' }).waitFor();
    await linha('Restaurante Sabor da Terra').getByRole('button', { name: /^Já renomeei no Drive/ }).click();
    await p.getByRole('status').filter({ hasText: 'Troca do nome no Drive registrada.' }).waitFor();
    // a escolha pede confirmação e muda o estado da nota
    const nota = p.getByRole('article', { name: 'NF-e nº 1.234, série 1' });
    assert.match(await nota.innerText(), /Item 2: Valor dos produtos.*100,00.*999,00.*Campo ide\/cNF/s);
    await nota.getByRole('button', { name: 'Vale esta versão: Versão 2 da NF-e nº 1.234, série 1' }).click();
    await p.getByRole('dialog').getByRole('button', { name: 'Usar a versão 2' }).click();
    await nota.getByText(/Escolha feita por Marina Oliveira.*O robô atualiza a pasta na próxima passada/).waitFor();
    await nota.getByText('Vale esta', { exact: true }).waitFor();
    assert.equal(await p.evaluate(() => document.activeElement.textContent), 'Vale esta', 'o foco acompanha a escolha');
    const outra = p.getByRole('article', { name: 'NF-e nº 1.235, série 1' });
    assert.equal(await outra.getByRole('button').count(), 2, 'a versão sem arquivo não pode ser escolhida');
    await outra.getByText('Sem protocolo da SEFAZ').waitFor();
    await acessivel(p);
    assert.ok(await semSobra(p));
    await foto(p, 'pastas-depois-390');
    // o sino conta o que ainda falta, e a tela Empresas leva à página
    const { avisos } = await (await p.request.get(`${url}/api/notificacoes`)).json();
    assert.ok(avisos.some((a) => a.titulo === 'Ateliê Ponto Fino está sem pasta no Drive' && /2 pedidos estão parados/.test(a.texto) && a.link === '/painel/empresas/pastas'));
    assert.equal(avisos.filter((a) => a.titulo === 'Nota em mais de uma versão em Padaria Central').length, 1);
    // outra pessoa da LotiVisse, com a tela aberta desde antes: não troca a escolha sem ver
    const q = await abrir(1440);
    for (const [tela, versao] of [[q, 'Versão 2'], [p, 'Versão 3']]) {
      await tela.getByRole('button', { name: `Vale esta versão: ${versao} da NF-e nº 1.235, série 1` }).click();
      await tela.getByRole('dialog').getByRole('button', { name: /^Usar a versão/ }).click();
      if (tela === q) await q.getByRole('article', { name: 'NF-e nº 1.235, série 1' }).getByText('Vale esta', { exact: true }).waitFor();
    }
    await outra.getByText('Esta nota mudou enquanto a tela estava aberta.', { exact: false }).waitFor();
    await outra.getByText(/Escolha feita por/).waitFor();
    // agora ela vê a escolha feita, e pode mudar
    await outra.getByRole('button', { name: /^Vale esta versão: Versão 3/ }).click();
    await p.getByRole('dialog').getByRole('button', { name: 'Usar a versão 3' }).click();
    await outra.getByRole('button', { name: /^Vale esta versão: Versão 3/ }).waitFor({ state: 'detached' });
    await outra.getByRole('button', { name: /^Vale esta versão: Versão 2/ }).waitFor();
    await q.context().close();
    await p.goto(`${url}/painel/empresas`);
    await p.getByRole('link', { name: 'Pastas no Drive', exact: true }).click();
    await p.waitForURL(`${url}/painel/empresas/pastas`);
    await p.context().close();

    // a NFS-e na mesma tela
    for (const width of [1440, 390]) for (const tema of ['claro', 'escuro']) for (const papel of ['admin', 'usuario']) {
      p = await abrir(width, { 'x-interface-pastas': 'nfse', 'x-interface-papel': papel }, tema);
      await p.getByRole('button', { name: /Todas/ }).click();
      assert.ok(await semSobra(p), `NFS-e ${width} ${papel}`);
      assert.deepEqual(await alvos(p), [], `alvo de toque pequeno em ${width} ${papel}`);
      await acessivel(p);
      await foto(p, `pastas-nfse-${width}-${tema}-${papel}`);
      assert.equal(await p.getByRole('button', { name: /^Desligar a NFS-e/ }).count(), papel === 'admin' ? 1 : 0);
      await linha('Clínica Vale Verde').getByText(`As NFS-e entram nesta pasta, mas na planilha da NFS-e o código agora é 33. Se esta não é a pasta certa, ${papel === 'admin' ? 'desligue a NFS-e' : 'fale com a LotiVisse'}.`).waitFor();
      await p.context().close();
    }
    p = await abrir(390, { 'x-interface-pastas': 'nfse' });
    await linha('Studio Aurora').getByText(/CNPJ\u00a0/).waitFor();
    const oficina = linha('Oficina Dois Irmãos');
    await oficina.getByText('O código 22, da planilha da NFS-e, não bate com o de uma inscrição estadual deste CNPJ. Corrija a coluna ID da planilha e peça a NFS-e de novo.').waitFor();
    assert.equal(await oficina.getByRole('textbox').count(), 0, 'não há o que confirmar aqui');
    await linha('Clínica Vale Verde').getByText('Conferir NFS-e', { exact: true }).waitFor();
    await linha('Gráfica Horizonte').getByText('dentro de Empresas e dentro de Consulta NFS-e', { exact: false }).waitFor();
    const { avisos: daNfse } = await (await p.request.get(`${url}/api/notificacoes`)).json();
    assert.ok(daNfse.some((a) => a.titulo === '3 empresas estão sem pasta no Drive' && /1 empresa está com o código da NFS-e a corrigir na planilha\./.test(a.texto)));
    // a pasta que nasceu só para a NFS-e já vem preenchida para a inscrição nova
    const [nova] = await p.getByRole('listitem', { name: 'Transportes Litoral', exact: true }).all();
    await nova.getByText('Esta empresa já tem a pasta 5-Litoral, criada para a NFS-e.', { exact: false }).waitFor();
    assert.deepEqual([await nova.getByLabel('Código na Domínio').inputValue(), await nova.getByLabel('Apelido na Domínio').inputValue()], ['5', 'Litoral']);
    await linha('Clínica Vale Verde').getByRole('button', { name: /^Desligar a NFS-e/ }).click();
    await p.getByRole('dialog', { name: 'Desligar a NFS-e da pasta 3-Clínica?' }).getByRole('button', { name: 'Desligar a NFS-e', exact: true }).click();
    const desligada = p.getByRole('status').filter({ hasText: 'NFS-e desligada da pasta.' });
    await desligada.waitFor();
    assert.ok(await desligada.evaluate((el) => el === document.activeElement), 'o foco acompanha a confirmação');
    await p.context().close();

    // o Monitor Fiscal: empresa que só tem monitor e o que não entrou na pasta
    for (const width of [1440, 390]) for (const tema of ['claro', 'escuro']) for (const papel of ['admin', 'usuario']) {
      p = await abrir(width, { 'x-interface-pastas': 'monitor', 'x-interface-papel': papel }, tema);
      for (const s of await p.locator('.pasta .pasta-corrigir > summary').all()) await s.click();
      assert.ok(await semSobra(p), `monitor ${width} ${papel}`);
      assert.deepEqual(await alvos(p), [], `alvo de toque pequeno em ${width} ${papel}`);
      await acessivel(p);
      await foto(p, `pastas-monitor-${width}-${tema}-${papel}`);
      assert.equal(await p.getByRole('button', { name: 'Indicar a pasta de Padaria Natal' }).count(), papel === 'admin' ? 1 : 0);
      const faltam = p.getByRole('region', { name: 'Notas do Monitor Fiscal que não entraram na pasta' });
      assert.match(await faltam.locator('.pasta').first().innerText(), /Retirada de notas canceladas.*Pastas: 3-Padaria\./s);
      await faltam.getByText(papel === 'admin' ? 'O arquivo da nota não abre ou traz outra nota dentro.' : 'O sistema não conseguiu entregar. A LotiVisse precisa conferir.').waitFor();
      await p.context().close();
    }
    p = await abrir(390, { 'x-interface-pastas': 'monitor' });
    await linha('Mercadinho Potiguar').first().getByText('Os monitores têm códigos diferentes para ela: 1 e 01.', { exact: false }).waitFor();
    assert.equal(await linha('Posto Dunas').getByRole('textbox').count(), 0, 'completa o CNPJ antes de criar outra pasta');
    await linha('Posto Dunas').getByText('No cadastro, a empresa Posto Dunas Ltda está sem CNPJ', { exact: false }).waitFor();
    await p.getByText('Ver 2 das 1.250 chaves').waitFor();
    const indicar = p.getByRole('button', { name: 'Indicar a pasta de Padaria Natal' });
    assert.ok(await indicar.isDisabled());
    await p.getByLabel('Pasta das notas sem inscrição certa').selectOption('160108003');
    await indicar.click();
    await p.getByRole('dialog', { name: 'Usar a pasta 3-Padaria?' }).getByRole('button', { name: 'Indicar esta pasta' }).click();
    const indicada = p.getByRole('status').filter({ hasText: 'Pasta indicada.' });
    await indicada.waitFor();
    assert.ok(await indicada.evaluate((el) => el === document.activeElement), 'o foco acompanha a confirmação');
    const doMonitor = (await (await p.request.get(`${url}/api/notificacoes`)).json()).avisos.map((a) => a.titulo);
    assert.ok(doMonitor.includes('Nota cancelada continua na pasta') && doMonitor.includes('Notas do Monitor Fiscal fora da pasta em Padaria Natal'));
    await p.context().close();

    p = await abrir(390, { 'x-interface-pastas': 'falha' });
    assert.equal(await p.getByRole('main').getByRole('alert').count(), 3);
    assert.ok(!/falha técnica/.test(await p.locator('main').innerText()));
    await acessivel(p); await foto(p, 'pastas-falha-390'); await p.context().close();
    p = await abrir(390, { 'x-interface-pastas': 'vazio' });
    await p.getByText('A entrega em pastas por empresa ainda não está ativa.', { exact: false }).waitFor();
    await foto(p, 'pastas-vazio-390'); await p.goto(`${url}/painel/empresas`);
    assert.equal(await p.getByRole('link', { name: 'Pastas no Drive', exact: true }).count(), 0);
    await p.context().close();
  });
  await teste('Monitor Fiscal: entrega na pasta da Domínio e pede o mês de novo', async () => {
    const foto = async (p, nome) => { if (process.env.CAPTURAS) await p.screenshot({ path: path.join(process.env.CAPTURAS, `${nome}.png`), fullPage: true }); };
    const abrir = async (width, caminho, tema = 'escuro', cenario = 'monitor') => {
      const ctx = await navegador.newContext({ viewport: { width, height: 900 }, locale: 'pt-BR', reducedMotion: 'reduce', extraHTTPHeaders: { 'x-interface-pastas': cenario, 'x-interface-papel': 'usuario' } });
      const p = await ctx.newPage(); p.on('pageerror', (e) => erros.push(e.message));
      await p.addInitScript((t) => localStorage.setItem('tema', t), tema);
      await p.goto(`${url}/painel/monitor/${caminho}`);
      return p;
    };
    const quadro = (p) => p.locator('details.entrega-pasta');
    for (const width of [1440, 390]) for (const tema of ['claro', 'escuro']) for (const [caminho, nome] of [['empresa-3', 'recebidas'], ['emitidas/emit-1', 'emitidas'], ['nfce/nfce-1', 'nfce']]) {
      const p = await abrir(width, caminho, tema), q = quadro(p);
      await q.waitFor();
      if (!await q.evaluate((d) => d.open)) await q.locator('> summary').click();
      await q.getByText('Como funciona a entrega').click();
      assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${nome} ${width}`);
      assert.deepEqual(await q.locator('button:visible, summary:visible, input:visible').evaluateAll((l) => l.map((b) => Math.round(b.getBoundingClientRect().height)).filter((h) => h < 44)), [], `${nome} ${width}`);
      await acessivel(p);
      await foto(p, `entrega-${nome}-${width}-${tema}`);
      assert.equal(await q.getByRole('button', { name: 'Entregar este mês' }).count(), nome === 'emitidas' ? 0 : 1, 'pausada não oferece o pedido');
      assert.equal(await p.getByText('Google Drive, em', { exact: false }).count(), 0, 'o caminho antigo não aparece junto');
      await p.context().close();
    }
    let p = await abrir(390, 'emitidas/emit-1');
    await quadro(p).getByText('A entrega no Drive está pausada pela LotiVisse.', { exact: false }).waitFor();
    await quadro(p).getByText('Interrompido, porque a entrega foi pausada', { exact: false }).waitFor();
    await p.context().close();
    p = await abrir(390, 'nfce/nfce-1');
    const q = quadro(p);
    await q.locator('> summary').click();
    await q.getByText('12 notas entregues. 3 notas não entraram. O motivo está em Pastas no Drive. 2 notas apagadas vieram da coleta do ATF. Para elas voltarem, peça a coleta de 11/2026. 1 arquivo não pôde voltar. Fale com a LotiVisse.').waitFor();
    const pedir = async (mes, rotulo, confirmar = 'Entregar este mês') => {
      await q.getByLabel('Mês da emissão').fill(mes);
      await q.getByRole('button', { name: 'Entregar este mês' }).click();
      const d = p.getByRole('dialog', { name: `Entregar ${rotulo} na pasta?` });
      await d.getByText('inclusive o que já foi importado na Domínio', { exact: false }).waitFor();
      await d.getByRole('button', { name: confirmar, exact: true }).click();
    };
    assert.equal(await q.getByLabel('Mês da emissão').getAttribute('max'), new Date().toLocaleDateString('sv-SE', { timeZone: 'America/Sao_Paulo' }).slice(0, 7));
    await pedir('2026-11', '11/2026', 'Voltar');
    assert.equal(await q.getByText('Em andamento.', { exact: false }).count(), 0, 'desistir não pede');
    await pedir('2026-01', '01/2026');
    await q.getByRole('alert').getByText('Não foi possível salvar agora. Tente de novo em alguns minutos.').waitFor();
    await pedir('2026-02', '02/2026');
    await q.getByText('Não havia nota nova nem apagada para entregar.', { exact: false }).waitFor();
    await p.reload({ waitUntil: 'networkidle' }); // o diálogo só abre com a página pronta
    assert.ok(await q.evaluate((d) => d.open), 'o quadro fica aberto quando o resultado acaba de chegar');
    await pedir('2026-11', '11/2026');
    await q.getByRole('status').getByText('Entrega de 11/2026 pedida.', { exact: false }).waitFor();
    await q.getByText('Em andamento. O robô entrega em alguns minutos; um mês grande leva mais.').waitFor();
    await pedir('2026-11', '11/2026');
    await q.getByRole('alert').getByText('Este mês já foi pedido e ainda está em andamento.').waitFor();
    await acessivel(p); await foto(p, 'entrega-pedida-390');
    await p.context().close();
    p = await abrir(390, 'nfce/nfce-1', 'escuro', 'falha');
    await p.getByRole('alert').getByText('Não foi possível consultar a entrega na pasta agora.', { exact: false }).waitFor();
    assert.equal(await quadro(p).count(), 0);
    assert.ok(!/falha técnica/.test(await p.locator('main').innerText()));
    await p.context().close();
    p = await abrir(390, 'nfce/nfce-1', 'claro', 'vazio'); // sem a rota, a tela é a de antes
    await p.locator('details.menu-acoes > summary').first().click();
    await p.getByText('MMAAAA/NFC-e Emitidas').waitFor();
    assert.equal(await quadro(p).count(), 0);
    await p.context().close();
  });
  await teste('Monitor Fiscal: procura na SEFAZ a nota que não consta no acervo', async () => {
    const foto = async (p, nome) => { if (process.env.CAPTURAS) await p.screenshot({ path: path.join(process.env.CAPTURAS, `${nome}.png`), fullPage: true }); };
    const abrir = async (width, caminho, tema = 'escuro', cenario) => {
      const ctx = await navegador.newContext({ viewport: { width, height: 900 }, locale: 'pt-BR', reducedMotion: 'reduce', extraHTTPHeaders: { 'x-interface-papel': 'usuario', ...(cenario && { 'x-interface-pastas': cenario }) } });
      const p = await ctx.newPage(); p.on('pageerror', (e) => erros.push(e.message));
      await p.addInitScript((t) => localStorage.setItem('tema', t), tema);
      await p.goto(`${url}/painel/monitor/${caminho}`);
      return p;
    };
    const oferta = (p) => p.locator('form.busca-oferta'), quadro = (p) => p.locator('details.busca-painel');
    const dv = (c) => { let soma = 0, peso = 2; for (let i = 42; i >= 0; i--) { soma += c[i] * peso; peso = peso === 9 ? 2 : peso + 1; } return soma % 11 < 2 ? '0' : String(11 - soma % 11); };
    const base = '2412269876543200019855001000001234100000012'.slice(0, 43), chave = base + dv(base);
    for (const width of [1440, 390]) for (const tema of ['claro', 'escuro']) for (const [caminho, nome] of [[`empresa-3?chave=${chave}`, 'recebidas'], ['emitidas/emit-1?q=5', 'emitidas'], ['nfce/nfce-1?q=5', 'nfce']]) {
      const p = await abrir(width, caminho, tema);
      await oferta(p).getByText(nome === 'recebidas' ? 'Procurar esta nota, que não consta neste acervo?' : 'Procurar a nota 5, que não consta neste acervo?').waitFor();
      assert.equal(await oferta(p).getByText('também entram na pasta da Domínio', { exact: false }).count(), 0, 'sem a entrega ligada, não se fala da pasta');
      assert.ok(await p.evaluate(() => document.documentElement.scrollWidth <= innerWidth), `${nome} ${width}`);
      assert.deepEqual(await p.locator('.busca-nota :is(button, summary, input):visible').evaluateAll((l) => l.map((b) => Math.round(b.getBoundingClientRect().height)).filter((h) => h < 44)), [], `${nome} ${width}`);
      await acessivel(p); await foto(p, `busca-${nome}-${width}-${tema}`);
      await p.context().close();
    }
    let p = await abrir(390, 'nfce/nfce-1');
    assert.equal(await quadro(p).locator('li:visible').count(), 5, 'as mais recentes à vista, para não empurrar as notas');
    await quadro(p).getByText('Ver as outras 3').click();
    await acessivel(p); await foto(p, 'busca-lista-390');
    for (const texto of ['A SEFAZ ainda não respondeu sobre esta nota. O robô tenta de novo. Próxima consulta do robô:', 'O robô não respondeu a esta busca em mais de um dia.', 'Ela está fora da numeração que o robô acompanha', 'A SEFAZ respondeu que esta nota não existe (',
      'A nota existe, mas a SEFAZ não informou a chave dela', 'A SEFAZ recusou a consulta desta nota', 'não respondeu sobre esta nota em três consultas', 'Interrompida, porque o escritório foi suspenso']) await quadro(p).getByText(texto, { exact: false }).waitFor();
    assert.equal(await oferta(p).count(), 0, 'sem número digitado, não há oferta');
    await quadro(p).getByRole('link', { name: 'Ver a nota' }).click();
    await p.waitForURL(/serie=1&q=\d+/);
    assert.equal(await p.locator('table tbody tr').count(), 1, 'o endereço leva à nota, no mês dela');
    assert.equal(await oferta(p).count(), 0, 'a nota à vista não é oferecida');
    const numero = new URL(p.url()).searchParams.get('q');
    await p.goto(`${url}/painel/monitor/nfce/nfce-1?de=2020-01-01&ate=2020-01-31&q=${numero}`);
    await p.getByText(`A nota ${numero}, série 1, já consta em `, { exact: false }).waitFor();
    assert.equal(await oferta(p).count(), 0);
    await p.goto(`${url}/painel/monitor/nfce/nfce-1?q=padaria`);
    assert.equal(await oferta(p).count(), 0, 'texto não é número de nota');
    await p.goto(`${url}/painel/monitor/nfce/nfce-1?q=11122233`); // o trecho de um protocolo que está na lista
    assert.ok(await p.locator('table tbody tr').count() > 0);
    assert.equal(await p.getByText('já consta', { exact: false }).count(), 0, 'a nota já está na lista: não repete');
    assert.equal(await oferta(p).count(), 0, 'pedaço de CPF ou CNPJ com notas à vista não é número de nota');
    await p.context().close();
    p = await abrir(390, 'emitidas/emit-1?q=77');
    assert.equal(await oferta(p).getByLabel('Série').inputValue(), '1', 'a empresa só tem uma série');
    await oferta(p).getByRole('button', { name: 'Procurar na SEFAZ' }).click();
    await p.locator('.busca-nota').getByRole('alert').getByText('Não foi possível pedir a busca. Atualize a página e tente de novo.').waitFor();
    assert.ok(!/falha técnica/.test(await p.locator('main').innerText()));
    await p.goto(`${url}/painel/monitor/emitidas/emit-1?q=78`);
    await oferta(p).getByRole('button', { name: 'Procurar na SEFAZ' }).click();
    await p.getByRole('alert').getByText('Esta empresa já teve 20 notas procuradas', { exact: false }).waitFor();
    await p.goto(`${url}/painel/monitor/emitidas/emit-1?q=5`);
    await oferta(p).getByLabel('Série').focus(); await p.keyboard.press('Enter');
    await p.getByRole('status').getByText('Busca da nota 5, série 1 pedida.', { exact: false }).waitFor();
    await quadro(p).getByText('Nº 5, série 1').waitFor();
    await quadro(p).getByText('Na fila. Próxima consulta do robô:', { exact: false }).waitFor();
    assert.equal(await oferta(p).count(), 0, 'a nota pedida não é oferecida de novo');
    await acessivel(p); await foto(p, 'busca-pedida-390');
    await p.context().close();
    p = await abrir(390, 'empresa-3');
    await p.getByLabel('Procurar nota pela chave de acesso').fill('123');
    await p.getByRole('button', { name: 'Procurar', exact: true }).click();
    await p.getByRole('alert').getByText('A chave tem 3 dígitos. São 44.').waitFor();
    assert.equal(await p.getByLabel('Procurar nota pela chave de acesso').getAttribute('aria-invalid'), 'true');
    assert.equal(await oferta(p).count(), 0); await acessivel(p);
    await p.getByLabel('Procurar nota pela chave de acesso').fill(chave.replace(/(.{4})/g, '$1 '));
    await p.getByRole('button', { name: 'Procurar', exact: true }).click();
    await oferta(p).getByText('Mercado Sol Filial já tem esta nota', { exact: false }).waitFor();
    await oferta(p).getByText('Se achar, a empresa registra ciência desta nota.', { exact: false }).waitFor();
    await oferta(p).getByRole('button', { name: 'Procurar na SEFAZ' }).click();
    await p.getByRole('status').getByText('Busca da nota pedida.', { exact: false }).waitFor();
    await quadro(p).getByText(`Chave ${chave}`).waitFor();
    await p.context().close();
    const soCancelamento = Array.from({ length: 99 }, (_, i) => base.slice(0, 41) + String(i).padStart(2, '0')).map((c) => c + dv(c)).find((c) => c.endsWith('9'));
    p = await abrir(390, `empresa-3?chave=${soCancelamento}`);
    await p.getByText('Esta nota foi cancelada. Só o cancelamento dela chegou, sem o XML.').waitFor();
    assert.equal(await oferta(p).count(), 0); assert.equal(await p.getByText('lista de outra empresa', { exact: false }).count(), 0);
    await p.context().close();
    p = await abrir(390, 'nfce/nfce-1?q=6', 'claro', 'monitor');
    await oferta(p).getByText('também entram na pasta da Domínio', { exact: false }).waitFor();
    await p.context().close();
  });
  assert.deepEqual(erros, [], 'Erros de execução no navegador');
  console.log(`${resultados.length} verificações de interface aprovadas.`);
})().catch((e) => { console.error(e); console.error(`Diagnóstico local: ${pasta}/servidor.log`); process.exitCode = 1; }).finally(async () => {
  if (navegador) await navegador.close();
  if (servidor) { servidor.kill('SIGTERM'); await new Promise((r) => servidor.once('exit', r)); }
  if (!process.exitCode) fs.rmSync(pasta, { recursive: true, force: true });
});
