@echo off
rem Клиент B «Расчётный центр» (порт 8152). Переключатель профилей B/S в шапке.
cd /d %~dp0
python B\launch.py
