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
echo A senha e pedida duas vezes, uma tentativa em cada: 5 senhas erradas bloqueiam a conta.
echo Quando estiver pronto para digitar a senha, aperte uma tecla.
pause >nul
ssh -o NumberOfPasswordPrompts=1 %LOGIN%@%HOST% "cd geracao-netcdf-agentes && n=$(squeue -h -u $USER | wc -l) && squeue -u $USER && if [ $n -gt 0 ]; then echo Ha job na fila ou rodando: o codigo de la nao foi atualizado.; else git fetch -q origin && git reset -q --hard origin/main; fi && for p in $(ls -1dt benchmarks/results/sdumont_treino_*/ | head -n 1); do sacct -u $USER -S now-7days -X --format=JobID,JobName%%30,Partition%%20,State%%20,Elapsed,Submit,Start,End,ExitCode > ${p}logs/estado_dos_jobs.txt; done; bash sdumont/preparar.sh resultados"
if errorlevel 1 goto falhou
echo.
echo Agora o download (a senha de novo):
scp -o NumberOfPasswordPrompts=1 %LOGIN%@%HOST%:resultados_sdumont.tar.gz "%~dp0resultados_sdumont.tar.gz" || (pause & exit /b 1)
if not exist "%~dp0resultados" mkdir "%~dp0resultados"
tar -xzf "%~dp0resultados_sdumont.tar.gz" -C "%~dp0resultados"
echo.
echo Pronto: os resultados estao na pasta "resultados", ao lado deste arquivo.
pause
exit /b

:falhou
echo.
echo A primeira parte (empacotar os resultados no SDumont) falhou: talvez a senha nao foi
echo digitada a tempo (o servidor desiste em uns 2 minutos) ou foi recusada.
echo Nada foi baixado. Se a senha foi recusada, NAO rode de novo agora: 5 senhas erradas
echo bloqueiam a conta. Confira o Caps Lock e o teclado antes.
pause
exit /b 1
