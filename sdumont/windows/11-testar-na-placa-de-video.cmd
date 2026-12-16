@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYTHONUNBUFFERED=1"
if not exist "pc\.venv\Scripts\python.exe" (
  echo Rode antes o 10-testar-no-pc.cmd: ele cria o ambiente Python que este atalho usa.
  pause & exit /b 1
)
where ollama >nul 2>nul || (
  echo O Ollama nao foi encontrado. Instale de ollama.com e rode antes o 9-modelo-no-ollama.cmd.
  pause & exit /b 1
)
echo Os 13 formatos com o ficha-7b na placa de video, como o 10-testar-no-pc.cmd com a opcao 2.
echo O modelo precisa de uns 9 GB de memoria na placa; com menos, parte dele vai para o processador.
echo.
ollama list >nul 2>nul
if errorlevel 1 (
  echo Abrindo o Ollama...
  if exist "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe" start "" "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe"
  timeout /t 15 >nul
)
if exist "modelos\ficha-7b-q8_0.gguf" (
  echo Atualizando o ficha-7b no Ollama com o Modelfile desta pasta...
  ollama create ficha-7b -f Modelfile-ficha-7b >nul
  if errorlevel 1 goto erro_ollama
)
echo.
"pc\.venv\Scripts\python.exe" testar_no_pc.py --modelo ficha-7b
if errorlevel 1 (
  echo.
  echo Algo deu errado: a mensagem esta acima e no teste.log, na pasta resultados\pc. Avise o Claude.
  pause & exit /b 1
)
echo.
echo Pronto. Avise o Claude: ele le os resultados na pasta resultados\pc.
pause
exit /b

:erro_ollama
echo.
echo O Ollama nao conseguiu atualizar o modelo; a mensagem esta acima. Copie a janela para o Claude.
pause & exit /b 1
