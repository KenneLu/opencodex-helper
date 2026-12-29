@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem ---------------------------------------------------------------------------
rem opencodex-helper build: gates -> PyInstaller -> release\<name>-<ver>\ -> frozen smoke
rem ASCII-only: cmd.exe parses .bat with the machine ANSI code page.
rem Usage: build.bat [norun] [nopause] [nosmoke]
rem   norun    do not start the built exe (starting it is the default)
rem   nopause  unattended (no "press any key") - used by CI
rem   nosmoke  skip the frozen smoke (CI: no local opencodex service env; ci)
rem ---------------------------------------------------------------------------

set RUN_AFTER=1
set NOPAUSE=
set NOSMOKE=
set BUILD_ARGS=%*
if not defined BUILD_ARGS goto :args_done
for %%a in (%BUILD_ARGS%) do (
  if /i "%%a"=="norun" set RUN_AFTER=
  if /i "%%a"=="nopause" set NOPAUSE=1
  if /i "%%a"=="nosmoke" set NOSMOKE=1
)
:args_done

set "PY=%PYTHON_EXE%"
if not defined PY set "PY=python"
"%PY%" -c "import sys" >nul 2>nul
if errorlevel 1 (
  echo [ERROR] Python not found. Put python on PATH or set PYTHON_EXE.
  if not defined NOPAUSE pause
  exit /b 1
)

rem Version single source of truth: VERSION in src\main.py.
rem Two-step parse (build-gate 0.1): split on '=', then keep the first whitespace-delimited
rem token. A trailing comment on the VERSION line would otherwise be swallowed into
rem the version string by the old "tokens=2,*" form and mangle the release path.
set VERSION=
for /f "tokens=2 delims==" %%a in ('%SystemRoot%\System32\findstr.exe /b /c:"VERSION = " src\main.py') do set VERSION=%%a
for /f "tokens=1" %%a in ("%VERSION:"=%") do set VERSION=%%a
if not defined VERSION (
  echo [ERROR] Cannot read VERSION from src\main.py.
  if not defined NOPAUSE pause
  exit /b 1
)
set VERSION=%VERSION:"=%
set APPNAME=opencodex-helper
set RELEASE_DIR=release\%APPNAME%-%VERSION%
set FROZEN_EXE=%RELEASE_DIR%\%APPNAME%.exe
set VERSION_INFO=%CD%\build\version_info.txt
rem Naming rule (2026-10-26): the exe name and every folder the app / updater /
rem user resolves are STABLE - no version. The version lives in the exe's PE
rem metadata (generated below) and in the release ASSET name only; the
rem versioned release build dir below is an internal build artifact.

echo [VERSION] %VERSION%  release: %RELEASE_DIR%

rem release-layout RELAXED (2026-09-19): target-dir existence is INFO, not a refusal.
rem The refusal condition is the running-instance guard below (build-run-detect); safety comes
rem from exe-delete-guard - the live instance holds its own exe (no FILE_SHARE_DELETE), so the
rem kernel rejects deleting it with winerror 32 rather than emptying it silently.
rem CLEANLINESS IS NOT RELAXED: the old dir is removed right after that guard, so
rem the build always assembles from scratch and never reuses a stale file.
if exist "%RELEASE_DIR%" echo [INFO] %RELEASE_DIR% exists - will be removed and rebuilt from scratch.

rem Running-instance guard (build-run-detect refined 2026-09-19): refuse ONLY when the live
rem instance runs FROM THE TARGET release dir. Building a DIFFERENT version dir is
rem safe - files differ, and the frozen smoke pins OPENCODEX_HELPER_DATA_DIR and
rem (after the smoke-no-bypass-startup fix) does not take the mutex. What IS unsafe is deleting or
rem overwriting the dir a live instance runs from. The same guard must precede any
rem manual rm of a release dir.
set "RUNNING_EXE="
for /f "usebackq delims=" %%p in (`%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe -NoProfile -Command "(Get-Process -Name %APPNAME% -ErrorAction SilentlyContinue).Path | Select-Object -First 1"`) do set "RUNNING_EXE=%%p"
set "RUNNING_DIR="
if defined RUNNING_EXE for %%d in ("%RUNNING_EXE%") do set "RUNNING_DIR=%%~dpd"
rem Normalize RUNNING_DIR so the compare below can match: %%~dpd (above) ends WITH a
rem trailing backslash, %%~fd (below) produces TARGET_DIR WITHOUT one. Skip this and
rem the guard silently stops guarding -- it would let a build overwrite the directory
rem a live instance is running from, with no error at all.
rem
rem Strip exactly ONE character: %%~dpd always appends the separator.
rem
rem NOT `if "%V:~-1%"=="\" set "V=%V:~0,-1%"`: the substring expands while cmd is
rem still parsing the line, and with V undefined the malformed quote/backslash
rem sequence aborts the whole script ("The syntax of the command is incorrect.",
rem rc=255). Undefined is exactly the "no instance running" state, so that form
rem kills the very build it exists to protect.
rem
rem NOT `for %%d in ("%V%") do set "V=%%~fd"` either: MEASURED, %%~fd keeps the
rem trailing backslash, so the strip silently does nothing (guard neutered).
if defined RUNNING_DIR set "RUNNING_DIR=%RUNNING_DIR:~0,-1%"
set "TARGET_DIR="
for %%d in ("%CD%\%RELEASE_DIR%") do set "TARGET_DIR=%%~fd"
if defined RUNNING_DIR if /i "%RUNNING_DIR%"=="%TARGET_DIR%" (
  echo [ERROR] A %APPNAME% instance is running FROM %RELEASE_DIR%.
  echo [ERROR] Exit it from the tray before building that directory.
  if not defined NOPAUSE pause
  exit /b 1
)
if defined RUNNING_DIR echo [INFO] %APPNAME% running from "%RUNNING_DIR%" - not the target dir, build continues.

rem release-layout relaxed: remove the existing same-version dir NOW (after the guard) so the
rem assembly below starts from zero. A live instance would have been refused above;
rem any other lock makes rmdir fail loudly right here instead of silently reusing.
if exist "%RELEASE_DIR%" (
  echo [INFO] removing %RELEASE_DIR% - rebuild from scratch ...
  rmdir /s /q "%RELEASE_DIR%"
)
if exist "%RELEASE_DIR%" (
  echo [ERROR] could not remove %RELEASE_DIR% - it is locked, possibly by a live instance.
  if not defined NOPAUSE pause
  exit /b 1
)

echo [GATE] py_compile src\main.py + src\tunnel_manager.py + src\icons.py + src\app_params.py + src\template ...
"%PY%" -m py_compile src\main.py src\tunnel_manager.py src\icons.py src\app_params.py src\template\appconfig\appconfig.py src\template\autostart\autostart.py src\template\config_kit\config_kit.py src\template\i18n\i18n.py src\template\icons\icons.py src\template\tunnel_kit\tunnel_kit.py src\template\tunnel_ui\tunnel_ui.py src\template\update_helper\update_helper.py src\template\paths\paths.py src\template\log_kit\log_kit.py src\template\tray_kit\tray_kit.py
if errorlevel 1 (
  echo [ERROR] compile gate failed.
  if not defined NOPAUSE pause
  exit /b 1
)

rem i18n gate (bilingual-i18n): the locales must answer the core keys in BOTH languages.
echo [GATE] i18n key coverage ...
"%PY%" -c "import json,sys; zh=json.load(open(r'locales/zh.json',encoding='utf-8')); en=json.load(open(r'locales/en.json',encoding='utf-8')); keys=['menu_quit','menu_autostart','menu_language','menu_start_all','menu_stop_all','menu_open_logs','menu_ocx_start','status_tunnels_down','notify_interval_set']; miss=[k for k in keys if not zh.get(k) or not en.get(k)]; print('i18n core keys:',len(keys),'missing:',miss); sys.exit(1 if miss else 0)"
if errorlevel 1 (
  echo [ERROR] i18n gate failed: zh/en core keys missing.
  if not defined NOPAUSE pause
  exit /b 1
)

rem lang-audit gate: no user-visible Chinese literal may bypass the zh table.
rem Redirect the data root so the audit's module import never touches the developer's
rem live %LOCALAPPDATA% config/log.
echo [GATE] lang-audit ...
set "OPENCODEX_HELPER_DATA_DIR=%CD%\build\lang-audit-data"
"%PY%" src\main.py --lang-audit
set "AUDIT_RC=%errorlevel%"
set "OPENCODEX_HELPER_DATA_DIR="
if exist "build\lang-audit-data" rmdir /s /q "build\lang-audit-data" >nul 2>nul
if not "%AUDIT_RC%"=="0" (
  echo [ERROR] lang-audit failed: Chinese literals outside the zh table - see list above.
  if not defined NOPAUSE pause
  exit /b 1
)

rem tests/ suite (build-gate 1.5): update-chain regression, fully stubbed. Each test pins
rem its own <APP>_DATA_DIR before importing main, and takes no mutex / writes no registry.
rem
rem harness pin (2026-09-19): pinning inside each test file is a DISCIPLINE, and
rem a new test file that forgets it writes the developer's live %LOCALAPPDATA% root while
rem the build still goes green (that is how the unpinned roots were found). Pin the whole
rem suite once here so that class of accident is not possible; the per-file pins stay,
rem because a test run outside build.bat must still be isolated. Belt and braces - this
rem does not replace them.
rem ---------------------------------------------------------------------------
rem (temp-leak-regression half retired with conformance_check.py: the submodule
rem borrow now pins the shared modules, so the copy-drift/leak audit machine is gone.)
rem ---------------------------------------------------------------------------
set "OPENCODEX_HELPER_DATA_DIR=%CD%\build\test-data"
set "DIY_TOOL_NO_DIALOG=1"
echo [TEST] tests suite ...
rem Run temp-gate self-check first so its probe directory is cleaned before saving the baseline.
"%PY%" tests\temp_gate_selfcheck.py
if errorlevel 1 (
  echo [ERROR] gate self-check failed.
  if not defined NOPAUSE pause
  exit /b 1
)
rem Temp-dir leak check (temp_kit): verify %TEMP%\<APP_ID>\ gains 0 new entries during tests.
rem Always run the check even if a test fails so leaks are never masked.
"%PY%" tests\temp_gate.py --save
if errorlevel 1 (
  echo [ERROR] temp baseline failed.
  if not defined NOPAUSE pause
  exit /b 1
)
set "TESTFAIL=0"
for %%t in (tests\test_*.py) do (
  "%PY%" "%%t"
  if errorlevel 1 (
    echo [ERROR] test failed: %%t
    set "TESTFAIL=1"
  )
)
"%PY%" tests\temp_gate.py
if errorlevel 1 (
  echo [ERROR] temp-dir leak: %TEMP%\%APPNAME%\ gained NEW entries during the tests.
  set "TESTFAIL=1"
)
if not "%TESTFAIL%"=="0" (
  if not defined NOPAUSE pause
  exit /b 1
)
set "OPENCODEX_HELPER_DATA_DIR="
if exist "%CD%\build\test-data" rmdir /s /q "%CD%\build\test-data"

rem sync_check gate: the template repo only exists on dev machines (CI checks
rem out a single repo) - skipped there like nosmoke, local builds keep it ON.
if not exist "..\my-diy-tool-template\sync_check.py" goto :sync_skip
echo [GATE] template sync check ...
"%PY%" ..\my-diy-tool-template\sync_check.py --roots opencodex-helper
if errorlevel 1 goto :sync_fail
goto :sync_done
:sync_skip
echo [SKIP] template sync check: my-diy-tool-template not present (CI single-repo checkout)
goto :sync_done
:sync_fail
echo [ERROR] template drift detected. See my-diy-tool-template/sync_check.py output above.
if not defined NOPAUSE pause
exit /b 1
:sync_done

echo [BUILD] icon ...
"%PY%" src\icons.py
if errorlevel 1 (
  echo [ERROR] icon generation failed.
  if not defined NOPAUSE pause
  exit /b 1
)

echo [TEST] local OTA acceptance (template ota_test) ...
"%PY%" src\template\ota_test\run_local_ota_test.py --app-id %APPNAME%
if errorlevel 1 (
  echo [ERROR] local OTA acceptance test failed - package-root resolution, replacement,
  echo         backup rotation or cleanup broke. See the test output above.
  if not defined NOPAUSE pause
  exit /b 1
)

echo [BUILD] version metadata (PE FileVersion/ProductVersion) ...
if not exist build mkdir build
"%PY%" src\template\build_release\version_file.py "%VERSION_INFO%" %VERSION% %APPNAME% KenneLu
if errorlevel 1 (
  echo [ERROR] version metadata generation failed.
  if not defined NOPAUSE pause
  exit /b 1
)

echo [BUILD] PyInstaller onedir noconsole ...
"%PY%" -m PyInstaller --noconfirm --clean --onedir --noconsole ^
  --name %APPNAME% ^
  --paths src ^
  --version-file "%VERSION_INFO%" ^
  --icon "%~dp0%APPNAME%-taskbar.ico" ^
  --distpath build\dist_tmp ^
  --workpath build\work ^
  --specpath build ^
  src\main.py ^
  --add-data "%~dp0%APPNAME%.ico;." ^
  --add-data "%~dp0%APPNAME%-taskbar.ico;." ^
  --add-data "%~dp0resources;resources" ^
  --add-data "%~dp0bin\plink.exe;bin" ^
  --add-data "%~dp0locales;locales" ^
  --collect-all psutil ^
  --collect-all tkinter ^
  --hidden-import tunnel_manager ^
  --hidden-import template.tunnel_kit ^
  --hidden-import template.tunnel_ui ^
  --hidden-import pystray ^
  --hidden-import PIL.ImageDraw
if errorlevel 1 (
  echo [ERROR] PyInstaller failed.
  if not defined NOPAUSE pause
  exit /b 1
)

echo [PACK] assembling %RELEASE_DIR% ...
if not exist "%RELEASE_DIR%" mkdir "%RELEASE_DIR%"
%SystemRoot%\System32\Robocopy.exe "build\dist_tmp\%APPNAME%" "%RELEASE_DIR%" /E /R:1 /W:1 /NFL /NDL /NP >nul
if errorlevel 8 (
  echo [ERROR] package copy failed.
  if not defined NOPAUSE pause
  exit /b 1
)
rmdir /s /q "build\dist_tmp" 2>nul

copy /y config.json "%RELEASE_DIR%\config.json" >nul 2>nul
if exist README.md copy /y README.md "%RELEASE_DIR%" >nul
if exist README.zh-CN.md copy /y README.zh-CN.md "%RELEASE_DIR%" >nul
if exist CHANGELOG.md copy /y CHANGELOG.md "%RELEASE_DIR%" >nul
if exist LICENSE copy /y LICENSE "%RELEASE_DIR%" >nul

rem Deliverable checks: exe + runtime - guards against a silently empty package.
if not exist "%FROZEN_EXE%" (
  echo [ERROR] %APPNAME%.exe missing from the release.
  if not defined NOPAUSE pause
  exit /b 1
)
if not exist "%RELEASE_DIR%\_internal\base_library.zip" (
  echo [ERROR] _internal has no runtime - the package is incomplete.
  if not defined NOPAUSE pause
  exit /b 1
)
rem Tk runtime build-gate: the quit/confirm dialogs need it.
rem Without these the package stays silent until the FIRST dialog - i.e. until the user
rem clicks Quit. Evidence: opencodex-helper 1.2.2 log 2026-09-19 17:00:51, init.tcl not found.
rem exe + base_library alone keep every gate green, which is how this gap survived.
if not exist "%RELEASE_DIR%\_internal\_tkinter.pyd" (
  echo [ERROR] Tk runtime missing: _internal\_tkinter.pyd - the extension module itself.
  if not defined NOPAUSE pause
  exit /b 1
)
if not exist "%RELEASE_DIR%\_internal\tcl86t.dll" (
  echo [ERROR] Tk runtime missing: _internal\tcl86t.dll - the DLL that _tkinter links against.
  if not defined NOPAUSE pause
  exit /b 1
)
if not exist "%RELEASE_DIR%\_internal\_tcl_data" (
  echo [ERROR] Tk runtime missing: _internal\_tcl_data - init.tcl lives in here - the first dialog would die.
  if not defined NOPAUSE pause
  exit /b 1
)
if not exist "%RELEASE_DIR%\_internal\%APPNAME%-taskbar.ico" (
  echo [ERROR] taskbar icon asset missing from the release.
  if not defined NOPAUSE pause
  exit /b 1
)

set "PYTHONUTF8=1"
if defined NOSMOKE goto :smoke_skip
rem Instance isolation: the smoke run must not read or rewrite the
rem developer's live AppData config/log - DUAL PIN (both env vars) so the config
rem file is pinned too, not just the data root. Both point into a throwaway dir
rem inside the release folder, removed right after the smoke.
set "OPENCODEX_HELPER_DATA_DIR=%RELEASE_DIR%\smoke-data"
rem Pin the config to a throwaway COPY so the smoke never rewrites the shipped one.
if not exist "%RELEASE_DIR%\smoke-data" mkdir "%RELEASE_DIR%\smoke-data"
copy /y "%RELEASE_DIR%\config.json" "%RELEASE_DIR%\smoke-data\config.json" >nul
set "OPENCODEX_HELPER_CONFIG=%RELEASE_DIR%\smoke-data\config.json"
echo [TEST] frozen smoke ...
"%FROZEN_EXE%" --smoke
if errorlevel 1 goto :smoke_fail
set "OPENCODEX_HELPER_DATA_DIR="
set "OPENCODEX_HELPER_CONFIG="
type "%RELEASE_DIR%\smoke.log" 2>nul
if exist "%RELEASE_DIR%\smoke.log" del /q "%RELEASE_DIR%\smoke.log"
if exist "%RELEASE_DIR%\log" rmdir /s /q "%RELEASE_DIR%\log"
if exist "%RELEASE_DIR%\smoke-data" rmdir /s /q "%RELEASE_DIR%\smoke-data"
goto :smoke_done
:smoke_skip
echo [SKIP] frozen smoke: nosmoke set - CI has no local opencodex service env
goto :smoke_done
:smoke_fail
echo [ERROR] smoke test failed. See %RELEASE_DIR%\smoke-data
set "OPENCODEX_HELPER_DATA_DIR="
set "OPENCODEX_HELPER_CONFIG="
rem Report BEFORE cleaning (no-delete-before-report): the failure evidence must reach the build
rem output first. The success path above already does report-then-clean; what
rem this path was missing is the REPORT step, not the cleanup. Ordering the
rem cleanup earlier would delete the evidence before anyone could read it.
type "%RELEASE_DIR%\smoke.log" 2>nul
if exist "%RELEASE_DIR%\smoke.log" del /q "%RELEASE_DIR%\smoke.log"
if exist "%RELEASE_DIR%\log" rmdir /s /q "%RELEASE_DIR%\log"
if exist "%RELEASE_DIR%\smoke-data" rmdir /s /q "%RELEASE_DIR%\smoke-data"
if not defined NOPAUSE pause
exit /b 1
:smoke_done

echo.
echo [DONE] release: %FROZEN_EXE%
set "DIY_TOOL_NO_DIALOG="
if defined RUN_AFTER start "" "%FROZEN_EXE%"
if not defined NOPAUSE pause
exit /b 0
