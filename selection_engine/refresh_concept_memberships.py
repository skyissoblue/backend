"""Build the concept membership snapshot in the Tongdaxin AIdata container."""

import json
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from tdxaidata import tqs


def main():
    output = Path(os.getenv("CONCEPT_MEMBERSHIPS_FILE", "/host/concept-memberships.json"))
    catalog = Path(os.getenv("TDX_CONCEPT_CATALOG", "/host/concept-sector-directory.json"))
    memberships = {}
    boards = {
        row["Code"]: row["Name"]
        for row in json.loads(catalog.read_text(encoding="utf-8-sig"))
        if re.fullmatch(r"880[5-9][0-9]{2}\.SH", row["Code"])
    }
    for board, name in boards.items():
        stocks = tqs.get_stock_list_in_sector(board)
        if not isinstance(stocks, list):
            raise RuntimeError(f"通达信概念成分获取失败: {board} {name}")
        for symbol in stocks:
            if isinstance(symbol, str) and re.fullmatch(r"[0-9]{6}\.(SH|SZ|BJ)", symbol):
                memberships.setdefault(symbol[:6], set()).add(name)
    if not memberships:
        raise RuntimeError("没有有效的概念成分")
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, delete=False) as stream:
        json.dump({code: sorted(names) for code, names in memberships.items()}, stream, ensure_ascii=False)
    os.replace(stream.name, output)
    print(f"已更新 {len(memberships)} 只股票的概念归属")


if __name__ == "__main__":
    main()
