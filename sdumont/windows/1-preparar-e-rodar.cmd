@echo off
chcp 65001 >nul
set LOGIN=eduardo.souza
set HOST=login.sdumont2nd.lncc.br
where ssh >nul 2>nul || (
  echo O cliente SSH do Windows nao esta instalado.
  echo Instale em Configuracoes ^> Sistema ^> Recursos opcionais ^> Cliente OpenSSH.
  pause & exit /b 1
)
echo Testando a conexao com o SDumont2nd...
powershell -NoProfile -Command "if (Test-NetConnection %HOST% -Port 22 -InformationLevel Quiet -WarningAction SilentlyContinue) {exit 0} else {exit 1}"
if errorlevel 1 (
  echo.
  echo Nao consegui chegar ao SDumont2nd. Ligue a VPN do LNCC e rode de novo.
  pause & exit /b 1
)
echo Conexao ok. Digite a sua senha do SDumont quando o SSH pedir (ela nao aparece na tela).
echo Na primeira vez, o SSH pergunta se voce confia no servidor: digite yes e Enter.
echo.
echo A senha e pedida uma vez so: 5 senhas erradas bloqueiam a conta.
echo Quando estiver pronto para digitar a senha, aperte uma tecla.
pause >nul
ssh -t -o NumberOfPasswordPrompts=1 %LOGIN%@%HOST% "cd ~ && (test -d geracao-netcdf-agentes || git clone -q https://github.com/Nacpa17/geracao-netcdf-agentes.git) && cd geracao-netcdf-agentes && git fetch -q origin && git reset -q --hard origin/main && (setsid nohup bash sdumont/preparar.sh tudo > ~/preparar_tudo.log 2>&1 & echo $! > ~/preparar_tudo.pid) && sleep 2 && echo 'Rodando no SDumont. Pode fechar esta janela a qualquer momento: o processo continua la.' && tail --pid=$(cat ~/preparar_tudo.pid) -n +1 -f ~/preparar_tudo.log"
if errorlevel 255 (
  echo.
  echo A SENHA FOI RECUSADA. Nao tente de novo agora: 5 senhas erradas bloqueiam a conta.
  echo Confira o Caps Lock e o teclado e so rode de novo quando tiver certeza da senha.
  pause & exit /b 1
)
echo.
echo Fim. Para acompanhar depois, use 2-ver-andamento.cmd.
pause
