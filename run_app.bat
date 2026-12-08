@echo off
REM Starts the GeoM-KIN web app with the live CPCB feed (fetch on start, then every 15 min).
REM   run_app.bat            live mode (needs DATA_GOV_IN_API_KEY in .env)
REM   run_app.bat --no-fetch serve the saved snapshot only
cd /d "%~dp0"
if not exist frontend_data\kilns.json (
  echo frontend_data is missing - run: python scripts\15_export_frontend.py
  exit /b 1
)
echo Press Ctrl+C in this window to stop the app.
python scripts\live_server.py %*
