# Robô de XML na VPS (Hostinger, Ubuntu 24.04), ao lado do robô de certidões

Este guia leva o robô de XML (o que hoje roda no computador do escritório com o `iniciar_robo.bat` e o Chrome)
para a mesma VPS onde já roda o robô de certidões. O portal continua na Vercel e o banco no Supabase do portal de XML.

## Como a VPS fica
```
/home/lotivisse/
├── certidoes/        robô de certidões (já instalado)
├── xml/              robô de XML (este guia)
│   ├── app/          código (GitHub: RPA-de-buscar-XML)
│   ├── venv/         Python do robô
│   ├── chrome-perfil/  chaves/  Downloads/
│   └── arquivos/     XML, PDF e relatórios, uma pasta por escritório:
│       └── <Escritório>/Arquivos baixados/<ID>-<Nome>/<MMAAAA>/...
└── Google Chrome oficial (compartilhado pelos robôs)
```

| Robô | Tela virtual | Porta do Chrome | Visualização (VNC) |
|---|---|---|---|
| certidoes | :10 | 9222 | 5900 |
| **xml** | **:11** | **9223** | **5901** |

Cada robô tem o próprio Chrome, perfil e porta: um não atrapalha o outro. Os serviços são os mesmos modelos do
robô de certidões (`lotivisse-tela@xml`, `lotivisse-chrome@xml`, `lotivisse-robo@xml`), religam sozinhos se
caírem ou se a VPS reiniciar, e são renovados às 4h junto com os de certidões. Tarefas em andamento voltam para a
fila, nada se perde.

## O que você precisa ter à mão
- O terminal da VPS (o mesmo do robô de certidões: *Terminal do navegador* no hPanel ou `ssh root@IP-DA-VPS`).
- Do `robo\config.json` do **computador do escritório**: o endereço do Supabase e a chave service_role **do
  portal de XML**. É um Supabase diferente do portal de certidões.
- O arquivo `robo\chaves\robo_privada.pem` do computador do escritório. Ele abre as senhas do ATF e os
  certificados A1 que o portal guardou. **Sem ele, a VPS não abre nada.** Não mande esse arquivo por e-mail nem
  pelo GitHub: você vai colar o conteúdo dele direto no terminal da VPS no passo 4.
- Acesso ao GitHub (repositório `RPA-de-buscar-XML`), para cadastrar a chave de leitura da VPS.

## Passo 1: colar o bloco de preparação no terminal da VPS
Copie o bloco inteiro, do `bash` até o `FIM`, cole no terminal e tecle **Enter**:

```bash
bash <<'FIM'
set -euo pipefail
REPO=git@github.com:fiscal26/RPA-de-buscar-XML.git
id lotivisse >/dev/null 2>&1 || { echo "Instale primeiro o robô de certidões."; exit 1; }
CHAVE=/home/lotivisse/.ssh/github-xml   # cada repositório tem a sua chave de leitura
if [ ! -f "$CHAVE" ]; then
  sudo -u lotivisse mkdir -p -m 700 /home/lotivisse/.ssh
  sudo -u lotivisse ssh-keygen -q -t ed25519 -N "" -C "vps-lotivisse-xml" -f "$CHAVE"
fi
SSHCMD="ssh -i $CHAVE -o StrictHostKeyChecking=accept-new -o BatchMode=yes"
echo
echo "=== Copie a linha abaixo e cadastre no GitHub (repositório RPA-de-buscar-XML > Settings > Deploy keys > Add deploy key)"
echo "=== Título: VPS LotiVisse XML. NÃO marque 'Allow write access'."
echo
cat "$CHAVE.pub"
echo
echo "Aguardando o cadastro da chave no GitHub (confiro a cada 10 segundos)..."
until sudo -u lotivisse env GIT_SSH_COMMAND="$SSHCMD" git ls-remote "$REPO" >/dev/null 2>&1; do sleep 10; done
echo "Chave aceita pelo GitHub."
sudo -u lotivisse mkdir -p /home/lotivisse/xml
if [ ! -d /home/lotivisse/xml/app/.git ]; then
  sudo -u lotivisse env GIT_SSH_COMMAND="$SSHCMD" git clone -q "$REPO" /home/lotivisse/xml/app
fi
sudo -u lotivisse git -C /home/lotivisse/xml/app config core.sshCommand "$SSHCMD"
FIM
cd /home/lotivisse/xml/app && bash servidor/instalar.sh
```

O mesmo bloco está em `servidor/preparar.sh`, só para consulta.

## Passo 2: cadastrar a chave de leitura no GitHub
O terminal mostra uma linha `ssh-ed25519 ...` e fica aguardando.
1. No GitHub, abra o repositório **RPA-de-buscar-XML** → **Settings** → **Deploy keys** → **Add deploy key**.
2. **Title:** `VPS LotiVisse XML`. **Key:** cole a linha `ssh-ed25519 ...` inteira.
3. **Não** marque *Allow write access*.
4. Clique em **Add key**. Em até 10 segundos o terminal diz "Chave aceita pelo GitHub" e a instalação começa.

## Passo 3: responder às perguntas
1. Endereço do Supabase do **portal de XML** (`https://....supabase.co`).
2. Chave service_role do Supabase do **portal de XML**. Ela não aparece enquanto você cola, e isso é normal.
3. Nome deste robô (Enter aceita `vps-hostinger`).
4. Filas deste robô (Enter aceita `sefaz,nfse`, as duas). Veja o último item de *Se algo não funcionar*.

O instalador recusa o endereço do Supabase das certidões, para os dois portais não se misturarem.
Ele grava a URL confirmada em `LOTIVISSE_XML_BANCO_CONFIRMADO` no arquivo
`/etc/lotivisse/xml.env`. O serviço usa essa URL para confirmar o destino antes de iniciar.

## Passo 4: colar a chave privada
O terminal pede a chave privada.
1. No computador do escritório, abra `robo\chaves\robo_privada.pem` no **Bloco de Notas**.
2. Copie **tudo**, de `-----BEGIN PRIVATE KEY-----` até `-----END PRIVATE KEY-----`.
3. Cole no terminal da VPS e tecle **Enter**. Ela não aparece enquanto você cola.

Logo depois, o instalador confere a chave com o portal e mostra:
- `senha do ATF: abre com esta chave` e `certificado A1: abre com esta chave`: tudo certo;
- `NÃO abre`: a chave colada não é a do computador do escritório. Rode `sudo rm /home/lotivisse/xml/chaves/robo_privada.pem`
  e depois `sudo lotivisse configurar xml` para colar de novo.

No fim aparece a situação do robô (`lotivisse status xml`).

## Passo 5: conferir no portal
1. No portal de XML, em **Agendamentos** (entrando como administrador), deve aparecer **"Robô ligado (vps-hostinger)"**.
2. Agende uma competência de teste com 1 ou 2 empresas, da SEFAZ e da NFS-e.
3. Acompanhe com `lotivisse log xml`.

**Computador do escritório:** quando a VPS estiver funcionando, **feche o robô de XML do computador**. Os dois
até rodam juntos sem pegar a mesma tarefa, mas os arquivos ficariam divididos entre o computador e a VPS.

## Passo 6: mandar os arquivos para o Google Drive
Na VPS os arquivos ficam em `/home/lotivisse/xml/arquivos`, com **uma pasta por escritório** (o nome do escritório
cadastrado no portal). Para eles chegarem aos escritórios pelo Google Drive:
```
sudo bash /home/lotivisse/xml/app/servidor/drive.sh
```
O comando explica cada passo:
1. **No seu computador**, abra o PowerShell e deixe aberto: `ssh -L 53682:localhost:53682 root@IP-DA-VPS`.
2. Abra no navegador do seu computador o link que a VPS mostrar, entre na conta Google do escritório e autorize.
3. Escolha o nome da pasta no Drive (Enter aceita `RPA XML LotiVisse`).

Depois disso, a cada 10 minutos o que é novo vai para essa pasta do Drive:
```
RPA XML LotiVisse/
├── Contábil Sousa/Arquivos baixados/15-Padaria Central/2026-09/...
└── Outro Escritório/Arquivos baixados/...
```
- O envio copia os arquivos novos. Para NF-e do ATF, depois de confirmar todas as partes do DANFE novo no Drive,
  a unidade envia à lixeira só as partes antigas do próprio robô que tenham identidade comprovada.
  A retirada usa uma reserva técnica na raiz do destino, fora das pastas compartilhadas com os escritórios.
  Habilite a retirada ao instalar `drive.sh` quando a reserva estiver sob escrita exclusiva da conta do robô.
  Em instalações que usam a própria conta editável do escritório, o envio continua e a retirada automática fica em espera.
  Apagar no Drive não apaga na VPS.
- A cópia periódica só envia arquivos **dos últimos 35 dias**. O que o escritório apagar, mover ou arquivar no Drive
  depois disso fica guardado na VPS. A retomada de uma entrega ativa usa os arquivos daquela tentativa, mesmo
  que a cópia periódica já não os selecione.
- **Escritório suspenso no portal:** nada novo da pasta dele vai ao Drive; os arquivos ficam na VPS e seguem quando ele for
  liberado. Antes de cada envio, a rotina consulta o banco com o `config.json` do robô. Por isso os outros escritórios
  continuam recebendo com o robô desligado. Sem consulta ao banco, a cópia periódica espera o próximo ciclo.
  Reaplique drive.sh junto de suspensos_banco.py. O comando manual --mover --drive exige contexto v2 do portal
  e escritório ativo. Caminhos antigos sem identificação não são movidos pelo comando remoto.
- **Só os documentos dos escritórios vão ao Drive** (`Arquivos por empresa v2/portal/`). Cache, notas para conferência, reservas
  e travas do robô ficam na VPS. O que versões anteriores já tinham enviado dessas pastas continua no Drive: a rotina não apaga.
- O acesso dado ao robô é o mais restrito do Drive: ele só enxerga a pasta que ele mesmo criou, nada mais da conta.

Com a configuração do Drive instalada, as tarefas fiscais do ATF ficam em **Aguardando o Drive** até o robô conferir os
arquivos no destino. Em caso de falha, o robô reaproveita a coleta e tenta novamente. Um caminho ocupado por outro
conteúdo fica pendente para conferência. A cópia periódica também preserva arquivos preexistentes com conteúdo diferente.
Arquivos que o robô refaz com o mesmo nome (lote e planilhas da NFS-e, nota que ganhou protocolo, PDFs dos monitores) são
atualizados no Drive só quando o que está lá é uma versão gravada pelo próprio robô. O que o escritório alterou fica como
está e aparece no log da unidade.

Ao atualizar a VPS, siga esta ordem, sem pular a espera: (1) atualize o código; (2) reinicie o serviço do robô de XML; (3) espere
terminar um ciclo do envio antigo que tenha começado pelo menos 3 minutos depois desse reinício, para o Drive ficar igual ao servidor; (4) rode `drive.sh`, que instala o envio novo
com a mesma trava da entrega do ATF. Trocar a ordem deixa preso no Drive o que o robô antigo regravou depois do último envio.
A tentativa da tarefa precisa continuar válida para que o robô retome a entrega. A importação na Domínio é validada separadamente em homologação.

### Dar a cada escritório só a pasta dele
A pasta de um escritório aparece no Drive depois do primeiro agendamento dele.
1. No Google Drive (drive.google.com), entre na conta usada no `drive.sh` e abra **RPA XML LotiVisse**.
2. Clique com o botão direito na pasta do escritório → **Compartilhar**.
3. Digite o e-mail Google do escritório, escolha **Leitor** e clique em **Enviar**.

O escritório vê só a pasta dele, em **Compartilhados comigo**. Para ela aparecer no computador do escritório:
1. No Drive do escritório, em **Compartilhados comigo**, clique com o botão direito na pasta → **Organizar** →
   **Adicionar atalho** → **Meu Drive**.
2. No computador do escritório, instale o **Google Drive para computador** com a conta do escritório. A pasta aparece
   em `G:\Meu Drive\<Escritório>`.
3. Se o sistema contábil importa os XML direto da pasta, nas preferências do Google Drive para computador escolha
   **Espelhar arquivos**, ou clique com o botão direito na pasta → **Disponível off-line**.

Se o escritório for o próprio dono da conta usada no `drive.sh`, não precisa compartilhar: a pasta já está no
**Meu Drive** dele.

## Comandos do dia a dia (no terminal da VPS)
Com os dois robôs instalados, informe qual: `certidoes` ou `xml`.

| Comando | Para quê |
|---|---|
| `lotivisse status` | os dois robôs: serviços, Chrome, memória, disco e últimas linhas do log |
| `lotivisse log xml` | acompanhar o robô de XML ao vivo (Ctrl+C sai) |
| `sudo lotivisse reiniciar xml` | reiniciar o Chrome e o robô de XML |
| `sudo lotivisse atualizar xml` | baixa a versão nova e reinicia o robô de XML após a liberação operacional |
| `sudo lotivisse configurar xml` | trocar a chave do Supabase, o nome do robô ou a chave privada |
| `sudo lotivisse ver-tela xml` | ver o Chrome do robô de XML pelo seu computador (porta **5901**) |
| `systemctl status lotivisse-xml-drive.service` | último envio ao Google Drive |

Para atualizar uma instalação para o armazenamento por escritório, siga primeiro o
[procedimento de transição da NFS-e](../robo/NFSE.md). Com a fila pausada e as migrações
homologadas, prepare o checkout da versão nova e execute
`sudo bash /home/lotivisse/xml/app/servidor/instalar.sh` para registrar a URL confirmada
no serviço antes do reinício. A partir dessa configuração, use o comando de atualização
normal nas versões compatíveis.

Para ver a tela do Chrome do robô de XML, siga a seção *Ver a tela do Chrome de um robô* do guia das certidões,
trocando a porta 5900 por **5901**: `ssh -L 5901:localhost:5901 root@IP-DA-VPS` e o VNC em `localhost:5901`.

## Levar os ZIPs antigos para a pasta da competência
Desde esta versão, o ZIP baixado do ATF fica solto na pasta da competência
(`015-Padaria Central/112026/NF-e Saida 2026-11.zip`), e a pasta do tipo (`NF-e Saida - R$ ...`) guarda
só os PDFs. Para levar de uma vez os ZIPs que já estavam dentro da pasta do tipo (o nome do arquivo não muda):

1. Primeiro só veja o que seria feito (nada é mexido):
   `sudo -u lotivisse /home/lotivisse/xml/venv/bin/python /home/lotivisse/xml/app/robo/mover_zips_antigos.py /home/lotivisse/xml/arquivos --drive`
2. Se a lista estiver certa, repita com `--mover` no fim. Com `--drive`, a mesma mudança é feita dentro do
   Google Drive (o arquivo é movido lá, sem ficar a cópia antiga no lugar errado).

Para ZIPs, o envio automático ao Drive só copia. Por isso, sem `--drive`, a cópia antiga
continuaria no Drive no lugar errado. Se o robô rodar de novo a mesma competência antes disso, ele mesmo
move os ZIPs daquela empresa na VPS.

Com `--mover --drive`, cada mudança do Drive é anotada em `/home/lotivisse/xml/.mover_zips_pendentes_drive.json` (fora da pasta que vai para o Drive)
antes de o arquivo da VPS ser mexido, e só sai dessa lista quando o Drive confirma o destino com o mesmo
conteúdo (MD5). A cópia antiga do Drive só é apagada depois dessa conferência. Se o Drive falhar, o script
termina com **código 1** e a linha `ATENÇÃO: ... pendente(s)`: rode o mesmo comando de novo (quantas vezes
precisar; o que já foi feito não se repete). Se o Drive não tiver o arquivo em lugar nenhum (competência
fora da janela de 35 dias do envio automático), o script envia o arquivo da VPS para o lugar novo.

## Memória
A VPS tem 4 GB e 4 GB de reserva (swap), e cada robô usa um Chrome. Confira de vez em quando com
`lotivisse status` (linha "Memória"). Se ficar acima de 3,5 GB com frequência, vale aumentar o plano da VPS.

## Se algo não funcionar
- Rode `lotivisse status xml` e `lotivisse log xml` e mande o print.
- **"Chrome responde na porta 9223: NÃO":** `sudo lotivisse reiniciar xml` e, um minuto depois, `lotivisse status xml`.
- **O robô não aparece no portal:** `sudo lotivisse configurar xml` e confira o endereço e a chave do Supabase do portal de XML.
- **"Senha não pôde ser lida" ou "certificado não pôde ser aberto" nas tarefas:** a chave privada não é a do
  computador do escritório (passo 4).
- **O extrato de pagamentos abre em pop-up no computador e expira no robô:** em uma instalação existente,
  abra `/etc/lotivisse/xml.env` com `sudoedit` e inclua `--disable-popup-blocking` em `CHROME_EXTRAS`.
  Se estiver vazio, deixe `CHROME_EXTRAS=--disable-popup-blocking`. Se já houver opções, mantenha-as e acrescente
  a nova opção à lista. Rode `sudo lotivisse reiniciar xml` quando a fila estiver ociosa e reprocese o extrato.
  O instalador já inclui essa opção em instalações novas. `sudo lotivisse atualizar xml` preserva o conteúdo
  de `/etc/lotivisse/xml.env`, por isso a mudança em uma instalação existente é feita uma vez nesse arquivo.
- **O ATF não abre ou recusa a conexão:** alguns portais de governo barram IPs de datacenter. Abra a tela do
  Chrome (`sudo lotivisse ver-tela xml`) e tente entrar no ATF à mão. Se o ATF não abrir pela VPS, divida as filas:
  - na VPS: `sudo lotivisse configurar xml` e responda `nfse` na pergunta das filas;
  - no computador do escritório: no `robo\config.json`, dentro de `"portal"`, acrescente `"filas": ["sefaz"]`
    (cuidado com a vírgula na linha de cima) e ligue o robô do computador de novo.

  Assim a SEFAZ fica com o computador e a NFS-e, que usa a API oficial, com a VPS. O início do log de cada robô
  mostra as filas dele ("Filas deste robô: ...").

## Gravar o passo a passo do ATF

O `robo_xml.log` já mostra cada passo (linhas com `·`), inclusive os alertas do ATF que o robô fecha sozinho.
Para ter também um print da tela a cada passo, ligue a gravação:

```
sudo -u lotivisse python3 -c "import json;p='/home/lotivisse/xml/app/robo/config.json';c=json.load(open(p,encoding='utf-8-sig'));c.setdefault('atf',{})['gravar_passos']=True;json.dump(c,open(p,'w',encoding='utf-8'),ensure_ascii=False,indent=2)"
sudo systemctl restart lotivisse-robo@xml
```

Os prints ficam em `/home/lotivisse/xml/arquivos/_diagnostico/passos/` (uma pasta por sessão, com o `passos.txt`),
só dos últimos 3 dias, e não vão para o Google Drive. Baixe pelo WinSCP. Para desligar, troque `True` por `False`
no comando acima e reinicie de novo.

## Monitor Fiscal (NF-e destinadas)
O robô de XML também atende o Monitor Fiscal do portal: todo dia, no horário escolhido pelo escritório, consulta o Ambiente Nacional da NF-e de cada
empresa monitorada (veja `robo/NFE.md`). Ele usa duas bibliotecas novas (assinatura do evento e PDF do DANFE). Depois
do `sudo lotivisse atualizar xml`, instale-as uma vez e reinicie:

```
sudo -u lotivisse /home/lotivisse/xml/venv/bin/pip install -q -r /home/lotivisse/xml/app/servidor/requirements.txt
sudo systemctl restart lotivisse-robo@xml
```

## Verificação automática de cadastro MEI

Após aplicar a migração MEI de 16/11/2026 no Supabase do portal XML, atualize o código e instale o serviço separado:

```bash
sudo lotivisse atualizar xml
sudo bash /home/lotivisse/xml/app/servidor/instalar_mei.sh
```

Detalhes de ativação, compatibilidade e diagnóstico: [Cadastro e acompanhamento MEI](../web/supabase/MEI-DESCOBERTA.md).
