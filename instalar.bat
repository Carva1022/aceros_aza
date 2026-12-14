@echo off
setlocal EnableExtensions
cd /d "%~dp0"
if errorlevel 1 goto failed

REM Instala todo desde cero; no reutiliza entornos de otros computadores.
REM Opcion /automatico: evita pausas cuando lo llama iniciar.bat.
echo ===============================================
echo    ACEROS AZA - INSTALACION LIMPIA
echo ===============================================

REM Preferir Python 3.13 si esta disponible; en otro caso, Python 3.10 a 3.15.
set "PY_CMD="
py -3.13 -c "import sys; sys.exit(0 if sys.version_info[:2] == (3, 13) else 1)" >nul 2>&1
if not errorlevel 1 set "PY_CMD=py -3.13"
if not defined PY_CMD (
    py -3 -c "import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] < (3, 16) else 1)" >nul 2>&1
    if not errorlevel 1 set "PY_CMD=py -3"
)
if not defined PY_CMD (
    python -c "import sys; sys.exit(0 if (3, 10) <= sys.version_info[:2] < (3, 16) else 1)" >nul 2>&1
    if not errorlevel 1 set "PY_CMD=python"
)
if not defined PY_CMD goto python_missing

echo.
echo [1/4] Preparando entorno virtual...
if exist ".venv\" (
    echo Eliminando el entorno anterior, que puede contener Pillow danado...
    rmdir /s /q ".venv"
    if exist ".venv\" goto failed
)
%PY_CMD% -m venv ".venv"
if errorlevel 1 goto failed

echo.
echo [2/4] Actualizando pip...
".venv\Scripts\python.exe" -m pip install --upgrade --no-cache-dir pip
if errorlevel 1 goto failed

echo.
echo [3/4] Instalando librerias nuevas desde requirements.txt...
".venv\Scripts\python.exe" -m pip install --no-cache-dir --only-binary Pillow -r requirements.txt
if errorlevel 1 goto failed

".venv\Scripts\python.exe" -m pip check
if errorlevel 1 goto failed

echo.
echo [4/4] Comprobando Pillow y los componentes de la app...
".venv\Scripts\python.exe" -c "from PIL import Image; import PIL._imaging; Image.new('RGB', (1, 1)); from flask import Flask; from apscheduler.schedulers.background import BackgroundScheduler; from PySide6.QtWebEngineWidgets import QWebEngineView; print('OK: Pillow y dependencias cargadas correctamente.')"
if errorlevel 1 goto failed

echo.
echo INSTALACION COMPLETADA. Abre iniciar.bat para iniciar Aceros AZA.
if /I not "%~1"=="/automatico" pause
exit /b 0

:python_missing
echo.
echo ERROR: Se requiere Python 3.10 o superior instalado y accesible.
echo Recomendado: Python 3.13 para Windows. Marca Add Python to PATH.
goto failed

:failed
echo.
echo No se pudo completar la instalacion.
echo Revisa los mensajes anteriores y que tengas conexion a Internet.
echo Los datos de la carpeta data NO se han borrado.
if /I not "%~1"=="/automatico" pause
exit /b 1
