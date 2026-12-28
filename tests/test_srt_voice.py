import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from srt_voice import (
    Part,
    auto_tag_line,
    auto_tag_lines,
    chunk_text,
    parse_srt,
    plan_parts,
    split_text_to_sentences,
    strip_tags,
)

GOOD = """1
00:00:01,000 --> 00:00:03,500
[whispers] Và điều đáng sợ nhất là...

2
00:00:03,600 --> 00:00:05,000
[long pause]

3
00:00:05,100 --> 00:00:08,000
[warmly] Nhưng đừng vội trách bản thân.
Không ai sinh ra đã hoàn hảo.
"""


def test_parse_valid_subtitle_with_tags():
    cues, errors = parse_srt(GOOD)
    assert errors == []
    assert [c.index for c in cues] == [1, 2, 3]
    assert cues[0].text == "[whispers] Và điều đáng sợ nhất là..."
    assert cues[1].text == "[long pause]"
    # Wrapped lines of one cue become one line: one cue = one line in the editor.
    assert cues[2].text == "[warmly] Nhưng đừng vội trách bản thân. Không ai sinh ra đã hoàn hảo."


def test_parse_accepts_bom_crlf_and_formatting_tags():
    cues, errors = parse_srt("\ufeff" + GOOD.replace("\n", "\r\n").replace("[long pause]", "<i>[long pause]</i>"))
    assert errors == [] and cues[1].text == "[long pause]"


@pytest.mark.parametrize("text, fragment", [
    ("", "trống"),
    ("1\n00:00:01,000 00:00:02,000\nXin chào\n", "thời gian"),
    ("1\n00:00:03,000 --> 00:00:02,000\nXin chào\n", "kết thúc trước"),
    ("1\n00:00:01,000 --> 00:00:02,000\n\n", "không có lời"),
    ("1\n00:00:01,000 --> 00:00:02,000\n[whispers Xin chào\n", "nhãn"),
    ("1\n00:00:01,000 --> 00:00:02,000\nXin chào] bạn\n", "nhãn"),
    ("1\n00:00:01,000 --> 00:00:02,000\n[] Xin chào\n", "nhãn"),
    ("1\n00:00:01,000 --> 00:00:02,000\n[[sad]] Xin chào\n", "nhãn"),
])
def test_parse_reports_format_errors(text, fragment):
    cues, errors = parse_srt(text)
    assert errors and any(fragment in e for e in errors), errors


# The user's file (2026-12-23): one sentence per line, blank lines between, no numbers or timings.
PLAIN = ("[curious] Có bao giờ bạn tự hỏi...\r\n\r\n[thoughtful] Mỗi sáng thức dậy.\r\n\r\n"
         "[short pause]\r\n\r\nĐôi khi, vấn đề không nằm ở việc bạn chưa đủ cố gắng.")


def test_parse_plain_lines_numbered_by_order():
    cues, errors = parse_srt(PLAIN)
    assert errors == []
    assert [(c.index, c.text) for c in cues] == [
        (1, "[curious] Có bao giờ bạn tự hỏi..."), (2, "[thoughtful] Mỗi sáng thức dậy."),
        (3, "[short pause]"), (4, "Đôi khi, vấn đề không nằm ở việc bạn chưa đủ cố gắng.")]


def test_parse_plain_lines_without_blank_lines_are_separate_cues():
    cues, errors = parse_srt("[sighs] Một.\nHai.\n\nBa.\n")
    assert errors == [] and [(c.index, c.text) for c in cues] == [(1, "[sighs] Một."), (2, "Hai."), (3, "Ba.")]


def test_srt_numbers_are_not_checked_only_the_order_counts():
    cues, errors = parse_srt("5\n00:00:01,000 --> 00:00:02,000\nA\n\n9\n00:00:03,000 --> 00:00:04,000\nB\n")
    assert errors == [] and [(c.index, c.text) for c in cues] == [(1, "A"), (2, "B")]


def test_plain_line_with_a_broken_tag_is_named_by_its_order():
    _, errors = parse_srt(PLAIN.replace("[short pause]", "[short pause"))
    assert errors and errors[0].startswith("Câu 3: nhãn")


def test_errors_name_the_cue():
    _, errors = parse_srt(GOOD.replace("[warmly]", "[warmly"))
    assert errors == ["Câu 3: nhãn cảm xúc/hành động hỏng (thiếu [ hoặc ], hoặc nhãn rỗng/lồng nhau): "
                      "\"[warmly Nhưng đừng vội trách bản thân. Không ai sinh ra đã hoàn hảo.\""]


def test_plan_one_mp3_per_cue_in_a_folder_named_after_the_subtitle(tmp_path):
    srt = tmp_path / "video.srt"
    srt.write_text(GOOD, encoding="utf-8")
    parts, errors = plan_parts(srt)
    assert errors == []
    folder = tmp_path / "video"  # new folder next to the subtitle, files 1.mp3, 2.mp3, ...
    assert parts == [
        Part(1, "[whispers] Và điều đáng sợ nhất là...", folder / "1.mp3"),
        Part(2, "[long pause]", folder / "2.mp3"),
        Part(3, "[warmly] Nhưng đừng vội trách bản thân. Không ai sinh ra đã hoàn hảo.", folder / "3.mp3"),
    ]
    assert not folder.exists()  # only checking: the folder is made when voicing starts


def test_plan_rejects_a_cue_longer_than_one_generation(tmp_path):
    srt = tmp_path / "video.srt"
    srt.write_text(GOOD, encoding="utf-8")
    parts, errors = plan_parts(srt, limit=40)
    assert parts == [] and errors == ["Câu 3 dài 69 ký tự, vượt giới hạn 40 của một lần tạo: tách câu này trong file phụ đề."]


def test_plan_reports_unreadable_file(tmp_path):
    bad = tmp_path / "bad.srt"
    bad.write_bytes(b"\xff\xfe\x00broken")
    parts, errors = plan_parts(bad)
    assert parts == [] and errors and "UTF-8" in errors[0]


def test_voice_file_with_bar_separators():
    # The user's voice file (02-VOICE-*.txt, 2026-12-26): one sentence per line ending in " |",
    # last line without it. The bar is a separator, not something to read aloud.
    cues, errors = parse_srt("Mẹ bạn đã ra khỏi rạp phim. |\nBốn mươi giây sau, bà chạy ngược vào. |\nY hệt cách mẹ làm.\n")
    assert errors == []
    assert [c.text for c in cues] == ["Mẹ bạn đã ra khỏi rạp phim.", "Bốn mươi giây sau, bà chạy ngược vào.",
                                      "Y hệt cách mẹ làm."]


def test_plan_accepts_txt_and_names_folder_after_it(tmp_path):
    txt = tmp_path / "02-VOICE-suat-chieu-cuoi.txt"
    txt.write_text("Câu một. |\nCâu hai.", encoding="utf-8")
    parts, errors = plan_parts(txt)
    assert errors == [] and [p.path for p in parts] == [
        tmp_path / "02-VOICE-suat-chieu-cuoi" / "1.mp3", tmp_path / "02-VOICE-suat-chieu-cuoi" / "2.mp3"]
    assert parts[0].text == "Câu một."


def test_split_and_chunk_text_modes():
    raw = "Có bao giờ bạn tự hỏi? Đêm nay rất kỳ lạ! Mọi thứ yên lặng... rồi gió nổi lên."
    sentences = split_text_to_sentences(raw)
    assert sentences == [
        "Có bao giờ bạn tự hỏi?",
        "Đêm nay rất kỳ lạ!",
        "Mọi thứ yên lặng... rồi gió nổi lên.",
    ]
    assert chunk_text(raw, 0) == sentences
    grouped = chunk_text(raw, 45)
    assert len(grouped) == 2
    assert all(len(g) <= 45 for g in grouped)
    # Single very long sentence still splits cleanly under max_chars.
    long_line = "Một câu rất dài, có dấu phẩy ở giữa, và tiếp tục kéo dài thêm nhiều chữ nữa để kiểm tra cắt."
    parts = chunk_text(long_line, 35)
    assert len(parts) >= 3 and all(len(p) <= 35 for p in parts)


def test_auto_tag_and_strip_tags():
    assert auto_tag_line("Tại sao bạn lại làm vậy?").startswith("[curious] ")
    assert auto_tag_line("Trong bóng tối đáng sợ đó, không ai lên tiếng.").startswith("[whispers] ")
    assert auto_tag_line("Đột nhiên cánh cửa bật mở.").startswith("[gasp] ")
    assert auto_tag_line("Thật mệt mỏi sau một ngày dài.").startswith("[sighs] ")
    # Never double-tag a line that already has a tag.
    assert auto_tag_line("[warmly] Xin chào bạn.") == "[warmly] Xin chào bạn."
    # Horror style falls back to [tense] for neutral long sentences.
    horror = auto_tag_lines(["Bước chân vang lên chậm rãi dọc hành lang cũ kỹ."], "Kinh dị / Bí ẩn")
    assert horror[0].startswith("[tense] ")
    # Strip removes all tags cleanly.
    assert strip_tags("[whispers] Xin chào.\n[curious] Khỏe không?") == "Xin chào.\nKhỏe không?"
