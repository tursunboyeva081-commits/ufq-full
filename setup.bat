@echo off
REM Windows: bitta buyruq bilan o'rnatish. setup.bat ni ikki marta bosing yoki cmd'da yozing.
cd /d "%~dp0"
where python >nul 2>nul || (echo Python 3.10+ topilmadi. https://www.python.org/downloads/ dan o'rnating va "Add Python to PATH" belgisini qo'ying. & pause & exit /b 1)
if not exist venv python -m venv venv
call venv\Scripts\activate.bat
python -m pip install -q --upgrade pip
pip install -q -r requirements.txt || (echo O'rnatishda xato & pause & exit /b 1)
python setup_env.py
echo --- testlar ---
python -m pytest -q -p no:warnings
echo --- tekshiruv ---
python doctor.py
echo.
echo Tayyor. Ishga tushirish: venv\Scripts\activate.bat ^&^& python run.py
pause
