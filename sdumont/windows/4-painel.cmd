@echo off
chcp 65001 >nul
cd /d "%~dp0"
set "LOG=%~dp0painel.log"
set "PYTHONUNBUFFERED=1"
set "PYTHONIOENCODING=utf-8"
echo [%date% %time%] 4-painel iniciado> "%LOG%"

rem Se o painel ja estiver aberto, so abre o navegador.
powershell -NoProfile -Command "try{(New-Object Net.Sockets.TcpClient('127.0.0.1',8501)).Close();exit 0}catch{exit 1}" >nul 2>nul
if not errorlevel 1 goto ja_aberto

set "PY="
py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys" >nul 2>nul && set "PY=python"
if not defined PY goto sem_python
%PY% -c "import sys; print('Python', sys.version)" >> "%LOG%" 2>&1

%PY% -c "import streamlit, paramiko, pandas" >nul 2>nul && goto abrir
echo Instalando o Streamlit e o paramiko (so na primeira vez, de 1 a 3 minutos)...
echo [%time%] instalando streamlit, paramiko e pandas>> "%LOG%"
%PY% -m pip install --user --disable-pip-version-check streamlit paramiko pandas >> "%LOG%" 2>&1
if errorlevel 1 goto erro_pip

:abrir
echo [%time%] iniciando o streamlit>> "%LOG%"
echo.
echo Abrindo o painel no navegador: http://127.0.0.1:8501
echo Deixe esta janela aberta enquanto usar o painel. Para fechar o painel, feche esta janela.
start "" powershell -NoProfile -WindowStyle Hidden -Command "for($i=0;$i -lt 120;$i++){try{(New-Object Net.Sockets.TcpClient('127.0.0.1',8501)).Close();Start-Process 'http://127.0.0.1:8501';exit}catch{Start-Sleep 1}}"
%PY% -m streamlit run painel_sdumont.py --server.address 127.0.0.1 --server.port 8501 --server.headless true --browser.gatherUsageStats false >> "%LOG%" 2>&1
echo [%time%] o streamlit parou, codigo %errorlevel%>> "%LOG%"
echo.
echo O painel parou. Ultimas linhas do registro (painel.log):
powershell -NoProfile -Command "Get-Content -Tail 15 -Encoding UTF8 -LiteralPath '%LOG%'"
pause
exit /b

:ja_aberto
echo [%time%] o painel ja estava aberto, so abri o navegador>> "%LOG%"
echo O painel ja esta aberto. Abrindo o navegador...
start "" "http://127.0.0.1:8501"
timeout /t 3 >nul
exit /b

:sem_python
echo [%time%] Python nao encontrado>> "%LOG%"
echo Nao encontrei o Python. Instale em https://www.python.org/downloads/ marcando "Add python.exe to PATH" e rode de novo.
pause
exit /b 1

:erro_pip
echo [%time%] a instalacao falhou>> "%LOG%"
echo A instalacao falhou. Ultimas linhas do registro (painel.log):
powershell -NoProfile -Command "Get-Content -Tail 15 -Encoding UTF8 -LiteralPath '%LOG%'"
pause
exit /b 1
