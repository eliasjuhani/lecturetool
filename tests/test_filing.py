"""Which course a lecture is filed under, and the file it is written to."""
import json

import notes
from conftest import write_page, write_run


def test_lecture_hall_is_not_a_course():
    # lecture capture names recordings after the hall: two courses shared LS104 and got mixed
    assert notes.course_key("Lecture Thu 3.9.2026 LS104") == ""
    assert notes.course_key("Luennot To 3.9.2026 LS104") == ""
    assert notes.course_key("Signal processing ls104") == ""


def test_real_course_codes_are_found():
    assert notes.course_key("CSE.SIG.100 Johdatus signaalinkäsittelyyn (2026-2027)") == "CSE.SIG.100"
    assert notes.course_key("DSC.ML.100 · Lecture 3") == "DSC.ML.100"
    assert notes.course_key("MATH-01100 Matematiikka") == "MATH-01100"
    assert notes.course_key("SIG-11007 Introduction") == "SIG-11007"
    assert notes.course_key("Mon 14.9.2026") == ""          # a date is not a course number


def test_a_code_typed_by_hand_is_kept_even_if_it_looks_like_a_room():
    assert notes.course_key("LS104", rooms=True) == "LS104"
    args = type("A", (), {"course_key": "LS104"})()
    assert notes.lecture_course_key(args, {"title": "whatever"}) == "LS104"
    args.course_key = ""                                   # chosen: no course at all
    assert notes.lecture_course_key(args, {"title": "DSC.ML.100 lecture"}) == ""


def test_folder_mapping_decides_the_course(home):
    out = home / "lectures"
    info = {"channel": "Luennot syksy", "title": "Luennot To 3.9.2026 LS104"}
    args = type("A", (), {})()
    assert notes.lecture_course_key(args, info, out=out) == ""
    notes.map_folder(out, "Luennot  syksy", "CSE.SIG.100")          # spacing and case don't matter
    assert notes.folder_course(out, "luennot syksy") == "CSE.SIG.100"
    assert notes.lecture_course_key(args, info, out=out) == "CSE.SIG.100"


def test_a_guess_never_replaces_a_confirmed_mapping(home):
    out = home / "lectures"
    notes.map_folder(out, "Kansio", "CSE.SIG.100")
    assert notes.map_folder(out, "Kansio", "DSC.ML.100", auto=True) is False
    assert notes.folder_course(out, "Kansio") == "CSE.SIG.100"


def test_pages_filed_under_a_room_move_to_their_folders_course(home):
    out = home / "lectures"
    write_run(home, "rec-1", channel="Luennot", title="Luennot To 3.9.2026 LS104")
    page = write_page(out, "luennot-to-392026-ls104", rid="rec-1", courseKey="LS104",
                      group="Luennot", course="LS104 · Luento 2")
    assert notes.page_course(out, page) == ""                         # no longer the hall
    notes.map_folder(out, "Luennot", "CSE.SIG.100")
    assert notes.page_course(out, page) == "CSE.SIG.100"
    (f, d), = notes.read_pages(out)
    assert d["courseKey"] == "CSE.SIG.100"


def test_refile_dry_run_changes_nothing_and_apply_saves(home, capsys):
    out = home / "lectures"
    (out / "courses").mkdir()
    (out / "courses" / "LS104.json").write_text(json.dumps({"course": "LS104", "concepts": []}), encoding="utf-8")
    write_run(home, "rec-1", channel="CSE.SIG.100 Johdatus", title="Luennot To 3.9.2026 LS104")
    write_page(out, "a", rid="rec-1", courseKey="LS104", group="CSE.SIG.100 Johdatus")
    notes.refile(out, apply=False)
    assert json.loads((out / "a.json").read_text(encoding="utf-8"))["courseKey"] == "LS104"
    assert "LS104 -> CSE.SIG.100" in capsys.readouterr().out
    notes.refile(out, apply=True)
    assert json.loads((out / "a.json").read_text(encoding="utf-8"))["courseKey"] == "CSE.SIG.100"
    assert not (out / "courses" / "LS104.json").exists()               # the hall's knowledge moved aside
    assert (out / "courses" / "LS104.json.room-bak").exists()


def test_course_file_never_leaves_the_courses_folder(tmp_path):
    for key in ("..\\..\\evil", "../../evil", "..", "", "a/b"):
        f = notes.course_file(tmp_path, key)
        assert f.parent == tmp_path / "courses", key
    assert notes.course_file(tmp_path, "CSE.SIG.100").name == "CSE.SIG.100.json"


def test_two_recordings_with_the_same_title_get_two_files(home):
    out = home / "lectures"
    run_a = write_run(home, "aaaaaaaa-1111", title="Luento 7")
    assert notes.page_stem(out, {"id": "aaaaaaaa-1111", "title": "Luento 7"}, run_a) == "luento-7"
    write_page(out, "luento-7", title="Luento 7", rid="aaaaaaaa-1111")
    run_b = write_run(home, "bbbbbbbb-2222", title="Luento 7")
    assert notes.page_stem(out, {"id": "bbbbbbbb-2222", "title": "Luento 7"}, run_b) == "luento-7-bbbbbbbb"
    # the first recording keeps its file, even after Panopto renames it
    assert notes.page_stem(out, {"id": "aaaaaaaa-1111", "title": "Renamed"}, run_a) == "luento-7"


def test_long_titles_sharing_60_characters_do_not_collide(home):
    out = home / "lectures"
    long = "Johdatus signaalinkäsittelyyn ja näytteenottoteoreemaan hyvin pitkä otsikko"
    write_page(out, notes.slug(long + " osa 1"), rid="r1")
    stem = notes.page_stem(out, {"id": "r2", "title": long + " osa 2"}, write_run(home, "r2"))
    assert stem != notes.slug(long + " osa 1")


def test_chapters_sort_naturally_and_by_recording_date(home):
    out = home / "lectures"
    for stem, title, rid in (("l10", "Luento 10", "r10"), ("l2", "Luento 2", "r2"), ("l9", "Luento 9", "r9")):
        write_page(out, stem, title=title, rid=rid, courseKey="CSE.SIG.100", courseKeySet=True)
    assert [c["title"] for c in notes.course_chapters(out, "CSE.SIG.100")] == ["Luento 2", "Luento 9", "Luento 10"]
    # a real recording date beats the title order
    write_run(home, "r10", timestamp=1_756_000_000)                     # August 2025
    chapters = notes.course_chapters(out, "CSE.SIG.100")
    assert chapters[0]["title"] == "Luento 10" and chapters[0]["n"] == 1


def test_library_numbers_chapters_the_same_way(home):
    out = home / "lectures"
    for stem, title, rid in (("l10", "Luento 10", "r10"), ("l2", "Luento 2", "r2")):
        write_page(out, stem, title=title, rid=rid, courseKey="CSE.SIG.100", courseKeySet=True)
    notes.write_index(out)
    html = (out / "index.html").read_text(encoding="utf-8")
    assert html.index("Luento 2") < html.index("Luento 10")


def test_a_recording_called_index_does_not_replace_the_library(home):
    out = home / "lectures"
    assert notes.page_stem(out, {"id": "abcdef12-x", "title": "Index"}, write_run(home, "abcdef12-x")) == "index-abcdef12"
    assert notes.page_stem(out, {"id": "abcdef12-x", "title": "Exam CSE.SIG.100"},
                           write_run(home, "abcdef12-x")).startswith("exam-csesig100-")
    write_page(out, "exam-csesig100", rid="exam-CSE.SIG.100", exam=True)
    assert notes.page_stem(out, {"id": "exam-cse.sig.100", "title": "x"}, write_run(home, "q")) == "x"
