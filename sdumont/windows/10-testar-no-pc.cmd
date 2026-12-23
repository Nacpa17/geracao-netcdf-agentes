@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
set "VENV=pc\.venv"
set "PACOTE="
for /f "delims=" %%W in ('dir /b /o:d "pc\geracao_netcdf-*.whl" 2^>nul') do set "PACOTE=pc\%%W"
if not defined PACOTE (
  echo Falta o pacote pc\geracao_netcdf-*.whl nesta pasta. Peca ao Claude para copiar de novo.
  pause & exit /b 1
)
if not exist testar_no_pc.py (
  echo Falta o testar_no_pc.py nesta pasta. Peca ao Claude para copiar de novo.
  pause & exit /b 1
)
where ollama >nul 2>nul || (
  echo O Ollama nao foi encontrado. Instale de ollama.com e rode antes o 9-modelo-no-ollama.cmd.
  pause & exit /b 1
)
set "PY="
py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys" >nul 2>nul && set "PY=python"
if not defined PY (
  echo Nao encontrei o Python. Instale em https://www.python.org/downloads/ marcando
  echo "Add python.exe to PATH" e rode de novo.
  pause & exit /b 1
)
echo Este atalho roda no seu PC os 13 formatos, 7 do benchmark e 6 novos, com o 7B treinado
echo no Ollama, como foi feito no SDumont, e no fim compara formato a formato com o de la.
echo.
echo   1 = so o processador, ficha-7b-cpu: o caso de uma maquina sem placa de video.
echo       Leva perto de 1 hora com o processador no maximo: nao jogue nem faca live nesse tempo.
echo   2 = placa de video, ficha-7b: bem mais rapido, se a placa tiver memoria para o modelo.
echo.
echo O PC nao entra em suspensao durante o teste. Fechar a janela interrompe o teste.
echo.
choice /c 12 /n /t 60 /d 1 /m "Digite 1 ou 2; sem resposta em 60 segundos, vai o 1: "
if errorlevel 2 (set "MODELO=ficha-7b") else (set "MODELO=ficha-7b-cpu")
echo.
if not exist "%VENV%\Scripts\python.exe" (
  echo Primeira vez: criando o ambiente Python do teste em pc\.venv...
  %PY% -m venv "%VENV%"
  if errorlevel 1 goto erro_ambiente
)
echo Conferindo o pacote e as dependencias; na primeira vez baixa uns 100 MB da internet...
"%VENV%\Scripts\python.exe" -m pip install --upgrade "%PACOTE%"
if errorlevel 1 goto erro_ambiente
ollama list >nul 2>nul
if errorlevel 1 (
  echo Abrindo o Ollama...
  if exist "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe" start "" "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe"
  timeout /t 15 >nul
)
if exist "modelos\ficha-7b-q8_0.gguf" (
  echo Atualizando o %MODELO% no Ollama com o Modelfile desta pasta...
  ollama create %MODELO% -f Modelfile-%MODELO% >nul
  if errorlevel 1 goto erro_ollama
)
echo.
"%VENV%\Scripts\python.exe" testar_no_pc.py --modelo %MODELO%
if errorlevel 1 (
  echo.
  echo Algo deu errado: a mensagem esta acima e no teste.log, na pasta resultados\pc. Avise o Claude.
  pause & exit /b 1
)
echo.
echo Pronto. Avise o Claude: ele le os resultados na pasta resultados\pc.
pause
exit /b

:erro_ambiente
echo.
echo Nao consegui preparar o ambiente Python; a mensagem esta acima. Copie a janela para o Claude.
pause & exit /b 1

:erro_ollama
echo.
echo O Ollama nao conseguiu atualizar o modelo; a mensagem esta acima. Copie a janela para o Claude.
pause & exit /b 1
