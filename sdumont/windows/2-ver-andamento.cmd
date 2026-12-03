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
echo Quando estiver pronto para digitar a senha, aperte uma tecla.
pause >nul
ssh -t %LOGIN%@%HOST% "echo '== Preparacao (ultimas linhas)'; tail -n 12 ~/preparar_tudo.log 2>/dev/null; echo; echo '== Fila'; squeue -u $USER; echo; echo '== Rodadas terminadas:' $(ls ~/geracao-netcdf-agentes/benchmarks/results/sdumont_2*/*/resumo.json 2>/dev/null | wc -l) 'de 10'; ls ~/geracao-netcdf-agentes/benchmarks/results/sdumont_2*/*/resumo.json 2>/dev/null | sed 's#.*/sdumont_#sdumont_#'"
echo.
pause
