@echo off
cd /d "%~dp0"
python -m pip install -r requirements.txt
python -m PyInstaller --noconsole --onedir --name G435Pro --exclude-module PySide6.QtNetworkAuth run.pyw
echo Папка: dist\G435Pro (запускать G435Pro.exe)  (для установщика: Inno Setup, скрипт installer.iss)
