-- Переход на числовые ключи без удаления книг и личных записей.
-- Выполняется в одной транзакции через upgrade.py.
LOCK TABLE public.genres, public.reading_statuses, public.books,
 public.library_entries, public.app_sessions IN ACCESS EXCLUSIVE MODE;
SET LOCAL search_path = public, pg_catalog;
DO $$
BEGIN
 IF obj_description('public.library_entries'::regclass, 'pg_class')
    IS DISTINCT FROM 'book_catalog/0.5.0' THEN
   RAISE EXCEPTION 'Unexpected schema';
 END IF;
END $$;

ALTER TABLE genres ADD COLUMN id INTEGER GENERATED ALWAYS AS IDENTITY;
ALTER TABLE reading_statuses ADD COLUMN id INTEGER;
UPDATE reading_statuses SET id=CASE name
 WHEN 'Хочу прочитать' THEN 1 WHEN 'Читаю' THEN 2 WHEN 'Прочитано' THEN 3 END;
ALTER TABLE reading_statuses ALTER COLUMN id SET NOT NULL;
ALTER TABLE reading_statuses ALTER COLUMN id ADD GENERATED ALWAYS AS IDENTITY (START WITH 4);
ALTER TABLE reading_statuses ADD CONSTRAINT completed_status_id CHECK ((id=3)=(name='Прочитано'));

ALTER TABLE books ADD COLUMN genre_id INTEGER;
UPDATE books b SET genre_id=g.id FROM genres g WHERE b.genre=g.name;
ALTER TABLE library_entries ADD COLUMN status_id INTEGER;
ALTER TABLE library_entries DISABLE TRIGGER entry_update;
UPDATE library_entries l SET status_id=s.id FROM reading_statuses s WHERE l.status=s.name;
ALTER TABLE library_entries ENABLE TRIGGER entry_update;
ALTER TABLE library_entries ALTER COLUMN status_id SET NOT NULL;

DO $$
BEGIN
 IF EXISTS (SELECT FROM books b LEFT JOIN genres g ON g.id=b.genre_id
             WHERE b.genre IS DISTINCT FROM g.name)
 OR EXISTS (SELECT FROM library_entries l LEFT JOIN reading_statuses s ON s.id=l.status_id
             WHERE l.status IS DISTINCT FROM s.name) THEN
   RAISE EXCEPTION 'Reference conversion failed';
 END IF;
END $$;

ALTER TABLE books DROP COLUMN genre;
ALTER TABLE library_entries DROP COLUMN status;
ALTER TABLE genres DROP CONSTRAINT genres_pkey, ADD PRIMARY KEY(id), ADD UNIQUE(name);
ALTER TABLE reading_statuses DROP CONSTRAINT reading_statuses_pkey, ADD PRIMARY KEY(id), ADD UNIQUE(name);
ALTER TABLE books ADD FOREIGN KEY(genre_id) REFERENCES genres(id);
ALTER TABLE library_entries ADD FOREIGN KEY(status_id) REFERENCES reading_statuses(id);
ALTER TABLE library_entries ADD CHECK ((status_id=3)=(finished_on IS NOT NULL));
CREATE INDEX genre_books ON books(genre_id);
CREATE INDEX reading_period ON library_entries(user_id,status_id,finished_on);

CREATE OR REPLACE PROCEDURE add_entry(p_user int, p_book int, p_status text, p_rating int, p_review text, p_finished date)
LANGUAGE sql AS $$
 INSERT INTO library_entries(user_id,book_id,status_id,rating,review,finished_on)
 VALUES (p_user,p_book,(SELECT id FROM reading_statuses WHERE name=p_status),p_rating,p_review,p_finished);
$$;

CREATE OR REPLACE FUNCTION reading_summary(p_user int, p_start date, p_end date)
RETURNS TABLE(total bigint, pages bigint, known bigint, average numeric)
LANGUAGE sql STABLE AS $$
 SELECT count(*),sum(b.pages),count(b.pages),avg(l.rating)
 FROM library_entries l JOIN books b ON b.id=l.book_id
 WHERE l.user_id=p_user AND l.status_id=3 AND l.finished_on BETWEEN p_start AND p_end;
$$;

CREATE OR REPLACE FUNCTION reading_genres(p_user int, p_start date, p_end date)
RETURNS TABLE(label text, total bigint)
LANGUAGE sql STABLE AS $$
 SELECT coalesce(g.name,'Без жанра'),count(*)
 FROM library_entries l JOIN books b ON b.id=l.book_id
 LEFT JOIN genres g ON g.id=b.genre_id
 WHERE l.user_id=p_user AND l.status_id=3 AND l.finished_on BETWEEN p_start AND p_end
 GROUP BY g.name ORDER BY 2 DESC,1;
$$;

GRANT UPDATE(status_id) ON library_entries TO book_app;
DELETE FROM app_sessions;
COMMENT ON TABLE library_entries IS 'book_catalog/0.5.1';
