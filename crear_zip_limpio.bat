@echo off
setlocal
cd /d "%~dp0"
py -3 crear_zip_limpio.py
if errorlevel 1 python crear_zip_limpio.py
if errorlevel 1 (
    echo Error al crear el archivo ZIP. Comprueba que Python esta instalado.
) else (
    echo El nuevo ZIP no contiene .venv ni cache de Python.
)
pause
