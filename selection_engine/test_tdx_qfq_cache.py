from datetime import date

import pandas as pd

from selection_engine.tdx_qfq_cache import FIELDS, refresh


def test_budget_cache_and_stop_on_missing_response(tmp_path):
    day = date(2026, 12, 4)
    calls = []

    def fetch(**kwargs):
        calls.append(kwargs)
        return {field: pd.DataFrame({"000001.SZ": [12.0]}, index=[day]) for field in FIELDS}

    symbols = ["sz000001"]
    assert refresh(symbols, tmp_path, day, fetch=fetch)["requests"] == 0
    assert refresh(symbols, tmp_path, day, fetch=fetch, max_requests=1)["saved"] == 1
    assert refresh(symbols, tmp_path, day, fetch=fetch, max_requests=1)["cached"] == 1
    assert len(calls) == 1
    assert (tmp_path / day.isoformat() / "sz000001.parquet").is_file()

    def rejected(**kwargs):
        calls.append(kwargs)
        return {}

    result = refresh([f"sz{i:06d}" for i in range(2, 30)], tmp_path, day,
                     fetch=rejected, max_requests=2)
    assert result["requests"] == 1
    assert result["stopped"] == "ValueError"
