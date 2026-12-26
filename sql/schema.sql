-- Выполняется при установке БД.
SET LOCAL search_path = public, pg_catalog;
DO $$
BEGIN
 IF current_database() <> 'book_catalog' THEN
   RAISE EXCEPTION 'Choose database book_catalog';
 END IF;
END $$;
REVOKE ALL ON DATABASE book_catalog FROM PUBLIC;
GRANT CONNECT ON DATABASE book_catalog TO book_auth,book_app;
CREATE TABLE users (
 id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY, name TEXT NOT NULL CHECK(char_length(name) BETWEEN 2 AND 48), login TEXT NOT NULL UNIQUE,
 password_hash TEXT NOT NULL CHECK(password_hash LIKE '$argon2id$%'),
 last_login_at TIMESTAMPTZ,
 registered_on DATE NOT NULL DEFAULT CURRENT_DATE
);
CREATE TABLE genres (
 id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
 name TEXT NOT NULL UNIQUE
);
CREATE TABLE reading_statuses (
 id INTEGER GENERATED ALWAYS AS IDENTITY (START WITH 4) PRIMARY KEY,
 name TEXT NOT NULL UNIQUE,
 CONSTRAINT completed_status_id CHECK ((id=3)=(name='Прочитано'))
);
CREATE TABLE authors (
 id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY, author_key TEXT UNIQUE, name TEXT NOT NULL,
 birth_date TEXT, death_date TEXT, bio TEXT
);
CREATE TABLE books (
 id INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY, work_key TEXT UNIQUE NOT NULL CHECK(work_key ~ '^OL[0-9]{1,14}W$'),
 title TEXT NOT NULL, author_id INTEGER REFERENCES authors(id), genre_id INTEGER REFERENCES genres(id),
 year INTEGER, pages INTEGER CHECK(pages>0), description TEXT, cover_id BIGINT CHECK(cover_id>0),
 external_rating DOUBLE PRECISION CHECK(external_rating BETWEEN 1 AND 5),
 external_votes INTEGER CHECK(external_votes>0)
);
CREATE TABLE library_entries (
 user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, book_id INTEGER NOT NULL REFERENCES books(id),
 status_id INTEGER NOT NULL REFERENCES reading_statuses(id),
 rating INTEGER CHECK(rating BETWEEN 1 AND 5),
 review TEXT NOT NULL DEFAULT '' CHECK(length(review)<=5000),
 added_on DATE NOT NULL DEFAULT CURRENT_DATE, finished_on DATE,
 updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(user_id,book_id),
 CHECK ((status_id=3)=(finished_on IS NOT NULL)),
 CHECK (finished_on BETWEEN DATE '1900-01-01' AND CURRENT_DATE)
);
COMMENT ON TABLE library_entries IS 'book_catalog/0.5.1';
CREATE INDEX reading_period ON library_entries(user_id,status_id,finished_on);
CREATE INDEX author_books ON books(author_id);
CREATE INDEX genre_books ON books(genre_id);
INSERT INTO reading_statuses(id,name) OVERRIDING SYSTEM VALUE
 VALUES (1,'Хочу прочитать'),(2,'Читаю'),(3,'Прочитано');
INSERT INTO genres(name) VALUES ('Роман'),('Антиутопия'),('Фантастика'),('Рассказ'),('Повесть'),
 ('Фэнтези'),('Детектив'),('Поэзия'),('Драма'),('Приключения'),('Триллер'),('Ужасы'),
 ('Биография'),('История'),('Научная литература'),('Научно-популярная литература'),
 ('Детская литература'),('Публицистика'),('Философия'),('Учебная литература');

CREATE FUNCTION touch_entry() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 NEW.updated_at := CURRENT_TIMESTAMP;
 RETURN NEW;
END $$;
CREATE TRIGGER entry_update BEFORE UPDATE ON library_entries
 FOR EACH ROW EXECUTE FUNCTION touch_entry();

CREATE PROCEDURE add_entry(p_user int, p_book int, p_status text, p_rating int, p_review text, p_finished date)
LANGUAGE sql AS $$
 INSERT INTO library_entries(user_id,book_id,status_id,rating,review,finished_on)
 VALUES (p_user,p_book,(SELECT id FROM reading_statuses WHERE name=p_status),p_rating,p_review,p_finished);
$$;

CREATE FUNCTION reading_summary(p_user int, p_start date, p_end date)
RETURNS TABLE(total bigint, pages bigint, known bigint, average numeric)
LANGUAGE sql STABLE AS $$
 SELECT count(*),sum(b.pages),count(b.pages),avg(l.rating)
 FROM library_entries l JOIN books b ON b.id=l.book_id
 WHERE l.user_id=p_user AND l.status_id=3 AND l.finished_on BETWEEN p_start AND p_end;
$$;

CREATE FUNCTION reading_genres(p_user int, p_start date, p_end date)
RETURNS TABLE(label text, total bigint)
LANGUAGE sql STABLE AS $$
 SELECT coalesce(g.name,'Без жанра'),count(*)
 FROM library_entries l JOIN books b ON b.id=l.book_id
 LEFT JOIN genres g ON g.id=b.genre_id
 WHERE l.user_id=p_user AND l.status_id=3 AND l.finished_on BETWEEN p_start AND p_end
 GROUP BY g.name ORDER BY 2 DESC,1;
$$;

REVOKE CREATE ON SCHEMA public FROM PUBLIC;
REVOKE ALL ON users,authors,books,reading_statuses,genres,library_entries FROM PUBLIC;
REVOKE EXECUTE ON PROCEDURE add_entry(int,int,text,int,text,date) FROM PUBLIC;
REVOKE EXECUTE ON FUNCTION reading_summary(int,date,date),reading_genres(int,date,date),touch_entry() FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO book_app, book_auth;
-- Авторизация выполняется отдельной доверенной частью сервера.
CREATE FUNCTION lookup_login(p_login text)
RETURNS TABLE(id integer,name text,password_hash text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
 SELECT u.id,u.name,u.password_hash FROM public.users u WHERE u.login=p_login;
$$;
REVOKE ALL ON FUNCTION lookup_login(text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION lookup_login(text) TO book_auth;
GRANT SELECT(id,name,login), INSERT(name,login,password_hash),
 UPDATE(last_login_at) ON users TO book_auth;
GRANT USAGE ON SEQUENCE users_id_seq TO book_auth;
CREATE TABLE app_sessions (
 fingerprint bytea PRIMARY KEY CHECK(octet_length(fingerprint)=32),
 user_id int NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 expires_at timestamptz NOT NULL DEFAULT (CURRENT_TIMESTAMP + interval '60 seconds')
);
REVOKE ALL ON app_sessions FROM PUBLIC;
CREATE INDEX session_expiry ON app_sessions(expires_at);
GRANT INSERT(fingerprint,user_id), SELECT(fingerprint,expires_at), DELETE ON app_sessions TO book_auth;

-- Ключ передаётся только на время транзакции. В таблице хранится его хеш.
CREATE FUNCTION reader_id() RETURNS integer
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
 SELECT user_id FROM public.app_sessions
 WHERE fingerprint = sha256(convert_to(current_setting('catalog.session_key',true),'UTF8'))
 AND expires_at > statement_timestamp();
$$;
REVOKE ALL ON FUNCTION reader_id() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION reader_id() TO book_app;
ALTER TABLE library_entries ENABLE ROW LEVEL SECURITY;
ALTER TABLE library_entries FORCE ROW LEVEL SECURITY;
CREATE POLICY own_entries ON library_entries FOR ALL TO book_app
 USING (user_id = (SELECT public.reader_id()))
 WITH CHECK (user_id = (SELECT public.reader_id()));

GRANT SELECT ON authors,books,reading_statuses,genres,library_entries TO book_app;
GRANT INSERT ON authors,books,library_entries TO book_app;
GRANT UPDATE(status_id,rating,review,finished_on),DELETE ON library_entries TO book_app;
GRANT USAGE ON SEQUENCE authors_id_seq,books_id_seq TO book_app;
GRANT EXECUTE ON PROCEDURE add_entry(int,int,text,int,text,date) TO book_app;
GRANT EXECUTE ON FUNCTION reading_summary(int,date,date),reading_genres(int,date,date) TO book_app;

CREATE FUNCTION guard_session() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, pg_temp AS $$
BEGIN
-- Блокировка параллельного входа. 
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
COMMENT ON TABLE library_entries IS 'book_catalog/0.5.1';
