-- Sao luu nhat ky giao dich, chay moi 15 phut. Nho no moi khoi phuc duoc ve tung thoi diem (STOPAT).
-- Bien sqlcmd: DB, FILE
SET NOCOUNT ON;
BACKUP LOG [$(DB)] TO DISK = N'$(FILE)'
    WITH INIT, CHECKSUM, STATS = 10, NAME = N'$(DB) LOG';
RESTORE VERIFYONLY FROM DISK = N'$(FILE)' WITH CHECKSUM;
