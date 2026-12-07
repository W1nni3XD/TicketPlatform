@echo off
REM 05_backup_restore.cmd — резервное копирование и проверка восстановления (Windows)
REM Пути к утилитам PostgreSQL измените под свою установку.
set PGBIN=D:\PostgreSQL\bin
set PGUSER=postgres
set DB=ticketplatform
set BACKUP=%~dp0ticketplatform_backup.dump

REM 1. Резервная копия в сжатом формате (запросит пароль)
"%PGBIN%\pg_dump.exe" -h localhost -U %PGUSER% -Fc -d %DB% -f "%BACKUP%"

REM 2. Проверочная база и восстановление из копии
"%PGBIN%\createdb.exe" -h localhost -U %PGUSER% %DB%_restore
"%PGBIN%\pg_restore.exe" -h localhost -U %PGUSER% -d %DB%_restore "%BACKUP%"

REM 3. Сравнение: число строк в таблицах должно совпасть с исходной базой
"%PGBIN%\psql.exe" -h localhost -U %PGUSER% -d %DB%_restore -c "SELECT relname, n_live_tup FROM pg_stat_user_tables ORDER BY relname;"
pause
