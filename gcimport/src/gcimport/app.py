"""FastAPI composition root for gcimport."""

from __future__ import annotations

import json
import logging
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Annotated, Any, NoReturn
from uuid import uuid4

import httpx2
from fastapi import FastAPI, Header, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import UploadFile

from gcimport.config import Settings
from gcimport.importer import (
    DocumentValidationError,
    UpstreamImportError,
    import_features,
    prepare_document,
)
from gcimport.parsers.geojson_to_jsonfg import ConversionError, convert_document
from gcimport.parsers.sosi import SosiParseError, SosiStats, parse_text, summarize_tree
from gcimport.profiles import BUILTIN_PROFILES, ImportProfile, get_profile
from gcimport.pubsub import ImportEventPublisher, RedisImportEventPublisher

READ_CHUNK_BYTES = 64 * 1024
CLASSIC_GEOJSON_SUFFIX = ".geojson"
SOSI_SUFFIX = ".sos"
LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class ImportRequestContext:
    application: FastAPI
    runtime_settings: Settings
    publisher: ImportEventPublisher
    request_profile: ImportProfile
    base_event: dict[str, Any]


@dataclass(frozen=True)
class UploadedImportFile:
    filename: str | None
    body: bytes


@dataclass(frozen=True)
class SosiUploadSummary:
    filename: str | None
    stats: SosiStats


def create_app(
    *,
    settings: Settings | None = None,
    client: httpx2.AsyncClient | None = None,
    event_publisher: ImportEventPublisher | None = None,
) -> FastAPI:
    """Create an app with optionally injected configuration and HTTP client."""

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        runtime_settings = settings or Settings.from_env()
        runtime_publisher = event_publisher or RedisImportEventPublisher(
            runtime_settings.redis_url
        )
        app_instance.state.settings = runtime_settings
        app_instance.state.event_publisher = runtime_publisher
        if client is not None:
            app_instance.state.http_client = client
            try:
                yield
            finally:
                await _close_event_publisher(runtime_publisher)
            return

        async with httpx2.AsyncClient(
            timeout=runtime_settings.request_timeout_seconds
        ) as runtime_client:
            app_instance.state.http_client = runtime_client
            try:
                yield
            finally:
                await _close_event_publisher(runtime_publisher)

    application = FastAPI(
        title="gcimport",
        description=(
            "JSON-FG / classic GeoJSON (.geojson) importer using an explicitly "
            "selected built-in profile"
        ),
        lifespan=lifespan,
    )
    application.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @application.post("/imports")
    async def create_import(
        request: Request,
        profile_name: Annotated[str, Query(alias="profile")],
        requested_import_id: Annotated[
            str | None,
            Header(alias="X-Import-Id"),
        ] = None,
    ) -> dict:
        return await _handle_import_request(
            application=application,
            request=request,
            profile_name=profile_name,
            requested_import_id=requested_import_id,
        )

    return application


async def _handle_import_request(
    *,
    application: FastAPI,
    request: Request,
    profile_name: str,
    requested_import_id: str | None,
) -> dict[str, Any]:
    runtime_settings: Settings = application.state.settings
    publisher: ImportEventPublisher = application.state.event_publisher
    request_profile = _request_profile(profile_name)
    files = await _request_upload_files(request)
    uploads = await _read_uploaded_files(files, runtime_settings.max_upload_bytes)
    import_id = _request_import_id(requested_import_id)
    context = ImportRequestContext(
        application=application,
        runtime_settings=runtime_settings,
        publisher=publisher,
        request_profile=request_profile,
        base_event=_base_event(
            request_profile=request_profile,
            import_id=import_id,
            uploads=uploads,
        ),
    )

    await _publish_import_update(
        publisher,
        context.base_event,
        event_name="import.started",
        phase="parsing",
    )
    if _contains_sosi_uploads(uploads):
        if not _all_uploads_are_sosi(uploads):
            reason = "SOSI uploads cannot be mixed with JSON or GeoJSON uploads"
            await _publish_import_update(
                publisher,
                context.base_event,
                event_name="import.completed.failed",
                phase="parsing",
                reason=reason,
            )
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=reason,
            )

        result = await _summarize_sosi_uploads(
            uploads=uploads,
            publisher=publisher,
            base_event=context.base_event,
        )
        await _publish_import_update(
            publisher,
            context.base_event,
            event_name="import.parsed",
            phase="completed",
            mode="stats",
            total_features=result["total_objects"],
            total_objects=result["total_objects"],
            total_files=result["total_files"],
        )
        await _publish_import_update(
            publisher,
            context.base_event,
            event_name="import.completed.succeeded",
            phase="completed",
            mode="stats",
            total_features=result["total_objects"],
            total_objects=result["total_objects"],
            total_files=result["total_files"],
            imported_features=0,
        )
        return result

    features = await _prepare_import_features_from_uploads(
        uploads=uploads,
        request_profile=request_profile,
        publisher=publisher,
        base_event=context.base_event,
    )
    total_features = len(features)
    await _publish_import_update(
        publisher,
        context.base_event,
        event_name="import.parsed",
        phase="importing",
        total_features=total_features,
    )
    result = await _run_import(context, features, total_features)
    await _publish_import_update(
        publisher,
        context.base_event,
        event_name="import.completed.succeeded",
        phase="completed",
        total_features=total_features,
        imported_features=result["total"],
    )
    return result


def _request_import_id(requested_import_id: str | None) -> str:
    import_id = requested_import_id.strip() if requested_import_id else ""
    if import_id:
        return import_id
    return str(uuid4())


def _base_event(
    *,
    request_profile: ImportProfile,
    import_id: str,
    uploads: list[UploadedImportFile],
) -> dict[str, Any]:
    filenames = [
        filename for filename in (upload.filename for upload in uploads) if filename
    ]
    return {
        "import_id": import_id,
        "profile": request_profile.name,
        "dataset_api_path": request_profile.dataset_api_path,
        "filename": filenames[0] if len(filenames) == 1 else None,
        "filenames": filenames,
    }


def _import_event(
    base_event: dict[str, Any],
    *,
    event_name: str,
    phase: str,
    **extra: Any,
) -> dict[str, Any]:
    return {
        **base_event,
        "event": event_name,
        "phase": phase,
        "timestamp": _timestamp(),
        **extra,
    }


async def _publish_import_update(
    publisher: ImportEventPublisher,
    base_event: dict[str, Any],
    *,
    event_name: str,
    phase: str,
    **extra: Any,
) -> None:
    await _publish_event(
        publisher,
        _import_event(base_event, event_name=event_name, phase=phase, **extra),
    )


def _reject_json_constant(value: str) -> NoReturn:
    raise ValueError(f"invalid JSON constant: {value}")


async def _load_import_document(
    body: bytes,
    publisher: ImportEventPublisher,
    base_event: dict[str, Any],
) -> Any:
    try:
        return json.loads(body.decode("utf-8"), parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, ValueError) as err:
        await _publish_import_update(
            publisher,
            base_event,
            event_name="import.completed.failed",
            phase="parsing",
            reason="uploaded file must contain valid UTF-8 JSON",
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="uploaded file must contain valid UTF-8 JSON",
        ) from err


async def _prepare_import_features(
    *,
    document: Any,
    filename: str | None,
    request_profile: ImportProfile,
    publisher: ImportEventPublisher,
    base_event: dict[str, Any],
) -> list[dict[str, Any]]:
    try:
        normalized_document = _normalize_upload(document, filename, request_profile)
        return prepare_document(normalized_document, request_profile)
    except ConversionError as err:
        await _publish_import_update(
            publisher,
            base_event,
            event_name="import.completed.failed",
            phase="parsing",
            reason=str(err),
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "message": "invalid classic GeoJSON document",
                "errors": [str(err)],
            },
        ) from err
    except DocumentValidationError as err:
        await _publish_import_update(
            publisher,
            base_event,
            event_name="import.completed.failed",
            phase="parsing",
            errors=err.errors,
            reason="invalid JSON-FG document",
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"message": "invalid JSON-FG document", "errors": err.errors},
        ) from err


async def _prepare_import_features_from_uploads(
    *,
    uploads: list[UploadedImportFile],
    request_profile: ImportProfile,
    publisher: ImportEventPublisher,
    base_event: dict[str, Any],
) -> list[dict[str, Any]]:
    features: list[dict[str, Any]] = []

    for upload in uploads:
        document = await _load_import_document(upload.body, publisher, base_event)
        features.extend(
            await _prepare_import_features(
                document=document,
                filename=upload.filename,
                request_profile=request_profile,
                publisher=publisher,
                base_event=base_event,
            )
        )

    return features


def _batch_event_publisher(
    publisher: ImportEventPublisher,
    base_event: dict[str, Any],
    total_features: int,
) -> Callable[[dict[str, Any]], Awaitable[None]]:
    async def publish_batch_event(batch_event: dict[str, Any]) -> None:
        suffix = batch_event["status"]
        await _publish_import_update(
            publisher,
            base_event,
            event_name=f"import.batch.{suffix}",
            phase="importing",
            total_features=total_features,
            **batch_event,
        )

    return publish_batch_event


async def _run_import(
    context: ImportRequestContext,
    features: list[dict[str, Any]],
    total_features: int,
) -> dict[str, Any]:
    try:
        return await import_features(
            features,
            client=context.application.state.http_client,
            api_url=_dataset_api_url(
                context.runtime_settings.geocomponents_api_url,
                context.request_profile,
            ),
            upsert_batch_size=context.runtime_settings.upsert_batch_size,
            on_batch=_batch_event_publisher(
                context.publisher,
                context.base_event,
                total_features,
            ),
        )
    except UpstreamImportError as err:
        await _publish_import_update(
            context.publisher,
            context.base_event,
            event_name="import.completed.failed",
            phase="importing",
            total_features=total_features,
            collection=err.collection,
            feature_id=err.feature_id,
            reason=err.reason,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "message": (f"{context.request_profile.title} API batch upsert failed"),
                "collection": err.collection,
                "id": err.feature_id,
                "reason": err.reason,
            },
        ) from err


async def _publish_event(
    publisher: ImportEventPublisher,
    event: dict[str, Any],
) -> None:
    try:
        await publisher.publish(event)
    except Exception:
        LOGGER.warning(
            "Failed to publish import event %s", event.get("event"), exc_info=True
        )


async def _close_event_publisher(publisher: ImportEventPublisher) -> None:
    close = getattr(publisher, "aclose", None)
    if close is None:
        return
    await close()


def _timestamp() -> str:
    return datetime.now(UTC).isoformat()


def _is_classic_geojson_filename(filename: str | None) -> bool:
    if not filename:
        return False
    return PurePosixPath(filename).suffix.casefold() == CLASSIC_GEOJSON_SUFFIX


def _is_sosi_filename(filename: str | None) -> bool:
    if not filename:
        return False
    return PurePosixPath(filename).suffix.casefold() == SOSI_SUFFIX


def _contains_sosi_uploads(uploads: list[UploadedImportFile]) -> bool:
    return any(_is_sosi_filename(upload.filename) for upload in uploads)


def _all_uploads_are_sosi(uploads: list[UploadedImportFile]) -> bool:
    return all(_is_sosi_filename(upload.filename) for upload in uploads)


def _normalize_upload(
    document: Any,
    filename: str | None,
    profile: ImportProfile,
) -> Any:
    """Convert classic GeoJSON uploads; leave JSON-FG uploads unchanged."""
    if not _is_classic_geojson_filename(filename):
        return document
    return convert_document(document, profile=profile)


async def _summarize_sosi_uploads(
    *,
    uploads: list[UploadedImportFile],
    publisher: ImportEventPublisher,
    base_event: dict[str, Any],
) -> dict[str, Any]:
    summaries: list[SosiUploadSummary] = []

    for upload in uploads:
        try:
            text = upload.body.decode("utf-8")
        except UnicodeDecodeError as err:
            reason = "uploaded SOSI file must contain valid UTF-8 text"
            await _publish_import_update(
                publisher,
                base_event,
                event_name="import.completed.failed",
                phase="parsing",
                reason=reason,
            )
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=reason,
            ) from err

        try:
            stats = summarize_tree(parse_text(text))
        except SosiParseError as err:
            await _publish_import_update(
                publisher,
                base_event,
                event_name="import.completed.failed",
                phase="parsing",
                reason=str(err),
            )
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail={
                    "message": "invalid SOSI document",
                    "errors": [str(err)],
                },
            ) from err

        summaries.append(SosiUploadSummary(filename=upload.filename, stats=stats))

    return _aggregate_sosi_summaries(summaries)


def _aggregate_sosi_summaries(summaries: list[SosiUploadSummary]) -> dict[str, Any]:
    object_types: Counter[str] = Counter()
    objtypes: Counter[str] = Counter()
    coordinate_attribute_counts: Counter[str] = Counter()
    files: list[dict[str, Any]] = []
    has_header = False
    has_footer = False
    total_objects = 0
    coordinate_records = 0

    for summary in summaries:
        stats = summary.stats
        has_header = has_header or stats.has_header
        has_footer = has_footer or stats.has_footer
        total_objects += stats.total_objects
        coordinate_records += stats.coordinate_records
        object_types.update(stats.object_types)
        objtypes.update(stats.objtypes)
        coordinate_attribute_counts.update(stats.coordinate_attribute_counts)
        files.append(
            {
                "filename": summary.filename,
                "has_header": stats.has_header,
                "has_footer": stats.has_footer,
                "total_objects": stats.total_objects,
                "object_types": stats.object_types,
                "objtypes": stats.objtypes,
                "coordinate_records": stats.coordinate_records,
                "coordinate_attribute_counts": stats.coordinate_attribute_counts,
            }
        )

    return {
        "mode": "stats",
        "format": "sosi",
        "total_files": len(summaries),
        "has_header": has_header,
        "has_footer": has_footer,
        "total_objects": total_objects,
        "coordinate_records": coordinate_records,
        "object_types": dict(object_types),
        "objtypes": dict(objtypes),
        "coordinate_attribute_counts": dict(coordinate_attribute_counts),
        "files": files,
    }


def _request_profile(
    profile_name: str,
) -> ImportProfile:
    try:
        return get_profile(profile_name)
    except ValueError as err:
        supported = ", ".join(sorted(BUILTIN_PROFILES))
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"profile must be one of: {supported}",
        ) from err


def _dataset_api_url(root_api_url: str, profile: ImportProfile) -> str:
    return f"{root_api_url.rstrip('/')}/{profile.dataset_api_path.strip('/')}"


async def _request_upload_files(request: Request) -> list[UploadFile]:
    form = await request.form()
    files = [
        value
        for key, value in form.multi_items()
        if key in {"file", "files"} and isinstance(value, UploadFile)
    ]
    if files:
        return files

    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail="at least one uploaded file is required",
    )


async def _read_uploaded_files(
    files: list[UploadFile],
    max_bytes: int,
) -> list[UploadedImportFile]:
    uploads: list[UploadedImportFile] = []
    total_size = 0

    for file in files:
        body = await _read_bounded(file, max_bytes)
        total_size += len(body)
        if total_size > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"uploaded files exceed {max_bytes} bytes",
            )
        uploads.append(UploadedImportFile(filename=file.filename, body=body))

    return uploads


async def _read_bounded(file: UploadFile, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    size = 0
    try:
        while chunk := await file.read(READ_CHUNK_BYTES):
            size += len(chunk)
            if size > max_bytes:
                raise HTTPException(
                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                    detail=f"uploaded file exceeds {max_bytes} bytes",
                )
            chunks.append(chunk)
    finally:
        await file.close()
    return b"".join(chunks)


app = create_app()
