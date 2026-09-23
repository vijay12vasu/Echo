@echo off
setlocal
set PYTHONPATH=%~dp0\..\
python "%~dp0\host.py" %*
