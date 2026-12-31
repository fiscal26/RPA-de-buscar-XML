#!/usr/bin/env bash
# Envia os arquivos do robô de XML para o Google Drive (rode como root, depois do instalar.sh).
# A cada 10 minutos, o que é novo em /home/lotivisse/xml/arquivos é copiado para uma pasta do Drive, com uma
# subpasta por escritório (cada escritório recebe acesso só à dele, compartilhando no Drive).
# Só copia os arquivos dos últimos 35 dias: o que o escritório apagar ou arquivar no Drive depois disso não volta.
# Após a cópia, retira somente DANFEs superados identificados pelo robô, quando o conjunto novo foi conferido no destino.
# Apagar no Drive não apaga na VPS, e vice-versa. O acesso ao Drive é o mais restrito possível
# (o robô só enxerga a pasta que ele mesmo criou, nada mais da conta).
# Rodar de novo troca a pasta de destino ou a conta.
set -euo pipefail

USUARIO=lotivisse
DIR=/home/$USUARIO/xml
ARQUIVOS=$DIR/arquivos
REMOTO=gdrive
CONF=/home/$USUARIO/.config/rclone/rclone.conf

passo() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
ok() { printf '\033[1;32m%s\033[0m\n' "$*"; }
falha() { printf '\033[1;31mERRO: %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || falha "rode como root: sudo bash $0"
[ -d "$ARQUIVOS" ] || falha "não achei $ARQUIVOS. Instale antes o robô de XML (servidor/instalar.sh)."
[ -f "$DIR/app/robo/drive_pdfs.py" ] || falha "Atualize o código do robô antes de instalar a unidade do Drive."

passo "Programa de envio (rclone)"
command -v rclone >/dev/null || { apt-get update -y >/dev/null; DEBIAN_FRONTEND=noninteractive apt-get install -y rclone >/dev/null; }
rclone version 2>/dev/null | sed -n 1p || true  # (head fecharia o cano e o set -e pararia o script)

TROCAR=n
ligado() { sudo -u "$USUARIO" rclone listremotes 2>/dev/null | grep -x "$REMOTO:" >/dev/null; }
if ligado; then
  printf 'O Google Drive já está ligado. Entrar com outra conta? [s/N]: '; read -r TROCAR </dev/tty
fi
if ! ligado || [ "${TROCAR,,}" = s ]; then
  IP=$(curl -4 -s --max-time 5 https://ifconfig.me || hostname -I | awk '{print $1}')
  passo "Entrar na conta Google (uma vez só)"
  cat <<EOF
1. No SEU COMPUTADOR, abra o PowerShell e deixe aberto:
       ssh -L 53682:localhost:53682 root@$IP
2. Volte aqui e tecle Enter. Vai aparecer um link que começa com http://127.0.0.1:53682/auth
3. Abra esse link no navegador do SEU COMPUTADOR, entre na conta Google do escritório e autorize.
4. Quando o navegador mostrar "Success", volte aqui. Depois pode fechar o PowerShell.
EOF
  read -r _ </dev/tty
  if ss -ltn 2>/dev/null | grep -q '127.0.0.1:53682 '; then
    ss -ltnp 2>/dev/null | grep ':53682 ' || true
    falha "a porta 53682 da VPS já está ocupada (um túnel aberto DENTRO da VPS ou uma tentativa anterior presa).
O túnel do passo 1 é no PowerShell do SEU COMPUTADOR (o prompt começa com PS C:\...), não na VPS.
Libere a porta com:  fuser -k 53682/tcp   e rode de novo."
  fi
  sudo -u "$USUARIO" rclone config delete "$REMOTO" >/dev/null 2>&1 || true
  sudo -u "$USUARIO" rclone config create "$REMOTO" drive scope=drive.file </dev/tty \
    || falha "não consegui entrar no Google Drive. Confira o túnel do passo 1 e rode de novo."
  chmod 600 "$CONF"
  rm -f /home/lotivisse/xml/arquivos/_diagnostico/regravados-no-drive.json  # conferência feita na conta anterior
  ok "Google Drive ligado."
fi

passo "Pasta do Drive"
ATUAL=$(grep -m1 '^PASTA_DRIVE=' /etc/lotivisse/xml-drive.env 2>/dev/null | cut -d= -f2- || true)
printf 'Nome da pasta no Google Drive [%s]: ' "${ATUAL:-RPA XML LotiVisse}"; read -r PASTA </dev/tty
PASTA=${PASTA:-${ATUAL:-RPA XML LotiVisse}}
printf 'A raiz do Drive é administrada pelo robô e a pasta técnica _diagnostico fica sem acesso de escrita dos escritórios? [s/N]: '
read -r RESERVA_PRIVADA </dev/tty
[ "${RESERVA_PRIVADA,,}" = s ] && RESERVA_PRIVADA=s || RESERVA_PRIVADA=n
printf 'PASTA_DRIVE=%s\nDRIVE_RESERVA_PRIVADA=%s\n' "$PASTA" "$RESERVA_PRIVADA" > /etc/lotivisse/xml-drive.env

passo "Envio automático a cada 10 minutos"
cat > /etc/systemd/system/lotivisse-xml-drive.service <<'EOF'
[Unit]
Description=LotiVisse xml - envia os arquivos novos para o Google Drive
After=network-online.target
Wants=network-online.target
[Service]
Type=oneshot
User=lotivisse
# o banco confirmado na instalação do robô (LOTIVISSE_XML_BANCO_CONFIRMADO)
EnvironmentFile=-/etc/lotivisse/xml.env
EnvironmentFile=/etc/lotivisse/xml-drive.env
# escritório suspenso (PO-78-27): drive-exclusoes.txt traz a pasta v2 dele; os arquivos ficam na VPS até a reativação
# --min-age: arquivo ainda sendo gravado pelo robô fica para a próxima rodada; --max-age: só os últimos 35 dias
# (o que o escritório apagar ou arquivar no Drive depois disso não volta); o diagnóstico (inclusive os registros e
# rascunhos do robô em <tipo>/_diagnostico) e os temporários ".v2-*" de gravação não vão para o Drive
# --filter: só os documentos dos escritórios (portal/) vão ao Drive. O rclone aplica as exclusões antes destes filtros.
# Cache, conferência, reservas e travas são internos do robô: ignoravam a suspensão e, regravados, faziam a cópia
# terminar com código 6 em todo ciclo
# --no-traverse: consulta cada caminho no destino para que a janela de idade não esconda arquivos do escritório
ExecStartPre=/usr/bin/mkdir -p /home/lotivisse/xml/arquivos/_diagnostico
# Spec 04 (E8): marca onde o registro do rclone começa neste ciclo; o resultado é lido no ExecStopPost, que roda também quando a
# preparação falha. Com "-": não saber o resultado nunca impede o envio.
ExecStartPre=-/usr/bin/python3 /home/lotivisse/xml/app/robo/copia_drive.py inicio /home/lotivisse/xml/arquivos /home/lotivisse/xml/drive.log
# PO-78-30: a rotina pergunta ao banco quem está suspenso antes de cada lista de exclusões, para o envio dos outros
# escritórios continuar com o robô desligado. Consulta obrigatória antes de cada fase, inclusive na primeira instalação.
ExecStartPre=/usr/bin/python3 /home/lotivisse/xml/app/robo/suspensos_banco.py /home/lotivisse/xml/arquivos /home/lotivisse/xml/app/robo/config.json
ExecStartPre=/usr/bin/flock -w 60 /home/lotivisse/xml/arquivos/_diagnostico/publicacao-drive.lock /usr/bin/python3 /home/lotivisse/xml/app/robo/drive_pdfs.py --exclusoes-copia /home/lotivisse/xml/arquivos /home/lotivisse/xml/arquivos/_diagnostico/drive-exclusoes.txt
# Spec 03 (B3-01): atualiza no Drive o que o robô regravou no mesmo nome (lote da NFS-e, planilhas, nota que ganhou
# protocolo), só quando o Drive ainda tem uma versão gravada pelo robô. Antes das cópias, que recusam arquivo diferente
# (--immutable), e com "-": uma falha aqui não impede o envio dos arquivos novos.
ExecStartPre=-/usr/bin/flock -w 60 /home/lotivisse/xml/arquivos/_diagnostico/publicacao-drive.lock /usr/bin/python3 /home/lotivisse/xml/app/robo/drive_regravados.py /home/lotivisse/xml/arquivos "gdrive:${PASTA_DRIVE}" /home/lotivisse/xml/arquivos/_diagnostico/drive-exclusoes.txt /home/lotivisse/xml/app/robo/config.json
# PO-78-27: escritório reativado recebe uma cópia única da pasta v2 sem a janela de 35 dias (o que ficou na VPS).
# Roda antes da cópia periódica e com "-": uma falha da cópia periódica (ex.: conflito --immutable em qualquer
# escritório, código 6) não o impede, e uma falha dele não impede a cópia; o escritório fica pendente e volta no
# próximo ciclo (B9-02). Depois das exclusões, que ele lê.
ExecStartPre=-/usr/bin/flock -w 60 /home/lotivisse/xml/arquivos/_diagnostico/publicacao-drive.lock /usr/bin/python3 /home/lotivisse/xml/app/robo/drive_pdfs.py --reativados /home/lotivisse/xml/arquivos "gdrive:${PASTA_DRIVE}" /home/lotivisse/xml/arquivos/_diagnostico/drive-exclusoes.txt /home/lotivisse/xml/app/robo/config.json
# K-03 (revisor C, 21/12/2026): a cópia do reativado não tem limite de tempo e a lista pode mudar enquanto ela roda;
# as exclusões são refeitas logo antes da cópia periódica (sem "-": se falhar, a cópia não roda com exclusões velhas).
ExecStartPre=/usr/bin/python3 /home/lotivisse/xml/app/robo/suspensos_banco.py /home/lotivisse/xml/arquivos /home/lotivisse/xml/app/robo/config.json
ExecStartPre=/usr/bin/flock -w 60 /home/lotivisse/xml/arquivos/_diagnostico/publicacao-drive.lock /usr/bin/python3 /home/lotivisse/xml/app/robo/drive_pdfs.py --exclusoes-copia /home/lotivisse/xml/arquivos /home/lotivisse/xml/arquivos/_diagnostico/drive-exclusoes.txt
ExecStart=/usr/bin/flock -w 60 /home/lotivisse/xml/arquivos/_diagnostico/publicacao-drive.lock /usr/bin/rclone copy /home/lotivisse/xml/arquivos "gdrive:${PASTA_DRIVE}" --immutable --checksum --no-traverse --min-age 2m --max-age 35d --exclude "_diagnostico/**" --exclude ".v2-*" \
  --exclude "/Arquivos por empresa v2/portal/*/*/*/empresa.json" --exclude "/Arquivos por empresa v2/portal/*/*/*/Dossiê MEI/Faturamento MEI *.json" \
  --exclude-from /home/lotivisse/xml/arquivos/_diagnostico/drive-exclusoes.txt \
  --filter "+ /Arquivos por empresa v2/portal/**" --filter "- **" \
  --log-file /home/lotivisse/xml/drive.log --log-level NOTICE
ExecStopPost=-/usr/bin/python3 /home/lotivisse/xml/app/robo/copia_drive.py fim /home/lotivisse/xml/arquivos /home/lotivisse/xml/drive.log
ExecStopPost=/usr/bin/flock -w 60 /home/lotivisse/xml/arquivos/_diagnostico/publicacao-drive.lock /usr/bin/python3 /home/lotivisse/xml/app/robo/drive_pdfs.py /home/lotivisse/xml/arquivos "gdrive:${PASTA_DRIVE}"
EOF
cat > /etc/systemd/system/lotivisse-xml-drive.timer <<'EOF'
[Unit]
Description=LotiVisse xml - envio ao Google Drive a cada 10 minutos
[Timer]
OnBootSec=3min
OnUnitActiveSec=10min
[Install]
WantedBy=timers.target
EOF
cat > /etc/logrotate.d/lotivisse-xml-drive <<'EOF'
/home/lotivisse/xml/drive.log {
  weekly
  rotate 8
  compress
  missingok
  notifempty
  copytruncate
}
EOF
systemctl daemon-reload
systemctl enable --now lotivisse-xml-drive.timer

passo "Primeiro envio"
if systemctl start lotivisse-xml-drive.service; then
  ok "Arquivos enviados para a pasta \"$PASTA\" do Google Drive. Daqui em diante, o envio é automático a cada 10 minutos."
  echo "Dentro dela há uma pasta por escritório: compartilhe cada uma com o e-mail Google do escritório (servidor/LEIAME.md)."
else
  echo "O primeiro envio falhou. Veja: tail -n 30 $DIR/drive.log"
fi
echo "Conferir o último envio: systemctl status lotivisse-xml-drive.service --no-pager | tail -n 5"
