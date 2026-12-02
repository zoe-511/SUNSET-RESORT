-- Select sunset_resort (or a local test schema) before executing.
-- This script preserves any existing promotions and booking totals.
CREATE TABLE IF NOT EXISTS coupons (
  code VARCHAR(32) PRIMARY KEY,
  percent_off TINYINT UNSIGNED NOT NULL CHECK (percent_off BETWEEN 1 AND 100),
  featured BOOLEAN NOT NULL DEFAULT FALSE,
  active BOOLEAN NOT NULL DEFAULT TRUE
) ENGINE=InnoDB;

SET @promotion_sql = IF(
  EXISTS (SELECT 1 FROM information_schema.COLUMNS
          WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'coupons' AND COLUMN_NAME = 'active'),
  'SELECT ''coupons.active already exists'' AS result',
  'ALTER TABLE coupons ADD COLUMN active BOOLEAN NOT NULL DEFAULT TRUE'
);
PREPARE promotion_statement FROM @promotion_sql;
EXECUTE promotion_statement;
DEALLOCATE PREPARE promotion_statement;

SET @promotion_sql = IF(
  EXISTS (SELECT 1 FROM information_schema.COLUMNS
          WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'coupons' AND COLUMN_NAME = 'featured'),
  'SELECT ''coupons.featured already exists'' AS result',
  'ALTER TABLE coupons ADD COLUMN featured BOOLEAN NOT NULL DEFAULT FALSE'
);
PREPARE promotion_statement FROM @promotion_sql;
EXECUTE promotion_statement;
DEALLOCATE PREPARE promotion_statement;

SET @promotion_sql = IF(
  EXISTS (SELECT 1 FROM information_schema.COLUMNS
          WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'orders' AND COLUMN_NAME = 'discount_amount'),
  'SELECT ''orders.discount_amount already exists'' AS result',
  'ALTER TABLE orders ADD COLUMN discount_amount DECIMAL(12,2) UNSIGNED NOT NULL DEFAULT 0'
);
PREPARE promotion_statement FROM @promotion_sql;
EXECUTE promotion_statement;
DEALLOCATE PREPARE promotion_statement;

SET @promotion_sql = IF(
  EXISTS (SELECT 1 FROM information_schema.COLUMNS
          WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'orders' AND COLUMN_NAME = 'coupon_code'),
  'SELECT ''orders.coupon_code already exists'' AS result',
  'ALTER TABLE orders ADD COLUMN coupon_code VARCHAR(32) NULL'
);
PREPARE promotion_statement FROM @promotion_sql;
EXECUTE promotion_statement;
DEALLOCATE PREPARE promotion_statement;
