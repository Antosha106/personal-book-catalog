-- Запускать через update.bat в одной транзакции после остановки старой версии.
LOCK TABLE public.app_sessions IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
 IF obj_description('public.library_entries'::regclass, 'pg_class')
    IS DISTINCT FROM 'book_catalog/0.4.0' THEN
   RAISE EXCEPTION 'Unexpected schema';
 END IF;
END $$;
DELETE FROM public.app_sessions;
ALTER TABLE public.app_sessions ALTER COLUMN expires_at SET DEFAULT (clock_timestamp() + interval '60 seconds');

CREATE FUNCTION guard_session() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
 -- Два входа одного читателя проверяются по очереди.
 PERFORM pg_advisory_xact_lock(501, NEW.user_id);
 DELETE FROM public.app_sessions
 WHERE user_id = NEW.user_id AND expires_at <= clock_timestamp();
 IF EXISTS (SELECT FROM public.app_sessions WHERE user_id = NEW.user_id) THEN
   RAISE EXCEPTION 'session_active' USING ERRCODE = 'P0501';
 END IF;
 NEW.expires_at := clock_timestamp() + interval '60 seconds';
 RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION guard_session() FROM PUBLIC;
CREATE TRIGGER single_session BEFORE INSERT ON app_sessions
 FOR EACH ROW EXECUTE FUNCTION guard_session();

CREATE FUNCTION renew_session(p_hash bytea) RETURNS boolean
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
 UPDATE public.app_sessions SET expires_at = clock_timestamp() + interval '60 seconds'
 WHERE fingerprint = p_hash AND expires_at > clock_timestamp();
 RETURN FOUND;
END $$;
REVOKE ALL ON FUNCTION renew_session(bytea) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION renew_session(bytea) TO book_auth;
COMMENT ON TABLE library_entries IS 'book_catalog/0.5.0';
