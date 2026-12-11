@echo off
chcp 65001 >nul
cd /d "%~dp0"
set LOGIN=eduardo.souza
set HOST=login.sdumont2nd.lncc.br
set ARQ=ficha-7b-q8_0.gguf
where ollama >nul 2>nul || (
  echo O Ollama nao foi encontrado. Instale de ollama.com ou abra o Ollama uma vez e rode de novo.
  pause & exit /b 1
)
if exist "modelos\%ARQ%" goto criar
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
echo Conexao ok. Este atalho leva o 7B treinado, comprimido, para o Ollama do seu PC:
echo   1. baixa do SDumont o arquivo %ARQ%, de uns 8 GB, para a pasta modelos;
echo      ele so existe la depois dos comandos do COMPRIMIR.txt;
echo   2. cria no Ollama o ficha-7b, que usa a placa de video, e o ficha-7b-cpu, so o processador;
echo   3. faz uma pergunta curta ao ficha-7b-cpu, para ver se ele responde.
echo.
echo A senha e pedida uma vez so: 5 senhas erradas bloqueiam a conta.
echo Quando estiver pronto para digitar a senha, aperte uma tecla.
pause >nul
if not exist modelos mkdir modelos
scp -o NumberOfPasswordPrompts=1 %LOGIN%@%HOST%:geracao-netcdf-agentes/modelos/ficha-7b/%ARQ% "modelos\%ARQ%.parcial"
if errorlevel 1 (
  echo.
  echo O download falhou. Se a senha foi recusada, NAO tente de novo agora: 5 senhas erradas
  echo bloqueiam a conta. Se o arquivo nao existe no SDumont, rode antes os comandos do COMPRIMIR.txt.
  pause & exit /b 1
)
move /y "modelos\%ARQ%.parcial" "modelos\%ARQ%" >nul

:criar
ollama list >nul 2>nul
if errorlevel 1 (
  echo Abrindo o Ollama...
  if exist "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe" start "" "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe"
  timeout /t 15 >nul
)
ollama create ficha-7b -f Modelfile-ficha-7b
if errorlevel 1 goto erro_ollama
ollama create ficha-7b-cpu -f Modelfile-ficha-7b-cpu
if errorlevel 1 goto erro_ollama
ollama list
echo.
echo Teste rapido, so com o processador; pode levar um minuto:
ollama run ficha-7b-cpu "Responda apenas: ok"
echo.
echo Pronto. No agente, use --llm openai:ficha-7b-cpu@http://localhost:11434/v1
pause
exit /b

:erro_ollama
echo.
echo O Ollama nao conseguiu criar o modelo; a mensagem esta acima. Copie a janela para o Claude.
pause
