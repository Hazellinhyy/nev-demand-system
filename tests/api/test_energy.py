from backend.services import forecast_service
from backend.services import market_service as market
from backend.services import update_worker as update_center
from backend.services.quality_service import get_data_quality


def test_energy_label_is_time_and_maker_gated():
    import pandas as pd

    data = pd.DataFrame(
        dict(
            base_name=["a"] * 4,
            maker=["厂甲", "厂甲", "厂乙", "厂甲"],
            month=pd.to_datetime(["2026-06-01", "2026-07-01", "2026-07-01", "2026-08-01"]),
            energy_type=["未匹配", "未匹配", "未匹配", "汽油"],
        )
    )
    from backend.domain.energy import label

    data = data.assign(vehicle=data.base_name)
    specs = pd.DataFrame(
        [
            dict(
                base_name="a",
                spec_maker="厂甲",
                energy_type="汽油",
                launch_date="2026.08",
            )
        ]
    )
    reasons = []
    updated = label(
        data,
        specs,
        [
            {
                "fields": {
                    "车型": "A 2026款 新版",
                    "厂商": "厂甲",
                    "能源类型": "纯电动",
                    "上市时间": "2026.07",
                }
            }
        ],
        market.resolve_energy,
        False,
        reasons=reasons,
    )
    assert reasons == ["early", None, "no_evidence", "multiple"]
    assert list(updated.energy_type) == [
        "未匹配",
        "纯电动",
        "未匹配",
        "多种能源/待核验",
    ]
    assert list(data.energy_type) == ["未匹配", "未匹配", "未匹配", "汽油"]


def test_baseline_timeline_and_evidence():
    import pandas as pd

    quality = get_data_quality()
    assert (quality["sales_rows"], quality["energy_matched_rows"]) == (68641, 45681)
    for name, size, code in [
        ("星愿", 21, "69110"),
        ("小米SU7", 26, "59881"),
        ("Model Y", 64, "45735"),
    ]:
        series = forecast_service._series_for_vehicle(name, "新能源汽车")
        assert len(series) == size
        assert isinstance(series.index, pd.DatetimeIndex)
        assert series.index[-1] == pd.Timestamp("2026-05-01")
        rows = market.RAW_SALES[market.RAW_SALES.vehicle.eq(name)]
        assert rows.energy_note.str.contains(code).all()
    may = market.RAW_SALES[market.RAW_SALES.month == "2026-05"]
    assert len(may) == 609
    assert may.energy_type.isin(market.KNOWN_ENERGY).sum() == 490
    assert may.energy_type.isin(market.NEV_TYPES).sum() == 344


def test_before_launch_and_mixed_energy():
    import pandas as pd

    from backend.domain.energy import label

    data = pd.DataFrame(
        {
            "vehicle": ["示例"] * 4,
            "maker": ["甲", "甲", "甲", "乙"],
            "month": pd.to_datetime(["2022-01-01", "2022-02-01", "2022-03-01", "2022-04-01"]),
        }
    )
    specs = pd.DataFrame(
        [
            dict(
                base_name="示例",
                spec_maker="甲",
                energy_type="纯电动",
                launch_date="2022.02",
            )
        ]
    )
    r = [
        {
            "fields": {
                "车型": "示例 2022款 A",
                "厂商": "甲",
                "能源类型": "汽油",
                "上市时间": "2022.03",
            }
        }
    ]
    assert label(data, specs, r, market.resolve_energy, False).energy_type.tolist() == [
        "未匹配",
        "纯电动",
        "多种能源/待核验",
        "未匹配",
    ]


def test_approved_parameters_recompute_existing_months(monkeypatch):
    from backend.services import spec_service as sc

    u = market.RAW_SALES[
        (market.RAW_SALES.energy_type == "未匹配") & (market.RAW_SALES.month == "2026-05")
    ].iloc[0]
    r = dict(
        fields={
            "车型": u.vehicle + " 2026款 测试",
            "厂商": u.maker,
            "能源类型": "纯电动",
            "上市时间": "2026.05",
        },
        spec_id="999999",
        fingerprint="test",
    )
    monkeypatch.setattr(sc, "active", lambda c: [r])
    update_center.reload_view()
    assert market.get_versions()["approved_specs"] == 1
    assert market.get_extended_sales().at[u.name, "energy_type"] == "纯电动"
    assert market.RAW_SALES.at[u.name, "energy_type"] == "未匹配"
    assert (
        market.get_extended_sales()
        .loc[market.get_extended_sales().month < "2026-05", "energy_type"]
        .equals(market.RAW_SALES.loc[market.RAW_SALES.month < "2026-05", "energy_type"])
    )
