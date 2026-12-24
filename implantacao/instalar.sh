#!/usr/bin/env bash
# Instala (ou atualiza) o agente do ATTO-Campina numa máquina Linux: sem root e sem GPU.
#
#   curl -fsSLO https://raw.githubusercontent.com/Nacpa17/geracao-netcdf-agentes/main/implantacao/instalar.sh
#   bash instalar.sh                          # tudo em ~/atto-campina, agendado pelo systemd
#   bash instalar.sh --pasta /dados/atto      # outra pasta
#   bash instalar.sh --cron                   # agenda pelo cron
#   bash instalar.sh --sem-painel             # só a rotina, sem o painel no navegador
#   bash instalar.sh --proposta               # NetCDF do RD-80 com o esquema que espera a aprovação do grupo
#   bash instalar.sh --remover                # tira o agendamento (não apaga dado nenhum)
#
# O que faz: cria um ambiente Python próprio, instala o pacote do GitHub, deixa um modelo da
# configuração do e-mail em ~/.config/atto-campina e agenda:
#   - todo dia às 11:00 UTC (08:00 em Brasília): a rotina diária. O FTP recebe o RD-80 por
#     volta das 09:30 UTC e a estação por volta das 10:20 UTC;
#   - todo dia às 11:15 UTC: a auditoria. O segundo agente, noutro processo, baixa o bruto por
#     conta própria e confere cada arquivo, sem usar o código nem as anotações do primeiro;
#   - segunda-feira às 11:30 UTC: o relatório da semana;
#   - dia 2 de cada mês às 12:30 UTC: a validação, que compara os instrumentos e recomenda;
#   - o painel em http://localhost:8501, só para esta máquina.
# Rodar de novo atualiza o pacote e o agendamento, sem mexer nos dados nem na configuração.
set -euo pipefail

PASTA="$HOME/atto-campina"
VERSAO="main"
ORIGEM=""
AGENDA="systemd"
PAINEL="sim"
PROPOSTA=""
CONFIG="$HOME/.config/atto-campina"
UNIDADES="$HOME/.config/systemd/user"

erro() { echo "ERRO: $*" >&2; exit 1; }
ajuda() { sed -n '2,/^set -euo/p' "$0" | sed '$d; s/^# \{0,1\}//'; }

while [ $# -gt 0 ]; do
  case "$1" in
    --pasta) PASTA="${2:?--pasta precisa de um caminho}"; shift ;;
    --versao) VERSAO="${2:?--versao precisa de um nome}"; shift ;;
    --origem) ORIGEM="${2:?--origem precisa de um pacote do pip}"; shift ;;   # para testes
    --cron) AGENDA="cron" ;;
    --sem-agendar) AGENDA="nenhuma" ;;
    --sem-painel) PAINEL="nao" ;;
    --proposta) PROPOSTA=" --proposta" ;;
    --remover) AGENDA="remover" ;;
    -h|--help) ajuda; exit 0 ;;
    *) erro "opção desconhecida: $1 (veja --help)" ;;
  esac
  shift
done

tirar_do_cron() {
  # só as linhas entre as nossas marcas; as outras tarefas da pessoa ficam como estão
  { crontab -l 2>/dev/null || true; } | sed '/^# >>> atto-campina/,/^# <<< atto-campina/d'
}

if [ "$AGENDA" = "remover" ]; then
  if command -v systemctl >/dev/null; then
    systemctl --user disable --now atto-campina.timer atto-campina-auditor.timer atto-campina-semana.timer atto-campina-validacao.timer \
      atto-campina-painel.service 2>/dev/null || true
  fi
  rm -f "$UNIDADES"/atto-campina{,-auditor,-semana,-validacao,-painel}.{service,timer}
  if command -v crontab >/dev/null; then tirar_do_cron | crontab -; fi
  echo "Agendamento removido. Os dados e a configuração continuam onde estavam."
  exit 0
fi

# ---------------------------------------------------------------- Python e pacote
PY="${PYTHON:-python3}"
command -v "$PY" >/dev/null || erro "não achei o python3"
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 10))' ||
  erro "é preciso o Python 3.10 ou mais novo (este é o $("$PY" -V 2>&1))"
"$PY" -c 'import venv, ensurepip' 2>/dev/null ||
  erro "falta o módulo venv do Python; no Debian e no Ubuntu: sudo apt install python3-venv"

mkdir -p "$PASTA"
PASTA="$(cd "$PASTA" && pwd)"
[ -x "$PASTA/.venv/bin/python" ] || "$PY" -m venv "$PASTA/.venv"
BIN="$PASTA/.venv/bin"
EXTRA=""
[ "$PAINEL" = "sim" ] && EXTRA="[painel]"
[ -n "$ORIGEM" ] || ORIGEM="geracao-netcdf$EXTRA @ git+https://github.com/Nacpa17/geracao-netcdf-agentes@$VERSAO"
echo "Instalando em $PASTA ..."
"$BIN/python" -m pip install --quiet --upgrade pip
"$BIN/python" -m pip install --quiet --upgrade "$ORIGEM"

# ---------------------------------------------------------------- configuração do e-mail
mkdir -p "$CONFIG"
chmod 700 "$CONFIG"
cat > "$CONFIG/email.json.exemplo" <<'JSON'
{
  "servidor": "smtp.gmail.com",
  "porta": 587,
  "seguranca": "starttls",
  "usuario": "conta.do.robo@gmail.com",
  "de": "ATTO-Campina <conta.do.robo@gmail.com>",
  "para": ["professor@exemplo.br"],
  "senha_env": "ATTO_SMTP_SENHA"
}
JSON
if [ ! -e "$CONFIG/senha.env" ]; then
  (umask 077; echo "ATTO_SMTP_SENHA=" > "$CONFIG/senha.env")
fi
chmod 600 "$CONFIG/senha.env"

# ---------------------------------------------------------------- agendamento
DADOS="$PASTA/dados_atto"
SAIDA="$PASTA/netcdf_atto"
OPCOES="--dados \"$DADOS\" --saida \"$SAIDA\""

agendar_systemd() {
  mkdir -p "$UNIDADES"
  # espera a rede (até 5 min): depois de religar a máquina, o timer pode disparar antes dela
  local espera="/bin/sh -c 'for i in \$(seq 30); do getent hosts ftp.lfa.if.usp.br >/dev/null && exit 0; sleep 10; done; exit 0'"
  servico() {   # nome, descrição, opções, comando (padrão: atto-campina), depois de qual serviço
    cat > "$UNIDADES/$1.service" <<UNIDADE
[Unit]
Description=$2
${5:+After=$5}

[Service]
Type=oneshot
EnvironmentFile=-$CONFIG/senha.env
ExecStartPre=${espera//\$/\$\$}
${5:+ExecStartPre=/bin/sleep 90}
ExecStart="$BIN/${4:-atto-campina}" $3 --avisar $OPCOES
# 1: rodou e há alertas, já avisados; não é falha do serviço
SuccessExitStatus=1
Nice=10
UNIDADE
  }
  relogio() {   # nome, descrição, quando
    cat > "$UNIDADES/$1.timer" <<UNIDADE
[Unit]
Description=$2

[Timer]
OnCalendar=$3
# se a máquina estava desligada na hora, roda quando ligar
Persistent=true

[Install]
WantedBy=timers.target
UNIDADE
  }
  servico atto-campina "ATTO-Campina: busca o dado, gera os NetCDFs, audita e avisa" "--ontem$PROPOSTA"
  relogio atto-campina "ATTO-Campina todo dia, depois que o FTP recebe o dado" "*-*-* 11:00:00 UTC"
  # o segundo agente, noutro processo: audita o que o primeiro acabou de gerar. Roda mesmo se o primeiro falhar.
  # Os 90 s são para quando a máquina liga e os dois disparam juntos: o primeiro pega a trava, e o segundo espera
  servico atto-campina-auditor "ATTO-Campina: o segundo agente audita os arquivos contra o bruto" "--ontem" atto-campina-validar atto-campina.service
  relogio atto-campina-auditor "ATTO-Campina: auditoria do segundo agente, todo dia" "*-*-* 11:15:00 UTC"
  servico atto-campina-semana "ATTO-Campina: relatório da semana" "--semana$PROPOSTA"
  relogio atto-campina-semana "ATTO-Campina: relatório da semana, às segundas" "Mon *-*-* 11:30:00 UTC"
  servico atto-campina-validacao "ATTO-Campina: validação dos instrumentos" "" atto-campina-validar
  relogio atto-campina-validacao "ATTO-Campina: validação, todo dia 2" "*-*-02 12:30:00 UTC"
  local ligar="atto-campina.timer atto-campina-auditor.timer atto-campina-semana.timer atto-campina-validacao.timer"
  if [ "$PAINEL" = "sim" ]; then
    cat > "$UNIDADES/atto-campina-painel.service" <<UNIDADE
[Unit]
Description=ATTO-Campina: painel em http://localhost:8501

[Service]
Environment=STREAMLIT_SERVER_HEADLESS=true STREAMLIT_SERVER_PORT=8501
Environment=STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
# só esta máquina; para abrir na rede do laboratório, troque por 0.0.0.0
Environment=STREAMLIT_SERVER_ADDRESS=127.0.0.1
ExecStart="$BIN/atto-campina-painel" --saida "$SAIDA"
Restart=on-failure
RestartSec=30

[Install]
WantedBy=default.target
UNIDADE
    ligar="$ligar atto-campina-painel.service"
  fi
  if ! systemctl --user daemon-reload 2>/dev/null; then
    echo "O systemd do usuário não respondeu: as unidades ficaram em $UNIDADES, sem ligar."
    echo "Entre na máquina como este usuário (não por su/sudo) e rode o instalador de novo, ou use --cron."
    return 0
  fi
  # shellcheck disable=SC2086
  systemctl --user enable --now $ligar
  # sem isto, as tarefas do usuário param quando ele sai da sessão
  if ! loginctl enable-linger "$USER" 2>/dev/null; then
    echo "Para a rotina rodar sem ninguém logado: sudo loginctl enable-linger $USER"
  fi
}

agendar_cron() {
  command -v crontab >/dev/null || erro "não achei o cron"
  local dia auditor semana mes
  dia="$(date -d '11:00 UTC' '+%-M %-H')"            # o cron usa a hora local da máquina
  auditor="$(date -d '11:15 UTC' '+%-M %-H')"        # outro processo; se o primeiro não acabou, ele espera
  semana="$(date -d '11:30 UTC' '+%-M %-H')"
  mes="$(date -d '12:30 UTC' '+%-M %-H')"
  local senha="set -a; . \"$CONFIG/senha.env\"; set +a;"
  local antes="$senha \"$BIN/atto-campina\""
  { tirar_do_cron
    echo "# >>> atto-campina (instalar.sh)"
    echo "$dia * * * $antes --ontem$PROPOSTA --avisar $OPCOES >/dev/null 2>&1"
    echo "$auditor * * * $senha \"$BIN/atto-campina-validar\" --ontem --avisar $OPCOES >/dev/null 2>&1"
    echo "$semana * * 1 $antes --semana$PROPOSTA --avisar $OPCOES >/dev/null 2>&1"
    echo "$mes 2 * * $senha \"$BIN/atto-campina-validar\" --avisar $OPCOES >/dev/null 2>&1"
    echo "# <<< atto-campina"
  } | crontab -
  [ "$PAINEL" = "sim" ] && echo "Painel: rode $BIN/atto-campina-painel --saida \"$SAIDA\""
  return 0
}

case "$AGENDA" in
  systemd)
    if command -v systemctl >/dev/null; then agendar_systemd; else agendar_cron; fi ;;
  cron) agendar_cron ;;
esac

# ---------------------------------------------------------------- confere
echo
set -a
# shellcheck source=/dev/null
. "$CONFIG/senha.env"
set +a
"$BIN/atto-campina" --verificar --dados "$DADOS" --saida "$SAIDA" || true
cat <<FIM

Falta configurar o e-mail:
  1. cp "$CONFIG/email.json.exemplo" "$CONFIG/email.json" e troque a conta e o destino;
  2. ponha a senha (no Gmail, uma "senha de app") em "$CONFIG/senha.env", só você lê;
  3. teste: set -a; . "$CONFIG/senha.env"; "$BIN/atto-campina" --testar-email

Rodar agora, sem esperar o horário:
  "$BIN/atto-campina" --ontem$PROPOSTA $OPCOES
  "$BIN/atto-campina-validar" --ontem $OPCOES
FIM
