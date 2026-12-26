-- Проверка БД book_catalog от имени postgres.

-- 1. Сервер и база, к которой подключён Query Tool.
SELECT current_database() AS database_name, current_user AS connected_as,
       current_setting('server_version') AS server_version;

-- 2. Регистрация и последний успешный вход. При регистрации вход автоматический.
SELECT id, name, registered_on, last_login_at
FROM public.users ORDER BY id;

-- 3. Одна карточка книги может соответствовать нескольким личным записям.
-- Суперпользователь видит все строки.
SELECT b.id AS book_id, b.title, a.name AS author, b.genre_id, g.name AS genre,
       e.user_id, e.status_id, s.name AS status,
       e.rating, e.added_on, e.finished_on, e.updated_at
FROM public.books AS b
LEFT JOIN public.authors AS a ON a.id = b.author_id
LEFT JOIN public.genres AS g ON g.id = b.genre_id
LEFT JOIN public.library_entries AS e ON e.book_id = b.id
LEFT JOIN public.reading_statuses AS s ON s.id = e.status_id
ORDER BY b.id, e.user_id;

-- 4. Проверка привилегий служебных ролей.
SELECT rolname, rolsuper, rolbypassrls,
       has_table_privilege(rolname, 'public.library_entries', 'SELECT') AS read_entries,
       has_column_privilege(rolname, 'public.users', 'password_hash', 'SELECT') AS read_hash_column
FROM pg_roles WHERE rolname IN ('book_app', 'book_auth') ORDER BY rolname;

-- 5. Условия политики для чтения и записи.
SELECT policyname, roles, cmd, qual, with_check
FROM pg_policies
WHERE schemaname = 'public' AND tablename = 'library_entries';

-- 6. Проверка RLS без ключа сеанса.
-- Ожидаемый результат: 0 записей.
BEGIN READ ONLY;
SET LOCAL ROLE book_app;
SELECT current_user, public.reader_id() AS reader, count(*) AS visible_entries
FROM public.library_entries;
COMMIT;
