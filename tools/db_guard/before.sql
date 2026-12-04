-- db-ops guard, part 1 (runs inside the migration's transaction, before the files).
-- Records every column of every table in public and a hash of each table's rows over those columns.
create temp table _trove_guard_cols on commit drop as
  select c.table_name::text as t, c.column_name::text as col, c.data_type::text as typ, c.is_nullable::text as nul
  from information_schema.columns c
  join information_schema.tables tb on tb.table_schema = c.table_schema and tb.table_name = c.table_name
  where c.table_schema = 'public' and tb.table_type = 'BASE TABLE';
-- Views, functions and policies by name: one may be replaced, but not dropped without coming back.
create temp table _trove_guard_objs on commit drop as
  select 'view ' || viewname::text as o from pg_views where schemaname = 'public'
  union select 'function ' || p.oid::regprocedure::text from pg_proc p where p.pronamespace = 'public'::regnamespace
  union select 'policy ' || tablename::text || '.' || policyname::text from pg_policies where schemaname in ('public', 'storage');
create temp table _trove_guard_rows (t text primary key, h text) on commit drop;
do $trove_guard$
declare r record; h text;
begin
  for r in select t, string_agg(format('%I', col), ', ' order by col) as cols from _trove_guard_cols group by t loop
    execute format('select md5(coalesce(string_agg(x, E''\n'' order by x), '''')) from (select row(%s)::text as x from public.%I) s', r.cols, r.t) into h;
    insert into _trove_guard_rows values (r.t, h);
  end loop;
end
$trove_guard$;
