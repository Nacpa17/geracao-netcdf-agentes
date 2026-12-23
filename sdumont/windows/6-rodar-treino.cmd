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
echo Conexao ok. Este atalho faz o TREINO do modelo da ficha no SDumont:
echo   1. atualiza o codigo e confere o peft no ambiente;
echo   2. submete o job da 3a rodada: mede quanto o 7B sem treino e o da 1a rodada
echo      leem de 399 descricoes. Se o sem treino ja basta, nao treina; se nao, treina o
echo      modelo novo com perguntas curtas e formatos variados, parando no melhor ponto,
echo      e avalia tudo nos 18 formatos. Leva umas 2 horas, no maximo 6.
echo   3. mostra o comeco do job, por uns 2 minutos, para ver se ele arrancou bem.
echo Depois disso pode fechar esta janela: o job continua la.
echo Para acompanhar: 4-painel. Para baixar no fim: 3-baixar-resultados.
echo.
echo A senha e pedida uma vez so: 5 senhas erradas bloqueiam a conta.
echo Quando estiver pronto para digitar a senha, aperte uma tecla.
pause >nul
ssh -t -o NumberOfPasswordPrompts=1 %LOGIN%@%HOST% "cd ~/geracao-netcdf-agentes && git fetch -q origin && git reset -q --hard origin/main && (setsid nohup bash sdumont/preparar.sh treino > ~/treino_preparar.log 2>&1 & echo $! > ~/treino_preparar.pid) && sleep 2 && tail --pid=$(cat ~/treino_preparar.pid) -n +1 -f ~/treino_preparar.log"
if errorlevel 255 (
  echo.
  echo A SENHA FOI RECUSADA. Nao tente de novo agora: 5 senhas erradas bloqueiam a conta.
  echo Confira o Caps Lock e o teclado e so rode de novo quando tiver certeza da senha.
  pause & exit /b 1
)
echo.
pause
