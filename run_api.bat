@echo off
rem Сервис HTTP API (порт 8150). Только сервис читает и меняет БД.
cd /d %~dp0
python API\server.py
