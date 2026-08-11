@echo off
setlocal

rem Always build from the directory containing this batch file.
pushd "%~dp0" || (
    echo ERROR: Cannot open the project directory.
    exit /b 1
)

set "APP_NAME=postgresDumpScript"
set "CONFIG_FILE=config.properties"

where uv >nul 2>&1
if errorlevel 1 (
    echo ERROR: uv is not installed or is not available in PATH.
    goto :failed
)

if not exist "main.py" (
    echo ERROR: main.py was not found in %CD%.
    goto :failed
)

if not exist "%CONFIG_FILE%" (
    echo ERROR: %CONFIG_FILE% was not found in %CD%.
    goto :failed
)

echo Installing project dependencies...
uv sync
if errorlevel 1 (
    echo ERROR: Dependency installation failed.
    goto :failed
)

echo Cleaning previous build...
if exist "build" rmdir /s /q "build"
if exist "dist" rmdir /s /q "dist"
if exist "%APP_NAME%.spec" del /q "%APP_NAME%.spec"

echo Building %APP_NAME%.exe...
uv run --with pyinstaller pyinstaller ^
    --noconfirm ^
    --clean ^
    --onefile ^
    --console ^
    --name "%APP_NAME%" ^
    --paths "." ^
    --hidden-import psycopg2 ^
    --collect-submodules psycopg2 ^
    "main.py"

if errorlevel 1 (
    echo ERROR: Build failed.
    goto :failed
)

copy /y "%CONFIG_FILE%" "dist\%CONFIG_FILE%" >nul
if errorlevel 1 (
    echo ERROR: Could not copy %CONFIG_FILE% to the dist directory.
    goto :failed
)

echo.
echo Build completed successfully.
echo Executable: %CD%\dist\%APP_NAME%.exe
echo Config:     %CD%\dist\%CONFIG_FILE%
popd
endlocal
exit /b 0

:failed
echo.
echo Build did not complete.
popd
endlocal
exit /b 1
