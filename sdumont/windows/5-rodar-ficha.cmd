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
echo Conexao ok. Este atalho submete a grade da FICHA (o modelo so confere a ficha de leitura):
echo 7B, 14B e 32B, nos 7 formatos do benchmark e nos 6 formatos novos, com e sem pontos de controle.
echo Leva uns minutos na fila e menos de 1 hora rodando. Acompanhe pelo 4-painel.
echo.
echo A senha e pedida uma vez so: 5 senhas erradas bloqueiam a conta.
echo Quando estiver pronto para digitar a senha, aperte uma tecla.
pause >nul
ssh -t -o NumberOfPasswordPrompts=1 %LOGIN%@%HOST% "cd ~/geracao-netcdf-agentes && git fetch -q origin && git reset -q --hard origin/main && bash sdumont/preparar.sh ficha"
if errorlevel 255 (
  echo.
  echo A SENHA FOI RECUSADA. Nao tente de novo agora: 5 senhas erradas bloqueiam a conta.
  echo Confira o Caps Lock e o teclado e so rode de novo quando tiver certeza da senha.
  pause & exit /b 1
)
echo.
pause
