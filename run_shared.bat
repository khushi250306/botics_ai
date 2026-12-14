@echo off
REM Starts the dashboard so colleagues on the same office network can open it, protected by a password.
set /p BOTICS_PASSWORD=Choose a password for visitors: 
echo.
echo Share this address with colleagues on the same network (replace the part before :8501 with your IPv4 address below):
ipconfig | findstr /i "IPv4"
echo   example: http://192.168.1.25:8501
echo.
python -m streamlit run app/app.py --server.address 0.0.0.0 --server.port 8501
