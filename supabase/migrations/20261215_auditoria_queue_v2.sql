-- Auditing queue v2: atomic claims, expiring leases and human-review quarantine.
-- Apply this migration in the SUPABASE SCRAPERS project before deploying this branch.
-- Preconditions: public.productos has a stable, unique "id" column and the output
-- columns marca_norm, norm_cat1, norm_cat2, presentacion, unidad, auditado already exist.
-- Functions run as invoker (not SECURITY DEFINER); the worker key must be service_role.

begin;

do $migration$
declare
    required_column text;
begin
    foreach required_column in array array[
        'id', 'auditado', 'marca_norm', 'norm_cat1', 'norm_cat2', 'presentacion', 'unidad'
    ]
    loop
        if not exists (
            select 1
            from information_schema.columns
            where table_schema = 'public'
              and table_name = 'productos'
              and column_name = required_column
        ) then
            raise exception 'Migration aborted: public.productos.% is required', required_column;
        end if;
    end loop;
end $migration$;

do $migration$
begin
    if not exists (
        select 1
        from pg_index as idx
        join pg_attribute as att
          on att.attrelid = idx.indrelid
         and idx.indkey[0] = att.attnum
        where idx.indrelid = 'public.productos'::regclass
          and idx.indisunique
          and idx.indisvalid
          and idx.indnatts = 1
          and att.attname = 'id'
    ) then
        raise exception 'Migration aborted: public.productos.id must have a unique constraint or index';
    end if;
end $migration$;

alter table public.productos
    add column if not exists audit_status text,
    add column if not exists audit_claim_token uuid,
    add column if not exists audit_claimed_at timestamptz,
    add column if not exists audit_review_reason text;

update public.productos
set audit_status = case when auditado is true then 'completed' else 'pending' end
where audit_status is null;

update public.productos
set audit_status = 'completed'
where auditado is true and audit_status = 'pending';

update public.productos
set audit_status = 'pending'
where auditado is false and audit_status = 'completed';

alter table public.productos
    alter column audit_status set default 'pending',
    alter column audit_status set not null;

do $migration$
begin
    if not exists (
        select 1 from pg_constraint
        where conname = 'productos_audit_status_check'
          and conrelid = 'public.productos'::regclass
    ) then
        alter table public.productos
            add constraint productos_audit_status_check
            check (audit_status in ('pending', 'processing', 'completed', 'review'));
    end if;
end $migration$;

create index if not exists productos_audit_queue_idx
    on public.productos (audit_status, audit_claimed_at, id)
    where auditado is false;

create or replace function public.claim_productos_auditoria(
    p_limit integer,
    p_claim_token uuid,
    p_lease_seconds integer default 2700
)
returns jsonb
language plpgsql
security invoker
set search_path = public
as $migration$
begin
    if p_claim_token is null then
        raise exception 'p_claim_token is required';
    end if;

    return (
        with candidatos as (
            select p.id
            from public.productos as p
            where p.auditado is false
              and (
                  p.audit_status = 'pending'
                  or (
                      p.audit_status = 'processing'
                      and (
                          p.audit_claimed_at is null
                          or p.audit_claimed_at < now()
                              - make_interval(secs => greatest(coalesce(p_lease_seconds, 2700), 60))
                      )
                  )
              )
            order by p.id
            for update skip locked
            limit least(greatest(coalesce(p_limit, 1), 1), 2000)
        ),
        reclamados as (
            update public.productos as p
            set audit_status = 'processing',
                audit_claim_token = p_claim_token,
                audit_claimed_at = now(),
                audit_review_reason = null
            from candidatos as c
            where p.id = c.id
            returning to_jsonb(p) as row_payload
        )
        select jsonb_build_object(
            'rows',
            coalesce(jsonb_agg(row_payload), '[]'::jsonb)
        )
        from reclamados
    );
end;
$migration$;

create or replace function public.aplicar_auditoria_lote_v2(p_items jsonb)
returns integer
language plpgsql
security invoker
set search_path = public
as $migration$
declare
    updated_count integer;
begin
    if jsonb_typeof(p_items) <> 'array' then
        raise exception 'p_items must be a JSON array';
    end if;

    with input_items as (
        select value as item
        from jsonb_array_elements(p_items)
    ),
    updated_rows as (
        update public.productos as p
        set marca_norm = item->>'marca_norm',
            norm_cat1 = item->>'norm_cat1',
            norm_cat2 = item->>'norm_cat2',
            presentacion = coalesce(item->>'presentacion', ''),
            unidad = coalesce(item->>'unidad', ''),
            auditado = true,
            audit_status = 'completed',
            audit_claim_token = null,
            audit_claimed_at = null,
            audit_review_reason = null
        from input_items
        where p.id::text = item->>'id'
          and p.audit_status = 'processing'
          and p.audit_claim_token::text = item->>'_audit_claim_token'
        returning p.id
    )
    select count(*)::integer into updated_count from updated_rows;

    return updated_count;
end;
$migration$;

create or replace function public.marcar_productos_revision(p_items jsonb)
returns integer
language plpgsql
security invoker
set search_path = public
as $migration$
declare
    updated_count integer;
begin
    if jsonb_typeof(p_items) <> 'array' then
        raise exception 'p_items must be a JSON array';
    end if;

    with input_items as (
        select value as item
        from jsonb_array_elements(p_items)
    ),
    reviewed_rows as (
        update public.productos as p
        set audit_status = 'review',
            audit_review_reason = left(coalesce(item->>'motivo', 'Clasificación no concluyente'), 1000),
            audit_claim_token = null,
            audit_claimed_at = null
        from input_items
        where p.id::text = item->>'id'
          and p.audit_status = 'processing'
          and p.audit_claim_token::text = item->>'_audit_claim_token'
        returning p.id
    )
    select count(*)::integer into updated_count from reviewed_rows;

    return updated_count;
end;
$migration$;

create or replace function public.release_productos_auditoria(p_items jsonb)
returns integer
language plpgsql
security invoker
set search_path = public
as $migration$
declare
    released_count integer;
begin
    if jsonb_typeof(p_items) <> 'array' then
        raise exception 'p_items must be a JSON array';
    end if;

    with input_items as (
        select value as item
        from jsonb_array_elements(p_items)
    ),
    released_rows as (
        update public.productos as p
        set audit_status = 'pending',
            audit_claim_token = null,
            audit_claimed_at = null
        from input_items
        where p.id::text = item->>'id'
          and p.audit_status = 'processing'
          and p.audit_claim_token::text = item->>'_audit_claim_token'
        returning p.id
    )
    select count(*)::integer into released_count from released_rows;

    return released_count;
end;
$migration$;

revoke all on function public.claim_productos_auditoria(integer, uuid, integer) from public, anon, authenticated;
revoke all on function public.aplicar_auditoria_lote_v2(jsonb) from public, anon, authenticated;
revoke all on function public.marcar_productos_revision(jsonb) from public, anon, authenticated;
revoke all on function public.release_productos_auditoria(jsonb) from public, anon, authenticated;

grant execute on function public.claim_productos_auditoria(integer, uuid, integer) to service_role;
grant execute on function public.aplicar_auditoria_lote_v2(jsonb) to service_role;
grant execute on function public.marcar_productos_revision(jsonb) to service_role;
grant execute on function public.release_productos_auditoria(jsonb) to service_role;

commit;
