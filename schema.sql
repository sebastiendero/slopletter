CREATE TABLE IF NOT EXISTS stories(
 slug text primary key, project text, section text, url text, art integer,
 fr text, en text, published text);
CREATE TABLE IF NOT EXISTS issues(
 id integer primary key, fr text, en text, slugs text, published text);
CREATE TABLE IF NOT EXISTS readers(
 email text primary key, lang text, token text unique, active integer default 0, created integer);
CREATE TABLE IF NOT EXISTS mail(
 id integer primary key, email text references readers(email) on delete cascade,
 issue integer, sent integer, unique(email,issue));
CREATE TABLE IF NOT EXISTS review(topic text primary key, status text);
