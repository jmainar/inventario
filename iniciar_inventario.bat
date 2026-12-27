@echo off
setlocal
cd /d "%~dp0"
title Inventario personal

where python >nul 2>nul
if %errorlevel%==0 (
    python app.py
    goto :fin
)

where py >nul 2>nul
if %errorlevel%==0 (
    py app.py
    goto :fin
)

echo No se encontro Python instalado. Instala Python 3.14 desde python.org y volve a intentar.
pause
exit /b 1

:fin
if errorlevel 1 (
    echo.
    echo La aplicacion se cerro con un error. Revisa el mensaje de arriba.
    pause
)
endlocal
