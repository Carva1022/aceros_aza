@echo off
setlocal EnableExtensions
cd /d "%~dp0"
if errorlevel 1 goto failed

REM Primera ejecucion: instala automaticamente las dependencias en este equipo.
REM Si Pillow esta roto, vuelve a crear el entorno limpio.
set "REINSTALAR="
if not exist ".venv\Scripts\python.exe" set "REINSTALAR=1"
if not defined REINSTALAR (
    ".venv\Scripts\python.exe" -c "from PIL import Image; import PIL._imaging; Image.new('RGB', (1, 1)); from flask import Flask; from apscheduler.schedulers.background import BackgroundScheduler; from PySide6.QtWebEngineWidgets import QWebEngineView" >nul 2>&1
    if errorlevel 1 set "REINSTALAR=1"
)
if defined REINSTALAR (
    echo Primera ejecucion o dependencias danadas: instalando entorno limpio...
    call "%~dp0instalar.bat" /automatico
    if errorlevel 1 goto failed
)

if not exist ".env" (
    ".venv\Scripts\python.exe" configurar.py
    if errorlevel 1 goto failed
    choice /M "Cargar 540 inspecciones simuladas en una base nueva"
    if not errorlevel 2 ".venv\Scripts\python.exe" demo.py
)
echo Iniciando Aceros AZA...
".venv\Scripts\python.exe" -m src.main %*
if errorlevel 1 goto failed
exit /b 0

:failed
echo.
echo No se pudo iniciar. Revisa los errores de la consola.
echo Puedes ejecutar instalar.bat para rehacer las dependencias.
pause
exit /b 1
