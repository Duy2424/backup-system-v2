-- Cap quyen toi thieu cho NT AUTHORITY\SYSTEM, tai khoan chay cac Scheduled Task sao luu SQL.
-- Khong cho sysadmin. SYSTEM chi sao luu duoc CSDL $(DB), doc lich su sao luu trong msdb va chay RESTORE VERIFYONLY.
-- Theo tai lieu SQL Server, RESTORE VERIFYONLY can quyen CREATE DATABASE. Bien sqlcmd: DB. Chay trong cmd, vi
-- PowerShell bo mat dau nhay nen ten co khoang trang bi bao "Invalid argument". Vi du:
--   sqlcmd -S localhost\SQLEXPRESS -E -C -b -i scripts\sql\grant_system.sql -v DB="ShopDB"
SET NOCOUNT ON;
IF SUSER_ID(N'NT AUTHORITY\SYSTEM') IS NULL
    CREATE LOGIN [NT AUTHORITY\SYSTEM] FROM WINDOWS;
GRANT CREATE ANY DATABASE TO [NT AUTHORITY\SYSTEM];
GO
USE [$(DB)];
IF USER_ID(N'NT AUTHORITY\SYSTEM') IS NULL
    CREATE USER [NT AUTHORITY\SYSTEM] FOR LOGIN [NT AUTHORITY\SYSTEM];
ALTER ROLE db_backupoperator ADD MEMBER [NT AUTHORITY\SYSTEM];
GO
USE msdb;
IF USER_ID(N'NT AUTHORITY\SYSTEM') IS NULL
    CREATE USER [NT AUTHORITY\SYSTEM] FOR LOGIN [NT AUTHORITY\SYSTEM];
ALTER ROLE db_datareader ADD MEMBER [NT AUTHORITY\SYSTEM];
GO
PRINT N'Da cap quyen sao luu $(DB) cho NT AUTHORITY\SYSTEM';
