@echo off
rem Запуск всего комплекса: сервис + три клиента в отдельных окнах.
cd /d %~dp0
start "API (8150)" cmd /k python API\server.py
start "Клиент A (8151)" cmd /k python A\launch.py
start "Клиент B (8152)" cmd /k python B\launch.py
start "Клиент C (8153)" cmd /k python C\launch.py
echo Открыты 4 окна. Остановка каждого - Ctrl+C или закрытие окна.
