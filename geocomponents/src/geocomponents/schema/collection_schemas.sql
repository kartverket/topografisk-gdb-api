create or replace function ogc._json_type(sql_type text)
returns jsonb language sql immutable as $fn$
    select case
        when sql_type in ('integer', 'bigint') then '{"type": "integer"}'
        when sql_type = 'double precision' then '{"type": "number"}'
        when sql_type = 'boolean' then '{"type": "boolean"}'
        when sql_type in ('text', 'character varying') then '{"type": "string"}'
        when sql_type ~ '^(varchar|character varying)\(\d+\)$'
            then jsonb_build_object(
                'type', 'string',
                'maxLength', substring(sql_type from '\((\d+)\)')::integer
            )
        when sql_type = 'date' then '{"type": "string", "format": "date"}'
        when sql_type in ('timestamptz', 'timestamp with time zone')
            then '{"type": "string", "format": "date-time"}'
        when sql_type = 'uuid' then '{"type": "string", "format": "uuid"}'
        when sql_type = 'jsonb' then '{"type": "object"}'
        when sql_type ~ '^geometry\('
            then jsonb_build_object(
                'format',
                'geometry-' || lower(
                    substring(sql_type from '^geometry\((\w+?)(?:ZM|Z|M)?,')
                )
            )
    end::jsonb
$fn$;

comment on function ogc._json_type(text) is
'Map an SQL type to its JSON Schema type, format and maxLength; null when unsupported.';

create or replace function ogc._schema_property(
    sql_type text, ogc_role text, writable boolean, allowed_values text[],
    target_collection text
)
returns jsonb language plpgsql immutable as $fn$
declare
    property jsonb;
begin
    if sql_type = 'reference' then
        property := jsonb_build_object(
            'type', 'array',
            'items', jsonb_build_object(
                'type', 'string', 'format', 'uuid',
                'x-ogc-role', 'reference',
                'x-ogc-collectionId', target_collection));
    else
        property := ogc._json_type(sql_type);
        if property is null then
            raise exception 'unsupported schema type %', sql_type;
        end if;
    end if;
    if cardinality(allowed_values) > 0 then
        property := property || jsonb_build_object('enum', to_jsonb(allowed_values));
    end if;
    if ogc_role is not null then
        property := property || jsonb_build_object('x-ogc-role', ogc_role);
    end if;
    if not writable then
        property := property || '{"readOnly": true}';
    end if;
    return property;
end;
$fn$;

comment on function ogc._schema_property(text, text, boolean, text[], text) is
'Build the logical schema of one property, without its nested properties.';

create or replace function ogc._schema_pointer(path text[])
returns text[] language sql immutable as $fn$
    select coalesce(array_agg(step order by depth, part), '{}')
    from
        unnest(path) with ordinality as p (name, depth),
        unnest(array['properties', name]) with ordinality as s (step, part)
$fn$;

comment on function ogc._schema_pointer(text[]) is
'Locate a property path inside a schema: {a,b} becomes {properties,a,properties,b}.';

create or replace function ogc.schema(dataset text, collection text)
returns jsonb language plpgsql stable as $fn$
declare
    feature_table regclass;
    known boolean;
    schema jsonb;
    rule record;
    name text;
    parent text[];
    parent_schema jsonb;
begin
    -- Any table in the dataset schema resolves, so require the collection's rules too.
    execute format(
        'select exists (select 1 from %I.schema_rule where collection = $1)', dataset)
        into known using collection;
    if not known then
        raise exception 'unknown collection %.%', dataset, collection
            using errcode = 'undefined_table';
    end if;
    feature_table := format('%I.%I', dataset, collection)::regclass;
    schema := jsonb_build_object(
        '$schema', 'https://json-schema.org/draft/2020-12/schema',
        'type', 'object',
        'properties', '{}'::jsonb);
    -- Ordering by path adds each parent before its children.
    for rule in execute format(
        'select r.path, r.writable, r.required, r.ogc_role, r.allowed_values, '
        '       r.target_collection, '
        '       coalesce(format_type(a.atttypid, a.atttypmod), r.sql_type) '
        '           as sql_type '
        'from %I.schema_rule r '
        'left join pg_attribute a '
        '    on cardinality(r.path) = 1 and a.attrelid = $1 '
        '   and a.attname = r.path[1] and not a.attisdropped '
        'where r.collection = $2 '
        'order by r.path', dataset)
        using feature_table, collection
    loop
        name := rule.path[cardinality(rule.path)];
        parent := ogc._schema_pointer(rule.path[:cardinality(rule.path) - 1]);
        parent_schema := schema #> parent;
        parent_schema := parent_schema || jsonb_build_object(
            'properties',
            coalesce(parent_schema->'properties', '{}')
            || jsonb_build_object(name, ogc._schema_property(
                rule.sql_type, rule.ogc_role, rule.writable,
                rule.allowed_values, rule.target_collection)));
        if rule.required then
            parent_schema := parent_schema || jsonb_build_object(
                'required',
                coalesce(parent_schema->'required', '[]') || to_jsonb(name));
        end if;
        if parent = '{}' then
            schema := parent_schema;
        else
            -- Writers reject keys a declared object does not list.
            schema := jsonb_set(schema, parent,
                parent_schema || '{"additionalProperties": false}');
        end if;
    end loop;
    return schema;
end;
$fn$;

comment on function ogc.schema(text, text) is
'Return a collection''s logical schema from schema rules and column types.';
