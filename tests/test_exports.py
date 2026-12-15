import sys
import uuid
import zipfile
from pathlib import Path
from types import SimpleNamespace

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "services" / "api"))


def test_export_cells_escape_formula_prefixes():
    from app.exports import safe_cell

    assert safe_cell("=SUM(A1)") == "'=SUM(A1)"
    assert safe_cell("+1") == "'+1"
    assert safe_cell("-5") == "'-5"
    assert safe_cell("@cmd") == "'@cmd"
    assert safe_cell("normal") == "normal"
    assert safe_cell(None) == ""


def test_export_xlsx_and_csv_are_text_safe(tmp_path):
    from app.exports import _write_csv, _write_xlsx

    headers = ["值"]
    rows = [["=1+1"], ["-5"], ["normal"]]
    xlsx_path = tmp_path / "sample.xlsx"
    csv_path = tmp_path / "sample.csv"
    _write_xlsx(xlsx_path, headers, rows)
    _write_csv(csv_path, headers, rows)

    workbook = load_workbook(xlsx_path)
    sheet = workbook.active
    assert sheet["A1"].value == "值"
    assert sheet["A2"].value == "'=1+1"
    assert sheet["A3"].value == "'-5"
    assert sheet["A2"].number_format == "@"
    assert csv_path.read_bytes().startswith(b"\xef\xbb\xbf")
    csv_text = csv_path.read_text(encoding="utf-8-sig")
    assert "'=1+1" in csv_text
    assert "'-5" in csv_text


def test_export_both_format_is_atomic_zip(tmp_path, monkeypatch):
    from app import exports

    monkeypatch.setattr(exports, "settings", SimpleNamespace(data_root=str(tmp_path)))
    job = SimpleNamespace(id=uuid.uuid4(), type="submissions", format="both")
    file_key, file_name = exports.write_export_file(job, ["h"], [["=1"], ["x"]])
    assert file_key == file_name
    assert file_name.endswith(".zip")
    archive = tmp_path / "exports" / str(job.id) / file_name
    assert archive.is_file()
    with zipfile.ZipFile(archive) as zf:
        names = set(zf.namelist())
    assert len(names) == 2
    assert any(name.endswith(".xlsx") for name in names)
    assert any(name.endswith(".csv") for name in names)
    assert not list((tmp_path / "exports" / str(job.id)).glob("*.tmp"))
