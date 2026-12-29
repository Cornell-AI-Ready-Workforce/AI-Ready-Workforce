-- Gives each active follow-latest assignment the title of its current copy. See assignment-names.md.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '60s';

DO $$
DECLARE
    tenant text;
    item record;
    names integer := 0;
    titles integer := 0;
    rows text := '';
    -- The digest of the expected list, as assignment-names-read.sql prints it.
    approved constant text := 'cb64de142f69e3b0c909177056ce490e';
BEGIN
    -- Forced row level security shows one tenant at a time.
    FOR tenant IN SELECT id FROM public.organizations ORDER BY id LOOP
        PERFORM set_config('app.current_tenant_id', tenant, true);
        -- The assigned copy keeps the library title of its version, so no library row is read.
        FOR item IN
            SELECT a.id, a.run_id, a.scenario_name AS saved, c.title AS current, r.title = a.scenario_name AS title_follows
            FROM public.scenario_assignments AS a
            JOIN public.task_families AS f ON f.tenant_id = a.tenant_id AND f.id = a.task_family_id
            JOIN public.case_specs AS c ON c.tenant_id = f.tenant_id AND c.id = f.case_id
            JOIN public.assessment_runs AS r ON r.tenant_id = a.tenant_id AND r.id = a.run_id
            WHERE a.tenant_id = tenant AND a.mode = 'follow_latest' AND a.removed_at IS NULL
                AND a.scenario_name <> c.title
            ORDER BY a.id
            -- An employee upload holds the run and then takes KEY SHARE on the assignment. FOR UPDATE would deadlock.
            FOR NO KEY UPDATE OF a, r
        LOOP
            RAISE NOTICE 'assignment-names: tenant % assignment % run % name "%" -> "%"; run title %',
                tenant, item.id, item.run_id, item.saved, item.current,
                CASE WHEN item.title_follows THEN 'changes' ELSE 'stays' END;
            IF item.title_follows THEN
                UPDATE public.assessment_runs SET title = item.current WHERE tenant_id = tenant AND id = item.run_id;
            END IF;
            UPDATE public.scenario_assignments SET scenario_name = item.current WHERE tenant_id = tenant AND id = item.id;
            -- %L quotes each name, so two different lists never give the same text.
            rows := rows || format('%s|%s|%s|%L|%L|%s;', tenant, item.id, item.run_id, item.saved, item.current,
                item.title_follows);
            names := names + 1;
            titles := titles + item.title_follows::integer;
        END LOOP;
    END LOOP;
    IF names > 0 AND md5(rows) <> approved THEN
        RAISE EXCEPTION 'assignment-names: the rows differ from the approved list; nothing changed';
    END IF;
    RAISE NOTICE 'assignment-names: % names, % run titles', names, titles;
END $$;
COMMIT;
