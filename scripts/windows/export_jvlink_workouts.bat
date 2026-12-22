@echo off
setlocal
if "%~1"=="" (
  echo Usage: export_jvlink_workouts.bat YYYYMMDD [jra_week_data.json]
  exit /b 2
)
set TARGET_DATE=%~1
set SOURCE_FILE=%~2
if "%SOURCE_FILE%"=="" set SOURCE_FILE=jra_week_data.json
python -m pip install -r scripts\windows\requirements-jvlink.txt
if errorlevel 1 exit /b 1
python scripts\windows\jvlink_workout_export.py --source "%SOURCE_FILE%" --target-date "%TARGET_DATE%" --output data\jra_workout_observations.json
if errorlevel 1 exit /b 1
python scripts\jra_workout_scoring.py --input data\jra_workout_observations.json --target-date "%TARGET_DATE%" --output data\jra_workouts.json
if errorlevel 1 exit /b 1
echo Workout data exported to data\jra_workout_observations.json and data\jra_workouts.json
