-- bespoke functions

create schema if not exists topogdb;


create or replace function topogdb.geometry_from_geojson(
    value jsonb, content_srid integer, storage_srid integer)
returns geometry
language plpgsql
immutable
parallel safe
as $$
declare
    declared geometry := ST_SetSRID(ST_GeomFromGeoJSON(value), content_srid);
begin
    return ST_Transform(declared, storage_srid);
exception
    when internal_error then
        raise exception 'geometry coordinates are not valid in EPSG:%', content_srid
            using errcode = 'P0001';
end;
$$;

comment on function topogdb.geometry_from_geojson(jsonb, integer, integer) is
    'Read a GeoJSON geometry whose coordinates are in content_srid and return it in storage_srid. '
    'Raises P0001 when the coordinates cannot be transformed, for example projected '
    'coordinates sent as CRS84.';
