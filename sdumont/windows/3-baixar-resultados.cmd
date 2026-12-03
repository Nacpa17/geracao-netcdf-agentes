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
ssh %LOGIN%@%HOST% "cd geracao-netcdf-agentes && git fetch -q origin && git reset -q --hard origin/main && bash sdumont/preparar.sh resultados"
echo.
echo Agora o download (a senha de novo):
scp %LOGIN%@%HOST%:resultados_sdumont.tar.gz "%~dp0resultados_sdumont.tar.gz" || (pause & exit /b 1)
if not exist "%~dp0resultados" mkdir "%~dp0resultados"
tar -xzf "%~dp0resultados_sdumont.tar.gz" -C "%~dp0resultados"
echo.
echo Pronto: os resultados estao na pasta "resultados", ao lado deste arquivo.
pause
