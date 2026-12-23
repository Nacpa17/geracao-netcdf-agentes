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
  echo Falta o pacote pc\geracao_netcdf-*.whl nesta pasta. Peca ao Claude para copiar de novo.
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
echo Este atalho mostra 399 descricoes de arquivos ao Qwen2.5-Coder 7B sem treino e ao ficha-7b,
echo na placa de video, e confere o que cada um le: o fuso, o inicio ou fim do intervalo e a
echo ordem da data. Leva uns 15 minutos por modelo e nao precisa da VPN. Na primeira vez, baixa
echo o modelo sem treino da biblioteca do Ollama: 4,7 GB. Fechar a janela interrompe o teste.
echo.
echo Atualizando o pacote...
"pc\.venv\Scripts\python.exe" -m pip install -q --upgrade "%PACOTE%"
if errorlevel 1 (
  echo Nao consegui atualizar o pacote; a mensagem esta acima. Copie a janela para o Claude.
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
  echo Nao consegui baixar o qwen2.5-coder:7b; a mensagem esta acima. Copie a janela para o Claude.
  pause & exit /b 1
)
echo.
"pc\.venv\Scripts\python.exe" ler_descricoes_no_pc.py --modelo qwen2.5-coder:7b --modelo ficha-7b
if errorlevel 1 (
  echo.
  echo Algo deu errado: a mensagem esta acima e no arquivo .log, na pasta resultados\pc. Avise o Claude.
  pause & exit /b 1
)
echo.
echo Pronto. Avise o Claude: ele le os resultados na pasta resultados\pc.
pause
