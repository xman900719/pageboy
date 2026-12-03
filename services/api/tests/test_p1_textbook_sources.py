"""教材索引来源契约测试；不读取私有PDF，不写入开发数据库。"""
import re
from collections import Counter
from pathlib import Path
import json


PROJECT_ROOT = Path(__file__).resolve().parents[3]
INDEX_PATH = PROJECT_ROOT / "contracts/ethics_textbook_index.json"


def test_verified_lesson_and_section_coverage_has_auditable_sources():
    index = json.loads(INDEX_PATH.read_text())
    books = {book["id"]: book for book in index["books"]}
    assert len(books) == 6
    assert Counter(entry["book_id"] for entry in index["entries"]) == {
        "ethics-pep-approved2024-g7-upper": 39,
        "ethics-pep-approved2024-g7-lower": 37,
        "ethics-pep-approved2024-g8-upper": 37,
        "ethics-pep-approved2024-g8-lower": 46,
        "ethics-pep-approved2024-g9-upper": 33,
    }
    assert len({entry["id"] for entry in index["entries"]}) == 192
    for entry in index["entries"]:
        book = books[entry["book_id"]]
        assert entry["review_status"] == "approved"
        assert entry["knowledge_codes"] == []
        assert entry["knowledge_mapping_status"] == "unmapped_no_reviewed_ethics_knowledge_nodes"
        assert entry["source_sha256"] == book["source_sha256"]
        assert re.fullmatch(r"[0-9a-f]{64}", entry["source_sha256"])
        assert entry["source_sha256"] in entry["source"]
        evidence = entry["verification"]
        assert evidence["body_pdf_page"] == entry["pdf_page"]
        assert evidence["printed_start_page"] == entry["page"]
        assert 1 <= evidence["toc_pdf_page"] < entry["pdf_page"] <= book["pdf_page_count"]
        assert evidence["owner_manual_acceptance"] == "pending"


def test_formal_textbook_status_and_future_update_entry():
    index = json.loads(INDEX_PATH.read_text())
    books = {book["id"]: book for book in index["books"]}

    g7 = books["ethics-pep-approved2024-g7-upper"]
    assert g7["source_filename"].endswith(".pdf")

    g8 = books["ethics-pep-approved2024-g8-lower"]
    assert g8["textbook_type"] == "义务教育教科书"
    assert "正式义务教育教科书" in g8["source_review"]["usage"]
    assert "仅供个人学习使用" in g8["source_review"]["usage"]
    assert "培训资料" not in g8["source_review"]["usage"]
    assert len([e for e in index["entries"] if e["book_id"] == g8["id"]]) == 46

    g9u = books["ethics-pep-approved2024-g9-upper"]
    assert len([e for e in index["entries"] if e["book_id"] == g9u["id"]]) == 33
    assert g9u["missing_source_parts"] == ["版权页（ISBN、版次、印次未核实）"]

    g9l = books["ethics-pep-approved2024-g9-lower"]
    assert g9l["review_status"] == "not_published_owner_reported"
    assert g9l["index_status"] == "awaiting_original_material"
    assert "尚未出版" in g9l["source"]
    assert not any(e["book_id"] == g9l["id"] for e in index["entries"])
    assert not any("九年级下册" in str(item) for item in index["missing_materials"])

    ui_text = (PROJECT_ROOT / "apps/web/src/components/TextbookIndexPanel.vue").read_text()
    assert "教材更新入口" in ui_text
    assert "正式出版后开放" in ui_text
    assert "review_status === 'not_published_owner_reported'" in ui_text

    assert all(book["isbn"] is book["edition"] is book["printing"] is None
               for book in books.values())

def test_old_index_and_stable_entry_ids_are_preserved():
    index = json.loads(INDEX_PATH.read_text())
    old = index["historical_versions"][0]
    current = {e["id"]: e for e in index["entries"]}
    assert len(old["entries"]) == 146
    for entry in old["entries"]:
        assert entry["id"] in current
        assert current[entry["id"]]["chapter"] == entry["chapter"]
        assert current[entry["id"]]["page"] == entry["page"]
    assert old["books"][0]["source_sha256"] != index["books"][0]["source_sha256"]


def test_scan_pdf_physical_page_is_verified_per_entry_not_a_blanket_offset():
    index = json.loads(INDEX_PATH.read_text())
    entries = [entry for entry in index["entries"] if entry["book_id"].endswith("g9-upper")]
    assert {entry["pdf_page"] for entry in entries if entry["page"] == 2} == {6}
    assert {entry["pdf_page"] for entry in entries if entry["page"] == 7} == {12}
    assert {entry["pdf_page"] for entry in entries if entry["page"] == 101} == {106}


def test_g9_upper_content_index_is_complete_but_copyright_metadata_is_pending():
    index = json.loads(INDEX_PATH.read_text())
    book = next(b for b in index["books"] if b["id"].endswith("g9-upper"))
    assert book["source_completeness"] == "incomplete"
    assert book["missing_source_parts"] == ["版权页（ISBN、版次、印次未核实）"]
    assert len([e for e in index["entries"]
                if e["book_id"] == book["id"] and e["review_status"] == "approved"]) == 33
