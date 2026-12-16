import pytest

from geocomponents.api.db_function_provider import (
    _as_feature_dict,
    _json_text,
)


def test_json_feature_round_trip_preserves_utf8() -> None:
    feature = {"properties": {"navn": "Mønelinje"}}
    assert _as_feature_dict(_json_text(feature).encode("utf-8")) == feature


@pytest.mark.parametrize("payload", ['{"value": NaN}', b"\xff"])
def test_feature_json_rejects_invalid_utf8_or_nonfinite_numbers(payload) -> None:
    with pytest.raises((UnicodeDecodeError, ValueError)):
        _as_feature_dict(payload)


def test_feature_json_rejects_nonfinite_output() -> None:
    with pytest.raises(ValueError, match="Out of range float values"):
        _json_text({"value": float("nan")})
