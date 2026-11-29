-- Hot JSON columns: 20261104_0001_hot_json_columns, the retry for step 2 only. The order is in hot-json-columns.sql.
-- One statement outside a transaction: drops the index that a failed hot-json-columns-index.sql
-- left INVALID, under SHARE UPDATE EXCLUSIVE.
DROP INDEX CONCURRENTLY IF EXISTS public.ix_sessions_tenant_instrument_case;
