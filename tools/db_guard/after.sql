-- db-ops guard, part 2 (after the files, before commit). Additive means: every column that existed is still
-- there with the same type and is not newly NOT NULL, and every table that existed has exactly the same rows
-- over its old columns, and no view, function or policy is dropped without coming back. New tables, columns, indexes, constraints, views, functions, policies and grants pass.
-- trove.guard = 'enforce' raises (the transaction rolls back); 'report' only says what it found.
do $trove_guard$
declare r record; h text; bad text := '';
begin
  for r in
    select b.t, b.col, b.typ, b.nul, c.data_type::text as atyp, c.is_nullable::text as anul
    from _trove_guard_cols b
    left join information_schema.columns c
      on c.table_schema = 'public' and c.table_name = b.t and c.column_name = b.col
  loop
    if r.atyp is null then bad := bad || format(' %s.%s removed or renamed;', r.t, r.col);
    elsif r.atyp <> r.typ then bad := bad || format(' %s.%s type changed;', r.t, r.col);
    elsif r.nul = 'YES' and r.anul = 'NO' then bad := bad || format(' %s.%s made NOT NULL;', r.t, r.col);
    end if;
  end loop;
  for r in
    select o from _trove_guard_objs
    except
    (select 'view ' || viewname::text from pg_views where schemaname = 'public'
     union select 'function ' || p.oid::regprocedure::text from pg_proc p where p.pronamespace = 'public'::regnamespace
     union select 'policy ' || tablename::text || '.' || policyname::text from pg_policies where schemaname in ('public', 'storage'))
  loop
    bad := bad || format(' %s dropped;', r.o);
  end loop;
  if bad = '' then
    for r in
      select g.t, g.h, string_agg(format('%I', c.col), ', ' order by c.col) as cols
      from _trove_guard_rows g join _trove_guard_cols c on c.t = g.t
      group by g.t, g.h
    loop
      execute format('select md5(coalesce(string_agg(x, E''\n'' order by x), '''')) from (select row(%s)::text as x from public.%I) s', r.cols, r.t) into h;
      if h is distinct from r.h then bad := bad || format(' rows in %s changed;', r.t); end if;
    end loop;
  end if;
  if bad = '' then
    raise notice 'TROVE_GUARD: additive (no existing column or row changed)';
  elsif current_setting('trove.guard', true) = 'enforce' then
    raise exception 'TROVE_GUARD: not additive, so it needs Samuel:%', bad;
  else
    raise notice 'TROVE_GUARD: not additive, so applying it needs reviewed: true:%', bad;
  end if;
end
$trove_guard$;
