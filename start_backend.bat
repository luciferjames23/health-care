@echo off
cd /d %~dp0backend
if exist .venv (
    call .venv\Scripts\activate.bat
) else if exist venv (
    call venv\Scripts\activate.bat
) else (
    python -m venv .venv
    call .venv\Scripts\activate.bat
    pip install -r requirements.txt
)
python dev_server.py main:app --reload --host 127.0.0.1 --port 8000
