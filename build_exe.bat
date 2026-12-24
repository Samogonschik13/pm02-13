@echo off
rem Сборка отдельных исполняемых файлов (по запросу преподавателя):
rem api.exe, A.exe, B.exe, C.exe через PyInstaller.
cd /d %~dp0
python -m pip install pyinstaller || goto :err
python -m PyInstaller --onefile --name api ^
  --add-data "API;API" --hidden-import actions --hidden-import db --hidden-import rules ^
  API\server.py || goto :err
python -m PyInstaller --onefile --name A ^
  --add-data "A\index.html;." --add-data "A\app.js;." --add-data "shared;shared" ^
  A\launch.py || goto :err
python -m PyInstaller --onefile --name B ^
  --add-data "B\index.html;." --add-data "B\app.js;." --add-data "shared;shared" ^
  B\launch.py || goto :err
python -m PyInstaller --onefile --name C ^
  --add-data "C\index.html;." --add-data "C\app.js;." --add-data "shared;shared" ^
  C\launch.py || goto :err
echo Готово: dist\api.exe, dist\A.exe, dist\B.exe, dist\C.exe
goto :eof
:err
echo Сборка не удалась, см. вывод выше
exit /b 1
