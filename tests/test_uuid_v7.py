from __future__ import annotations

import datetime
import time
from typing import TYPE_CHECKING

import hypothesis.strategies as st
import polars as pl
import pytest
from hypothesis import given
from polars.testing import assert_series_equal
from polars.testing.parametric import column, dataframes

from polars_uuid import (
    is_uuid,
    uuid_v7,
    uuid_v7_extract_dt,
    uuid_v7_now,
)


if TYPE_CHECKING:
    from polars._typing import EngineType


@given(st.floats(min_value=0, max_value=(2**48 - 1) / 1000))
def test_uuid_v7(timestamp: float) -> None:
    df = pl.select(idx=pl.arange(100_000)).with_columns(
        uuid=uuid_v7(timestamp=timestamp)
    )

    assert df["uuid"].null_count() == 0
    assert df["uuid"].dtype == pl.String
    assert df["uuid"].is_unique().all()
    assert df.select(is_uuid("uuid")).to_series().all()
    assert df["uuid"].str.slice(0, 15).n_unique() == 1


def test_uuid_v7_now(engine: EngineType) -> None:
    before_ms = time.time_ns() // 1_000_000
    df = (
        pl.LazyFrame({"idx": range(100_000)})
        .with_columns(uuid=uuid_v7_now())
        .collect(engine=engine)
    )
    after_ms = time.time_ns() // 1_000_000

    assert df["uuid"].null_count() == 0
    assert df["uuid"].dtype == pl.String
    assert df["uuid"].is_unique().all()
    assert (
        df["uuid"]
        .str.contains(
            r"^[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
        )
        .all()
    )
    timestamps = (
        df["uuid"].str.slice(0, 13).str.replace_all("-", "").str.to_integer(base=16)
    )
    assert timestamps.is_between(before_ms, after_ms).all()


def test_uuid_v7_extract_dt() -> None:
    def py_extract_timestamp_from_uuidv7(uuid_str: str) -> int:
        hex_str = uuid_str.replace("-", "")
        if len(hex_str) != 32:
            raise ValueError("Invalid UUID string length.")

        timestamp_hex = hex_str[:12]
        return int(timestamp_hex, 16)

    df = (
        pl.select(idx=pl.arange(100_000))
        .with_columns(uuid=uuid_v7_now())
        .with_columns(
            dt=uuid_v7_extract_dt("uuid"),
            dt_py=pl.col("uuid")
            .map_elements(py_extract_timestamp_from_uuidv7, return_dtype=pl.Int64)
            .cast(pl.Datetime("ms", "UTC")),
        )
    )

    now = datetime.datetime.now(datetime.UTC)

    assert df["dt"].null_count() == 0
    assert df["dt"].dtype == pl.Datetime("ms", "UTC")
    assert (df["dt"] < now).all()

    assert df["dt_py"].null_count() == 0
    assert df["dt_py"].dtype == pl.Datetime("ms", "UTC")
    assert_series_equal(df["dt"], df["dt_py"], check_names=False)


def test_uuid_v7_extract_dt_strict_mode() -> None:
    with pytest.raises(
        pl.exceptions.ComputeError,
        match=r"Failed to extract timestamp from UUID string: .+",
    ):
        df = (
            pl.select(idx=pl.arange(100_000))
            .with_columns(bad_uuid=pl.col("idx").cast(pl.String))
            .with_columns(dt=uuid_v7_extract_dt("bad_uuid"))
        )

    df = (
        pl.select(idx=pl.arange(100_000))
        .with_columns(bad_uuid=pl.col("idx").cast(pl.String))
        .with_columns(dt=uuid_v7_extract_dt("bad_uuid", strict=False))
    )

    assert df["dt"].dtype == pl.Datetime("ms", "UTC")
    assert df["dt"].null_count() == df.height


@given(
    dataframes(
        column(
            name="dt",
            dtype=pl.Datetime("ms", "UTC"),
            strategy=st.datetimes(
                min_value=datetime.datetime.fromtimestamp(0),
                timezones=st.just(datetime.UTC),
            ),
        ),
        max_size=100,
    )
)
def test_dynamic_timestamp(df: pl.DataFrame) -> None:
    df = (
        df.with_columns(uuid=uuid_v7(timestamp="dt"))
        .with_columns(dt_rt=uuid_v7_extract_dt("uuid"))
        .with_columns(
            eq=(
                pl.col("dt_rt").dt.timestamp("ms") - pl.col("dt").dt.timestamp("ms")
            ).abs()
            < 1
        )
    )

    try:
        assert df["eq"].all()
        assert df.height == (df["eq"].sum() + df["eq"].null_count())
    except AssertionError:
        print("👶")
        print(df)
        raise


@pytest.mark.parametrize("timestamp", [-1.0, float("inf"), (2**48) / 1_000])
def test_uuid_v7_rejects_invalid_scalar_timestamp(timestamp: float) -> None:
    with pytest.raises(pl.exceptions.ComputeError, match="UUIDv7 timestamp"):
        pl.DataFrame({"idx": [0]}).with_columns(uuid=uuid_v7(timestamp=timestamp))


@pytest.mark.parametrize("timestamp_ms", [-1, 2**48])
def test_uuid_v7_rejects_invalid_dynamic_timestamp(timestamp_ms: int) -> None:
    df = pl.DataFrame(
        {"dt": pl.Series([timestamp_ms], dtype=pl.Int64).cast(pl.Datetime("ms", "UTC"))}
    )

    with pytest.raises(pl.exceptions.ComputeError, match="UUIDv7 timestamp"):
        df.with_columns(uuid=uuid_v7(timestamp="dt"))
