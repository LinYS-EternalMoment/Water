@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"
title Water - Compiler & WT Decompiler

:menu
cls
echo ============================================================
echo   Water 1.0  -  Compiler + WT Semantic Decompiler
echo ============================================================
echo.
echo   1  Compile a source file to .wbc  (stripped)
echo   2  Compare traditional vs WT decompilation
echo   3  Round-trip verify (compile -^> WT -^> recompile)
echo   4  Decompile .wbc with WT to Python
echo   5  Decompile .wbc with Traditional mode
echo   6  List supported languages / toolchains
echo   7  Explain the WT pipeline
echo   8  Run a .wbc on the Water VM
echo   0  Exit
echo.
set "choice="
set /p "choice=Select [0-8]: "

if "%choice%"=="0" exit /b 0
if "%choice%"=="1" goto compile
if "%choice%"=="2" goto compare
if "%choice%"=="3" goto verify
if "%choice%"=="4" goto wt
if "%choice%"=="5" goto trad
if "%choice%"=="6" goto langs
if "%choice%"=="7" goto wtinfo
if "%choice%"=="8" goto run
goto menu

:compile
set "src="
set /p "src=Source file path: "
if not exist "%src%" goto missing
python -m water compile "%src%" --strip
goto done

:compare
set "src="
set /p "src=.wbc file path: "
if not exist "%src%" goto missing
python -m water compare "%src%"
goto done

:verify
set "src="
set /p "src=Source file path: "
if not exist "%src%" goto missing
python -m water verify "%src%"
goto done

:wt
set "src="
set /p "src=.wbc file path: "
if not exist "%src%" goto missing
python -m water decompile "%src%" --mode wt --target python
goto done

:trad
set "src="
set /p "src=.wbc file path: "
if not exist "%src%" goto missing
python -m water decompile "%src%" --mode traditional
goto done

:langs
python -m water langs
goto done

:wtinfo
python -m water wt-info
goto done

:run
set "src="
set /p "src=.wbc file path: "
if not exist "%src%" goto missing
python -m water run "%src%"
goto done

:missing
echo File not found: %src%
goto done

:done
echo.
pause
goto menu
