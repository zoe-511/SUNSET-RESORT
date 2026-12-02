-- Select the target schema in Workbench before running this script.
-- Each statement adds a column only when it is missing.
SET @inventory_sql = IF(
  EXISTS (SELECT 1 FROM information_schema.COLUMNS
          WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'users' AND COLUMN_NAME = 'is_staff'),
  'SELECT ''users.is_staff already exists'' AS result',
  'ALTER TABLE users ADD COLUMN is_staff BOOLEAN NOT NULL DEFAULT FALSE'
);
PREPARE inventory_statement FROM @inventory_sql;
EXECUTE inventory_statement;
DEALLOCATE PREPARE inventory_statement;

SET @inventory_sql = IF(
  EXISTS (SELECT 1 FROM information_schema.COLUMNS
          WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'products' AND COLUMN_NAME = 'archived'),
  'SELECT ''products.archived already exists'' AS result',
  'ALTER TABLE products ADD COLUMN archived BOOLEAN NOT NULL DEFAULT FALSE'
);
PREPARE inventory_statement FROM @inventory_sql;
EXECUTE inventory_statement;
DEALLOCATE PREPARE inventory_statement;
