-- Select sunset_resort (or a local test schema) before running.
-- Preserve existing booking references, payment states and tracking states.
SET @tracking_sql = IF(
  EXISTS (SELECT 1 FROM information_schema.COLUMNS
          WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'orders' AND COLUMN_NAME = 'status'),
  'SELECT ''orders.status already exists'' AS result',
  'ALTER TABLE orders ADD COLUMN status ENUM(''Processing'', ''Dispatched'', ''Delivered'') NOT NULL DEFAULT ''Processing'''
);
PREPARE tracking_statement FROM @tracking_sql;
EXECUTE tracking_statement;
DEALLOCATE PREPARE tracking_statement;
