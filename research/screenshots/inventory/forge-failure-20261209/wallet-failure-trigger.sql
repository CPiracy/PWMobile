CREATE TRIGGER forge121_fail_silver_write
BEFORE UPDATE OF balance ON global_wallet
WHEN OLD.character_id = 1 AND OLD.currency_type = 0
  AND OLD.balance = 100 AND NEW.balance = 50
BEGIN
  SELECT RAISE(ABORT, 'forge121 controlled wallet write failure');
END;
