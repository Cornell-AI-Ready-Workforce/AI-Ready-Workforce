-- L281: Re-price provider-reported $0 text calls since 6 October 2026 at list price.
-- Run after the L281 build is live; the old build keeps writing $0 rows until then.
-- Literal USD/token rates: installed litellm 1.105.0 model_cost, canonical IDs
-- from MODEL_ID_ALIASES. Live provenance: litellm-1.105.0.
-- Gemini completion_tokens already includes reasoning tokens; do not add them.
-- Transcription/audio calls become unpriced: their input price basis differs.
-- Cache reads use the retained response's usage.prompt_tokens_details.cached_tokens.
-- Purged/unparseable bodies and invalid cache counts become unpriced because
-- their cache split is unknown. Tool fees are not reconstructed.
-- Run as the table owner with no pilot sessions active: NO FORCE takes an
-- ACCESS EXCLUSIVE lock. FORCE RLS is restored within this single transaction.
-- A rerun selects/updates zero rows; any failure rolls back all changes.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';
-- The migration owner has NOBYPASSRLS; lift FORCE only inside this transaction.
ALTER TABLE public.llm_call_records NO FORCE ROW LEVEL SECURITY;

CREATE TEMP TABLE usage_backfill_prices (
    alias TEXT PRIMARY KEY,
    canonical_id TEXT NOT NULL,
    input_price NUMERIC NOT NULL,
    output_price NUMERIC NOT NULL,
    cache_read_price NUMERIC NOT NULL,
    input_price_above_200k NUMERIC NOT NULL,
    output_price_above_200k NUMERIC NOT NULL,
    cache_read_price_above_200k NUMERIC NOT NULL
) ON COMMIT DROP;

INSERT INTO usage_backfill_prices VALUES
    ('nto.gemini-3.1-flash-lite', 'gemini/gemini-3.1-flash-lite',
     0.00000025, 0.0000015, 0.000000025, 0.00000025, 0.0000015, 0.000000025),
    ('nto.gemini-3.7-flash', 'gemini/gemini-3.7-flash',
     0.00000075, 0.00000375, 0.000000075, 0.00000075, 0.00000375, 0.000000075),
    ('nto.gemini-3.8-flash', 'gemini/gemini-3.8-flash',
     0.00000075, 0.00000375, 0.000000075, 0.00000075, 0.00000375, 0.000000075);

CREATE TEMP TABLE usage_backfill_targets ON COMMIT DROP AS
SELECT r.id, p.canonical_id, cache.cached_tokens,
       ((r.prompt_tokens - cache.cached_tokens) * CASE WHEN r.prompt_tokens > 200000
            THEN p.input_price_above_200k ELSE p.input_price END
        + cache.cached_tokens * CASE WHEN r.prompt_tokens > 200000
            THEN p.cache_read_price_above_200k ELSE p.cache_read_price END
        + r.completion_tokens * CASE WHEN r.prompt_tokens > 200000
            THEN p.output_price_above_200k ELSE p.output_price END)::NUMERIC(20, 10) AS cost_usd
FROM public.llm_call_records r
JOIN usage_backfill_prices p ON r.priced_model_id = p.alias
CROSS JOIN LATERAL (
    SELECT CASE WHEN pg_input_is_valid(r.raw_response_body, 'jsonb')
        THEN r.raw_response_body::jsonb END AS response
) body
CROSS JOIN LATERAL (
    SELECT coalesce(body.response #>> '{usage,prompt_tokens_details,cached_tokens}', '0') AS token_text
) usage
CROSS JOIN LATERAL (
    SELECT CASE WHEN pg_input_is_valid(usage.token_text, 'integer')
        THEN usage.token_text::integer END AS cached_tokens
) cache
WHERE r.cost_source = 'provider_reported'
  AND r.cost_usd = 0
  AND r.created_at >= TIMESTAMPTZ '2026-10-06 00:00:00+00'
  AND r.prompt_tokens IS NOT NULL
  AND r.completion_tokens IS NOT NULL
  AND r.raw_body_purged_at IS NULL
  AND body.response IS NOT NULL
  AND cache.cached_tokens BETWEEN 0 AND r.prompt_tokens
  AND r.purpose NOT IN ('workspace_dictation', 'oral_response_transcription')
  AND NOT jsonb_path_exists(
      r.request_params::jsonb,
      '$.** ? (@.type == "input_audio" || @.type == "audio_url")'
  )
FOR UPDATE OF r;

UPDATE public.llm_call_records r
SET cost_usd = t.cost_usd,
    cost_source = 'litellm_calculated',
    priced_model_id = t.canonical_id,
    pricing_catalog_version = 'litellm-1.105.0'
FROM usage_backfill_targets t
WHERE r.id = t.id AND r.cost_source = 'provider_reported' AND r.cost_usd = 0;

CREATE TEMP TABLE usage_backfill_unpriced_targets ON COMMIT DROP AS
SELECT r.id, r.priced_model_id
FROM public.llm_call_records r
WHERE r.cost_source = 'provider_reported'
  AND r.cost_usd = 0
  AND r.created_at >= TIMESTAMPTZ '2026-10-06 00:00:00+00'
FOR UPDATE OF r;

UPDATE public.llm_call_records r
SET cost_usd = NULL,
    cost_source = 'unpriced',
    pricing_catalog_version = 'litellm-1.105.0'
FROM usage_backfill_unpriced_targets t
WHERE r.id = t.id AND r.cost_source = 'provider_reported' AND r.cost_usd = 0;

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM usage_backfill_targets t
        LEFT JOIN public.llm_call_records r ON r.id = t.id
        WHERE r.cost_usd IS DISTINCT FROM t.cost_usd
           OR r.cost_source IS DISTINCT FROM 'litellm_calculated'
           OR r.priced_model_id IS DISTINCT FROM t.canonical_id
           OR r.pricing_catalog_version IS DISTINCT FROM 'litellm-1.105.0'
           OR r.created_at < TIMESTAMPTZ '2026-10-06 00:00:00+00'
    ) OR EXISTS (
        SELECT 1 FROM usage_backfill_unpriced_targets t
        LEFT JOIN public.llm_call_records r ON r.id = t.id
        WHERE r.cost_usd IS NOT NULL
           OR r.cost_source IS DISTINCT FROM 'unpriced'
           OR r.priced_model_id IS DISTINCT FROM t.priced_model_id
           OR r.pricing_catalog_version IS DISTINCT FROM 'litellm-1.105.0'
           OR r.created_at < TIMESTAMPTZ '2026-10-06 00:00:00+00'
    ) OR EXISTS (
        SELECT 1 FROM public.llm_call_records r
        WHERE r.cost_source = 'provider_reported' AND r.cost_usd = 0
          AND r.created_at >= TIMESTAMPTZ '2026-10-06 00:00:00+00'
    ) THEN
        RAISE EXCEPTION 'usage zero-reported backfill failed its accounting guard';
    END IF;
END
$$;
ALTER TABLE public.llm_call_records FORCE ROW LEVEL SECURITY;
COMMIT;
