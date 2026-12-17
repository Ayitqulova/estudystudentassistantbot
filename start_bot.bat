@echo off
REM eStudy Student Assistant botini ishga tushirish (ikki marta bosing).
REM To'xtatish: shu oynada Ctrl+C yoki oynani yoping.
cd /d "%~dp0"
chcp 65001 >nul
set PYTHONIOENCODING=utf-8
echo Bot ishga tushmoqda... (to'xtatish: Ctrl+C)
venv\Scripts\python.exe main.py
echo.
echo Bot to'xtadi. Xato bo'lsa, yuqoridagi yozuvlarni o'qing yoki logs\bot.log ni oching.
pause
