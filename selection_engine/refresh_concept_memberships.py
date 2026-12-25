"""Build the concept membership snapshot from Eastmoney via AkShare."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import akshare as ak


def main():
    output = Path(os.getenv("CONCEPT_MEMBERSHIPS_FILE", "/data/concept-memberships.json"))
    memberships = {}
    boards = ak.stock_board_concept_name_em()
    if boards.empty:
        raise RuntimeError("概念板块列表为空")
    for name, board in boards[["板块名称", "板块代码"]].drop_duplicates().itertuples(index=False, name=None):
        stocks = ak.stock_board_concept_cons_em(symbol=board)
        if stocks.empty:
            raise RuntimeError(f"概念成分为空: {name}")
        for code in stocks["代码"].dropna().astype(str):
            if code.isdigit() and len(code) <= 6:
                memberships.setdefault(code.zfill(6), set()).add(name)
    if not memberships:
        raise RuntimeError("没有有效的概念成分")
    output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, delete=False) as stream:
        json.dump({code: sorted(names) for code, names in memberships.items()}, stream, ensure_ascii=False)
    os.replace(stream.name, output)
    print(f"已更新 {len(memberships)} 只股票的概念归属")


if __name__ == "__main__":
    main()
