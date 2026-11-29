BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
ALTER TABLE public.score_results ADD COLUMN IF NOT EXISTS scoring_protocol varchar(16) NOT NULL DEFAULT 'legacy';
ALTER TABLE public.score_results ADD COLUMN IF NOT EXISTS session_record json;
COMMIT;
