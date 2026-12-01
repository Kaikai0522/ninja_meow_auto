@echo off
chcp 65001 >nul
cd /d "%~dp0ninja_auto"
if not exist config.json copy config.example.json config.json >nul
start "" pythonw panel.py
