"""Convert parser-provided HTML/Markdown tables into addressable cells."""
from __future__ import annotations

import re
from html.parser import HTMLParser


class TableHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows: list[list[dict]] = []
        self.row: list[dict] | None = None
        self.cell: dict | None = None
        self.in_table = False
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.depth += 1
            self.in_table = self.depth == 1
        elif self.in_table and tag == "tr":
            self.row = []
        elif self.in_table and tag in ("td", "th") and self.row is not None:
            attributes = dict(attrs)
            self.cell = {"text": "", "header": tag == "th",
                         "rowspan": max(1, min(100, int(attributes.get("rowspan") or 1))),
                         "colspan": max(1, min(100, int(attributes.get("colspan") or 1)))}
        elif self.cell is not None and tag == "br":
            self.cell["text"] += "\n"

    def handle_data(self, data):
        if self.cell is not None:
            self.cell["text"] += data

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self.cell is not None and self.row is not None:
            self.cell["text"] = re.sub(r"\s+", " ", self.cell["text"]).strip()
            self.row.append(self.cell)
            self.cell = None
        elif tag == "tr" and self.row is not None:
            if self.row:
                self.rows.append(self.row)
            self.row = None
        elif tag == "table" and self.depth:
            self.depth -= 1
            self.in_table = self.depth > 0


def parse_rows(text: str) -> list[list[dict]]:
    if "<table" in text.lower():
        parser = TableHTML()
        parser.feed(text)
        return parser.rows
    lines = [line.strip().strip("|") for line in text.splitlines() if "|" in line]
    rows = []
    for line in lines:
        fields = [item.strip() for item in line.split("|")]
        if all(re.fullmatch(r":?-{3,}:?", f) for f in fields):
            continue
        rows.append([{"text": f, "header": len(rows) == 0,
                      "rowspan": 1, "colspan": 1} for f in fields])
    return rows


def extract_cells(text: str, source: dict) -> list[dict]:
    rows = parse_rows(text)
    if not rows:
        raise ValueError("解析结果没有 HTML/Markdown 表格结构，需要人工录入单元格")
    occupied: set[tuple[int, int]] = set()
    cells = []
    for row_no, row in enumerate(rows):
        column_no = 0
        for entry in row:
            while (row_no, column_no) in occupied:
                column_no += 1
            span_r, span_c = entry["rowspan"], entry["colspan"]
            for r in range(row_no, row_no + span_r):
                for c in range(column_no, column_no + span_c):
                    occupied.add((r, c))
            cells.append({"cell_id": f"r{row_no}c{column_no}",
                          "row": row_no, "column": column_no,
                          "rowspan": span_r, "colspan": span_c,
                          "raw": entry["text"], "source": source,
                          "is_header": entry["header"]})
            column_no += span_c
    for cell in cells:
        if cell["is_header"]:
            cell["row_header"] = []
            cell["column_header"] = []
        else:
            cell["row_header"] = [x["raw"] for x in cells
                                  if x["row"] == cell["row"] and x["column"] < cell["column"]
                                  and x["raw"]]
            cell["column_header"] = [x["raw"] for x in cells
                                     if x["is_header"] and x["column"] <= cell["column"] < x["column"] + x["colspan"]
                                     and x["row"] < cell["row"] and x["raw"]]
    for cell in cells:
        cell.pop("is_header")
    return cells
