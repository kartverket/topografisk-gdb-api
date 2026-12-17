"""CRS URIs the API speaks and the EPSG SRIDs the database works in."""

from __future__ import annotations

CRS84 = "http://www.opengis.net/def/crs/OGC/1.3/CRS84"
WGS84_SRID = 4326
_EPSG_PREFIX = "http://www.opengis.net/def/crs/EPSG/0/"


def storage_crs_uri(srid: int) -> str | None:
    """The storage CRS URI, or None when storage is CRS84 (pygeoapi's default)."""
    if srid == WGS84_SRID:
        return None
    return f"{_EPSG_PREFIX}{srid}"


def srid(uri: str) -> int:
    """The SRID PostGIS uses for a CRS84 or EPSG CRS URI."""
    if uri == CRS84:
        # PostGIS stores EPSG:4326 coordinates in longitude/latitude order.
        return WGS84_SRID
    code = uri.removeprefix(_EPSG_PREFIX)
    if code == uri or not code.isdigit():
        raise ValueError(f"unsupported CRS {uri!r}")
    return int(code)


def content_srid(declared: str | None, supported: list[str]) -> int:
    """The SRID of request-body coordinates (OGC API Features Part 4 Req 40-42).

    ``declared`` is a ``Content-Crs`` header value, with or without angle
    brackets; without one the coordinates are CRS84.
    """
    uri = (
        CRS84
        if declared is None
        else declared.strip().removeprefix("<").removesuffix(">")
    )
    if uri not in supported:
        raise ValueError(
            f"Content-Crs {uri} is not supported for this collection; "
            f"supported: {', '.join(supported)}"
        )
    return srid(uri)
