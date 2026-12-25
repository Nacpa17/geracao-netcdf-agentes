@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"
set "PIP_DISABLE_PIP_VERSION_CHECK=1"
set "PACOTE="
for /f "delims=" %%W in ('dir /b /o:d "pc\geracao_netcdf-*.whl" 2^>nul') do set "PACOTE=pc\%%W"
if not defined PACOTE (
  echo Falta o pacote pc\geracao_netcdf-*.whl: gere com pip wheel no repositorio e copie para a pasta pc.
  pause & exit /b 1
)
if not exist "pc\.venv\Scripts\python.exe" (
  echo Rode antes o 10-testar-no-pc.cmd: ele cria o ambiente Python que este atalho usa.
  pause & exit /b 1
)
where ollama >nul 2>nul || (
  echo O Ollama nao foi encontrado. Instale de ollama.com e rode antes o 9-modelo-no-ollama.cmd.
  pause & exit /b 1
)
echo Este atalho da ao agente de aparelho novo os arquivos de aparelhos que ele nunca tinha visto,
echo sem modelo e com o Qwen2.5-Coder 7B sem treino, e mostra o que o modelo muda. O modelo so le a
echo descricao de cada aparelho. Leva uns 20 minutos e nao precisa da VPN. Na primeira vez, baixa os
echo arquivos, uns 30 MB, e o modelo, 4,7 GB, se ele ainda nao estiver no Ollama. Fechar a janela
echo interrompe o teste.
echo.
echo Atualizando o pacote...
"pc\.venv\Scripts\python.exe" -m pip install -q --upgrade "%PACOTE%"
if errorlevel 1 (
  echo Nao consegui atualizar o pacote; a mensagem esta acima.
  pause & exit /b 1
)
ollama list >nul 2>nul
if errorlevel 1 (
  echo Abrindo o Ollama...
  if exist "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe" start "" "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe"
  timeout /t 15 >nul
)
echo.
ollama pull qwen2.5-coder:7b
if errorlevel 1 (
  echo Nao consegui baixar o qwen2.5-coder:7b; a mensagem esta acima.
  pause & exit /b 1
)
echo.
"pc\.venv\Scripts\python.exe" ineditos_no_pc.py --modelo qwen2.5-coder:7b
if errorlevel 1 (
  echo.
  echo Algo deu errado: a mensagem esta acima e no arquivo .log, na pasta resultados\pc.
  pause & exit /b 1
)
echo.
echo Pronto. Os resultados estao na pasta resultados\pc.
pause
