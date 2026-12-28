"""Phụ đề SRT → từng câu để tạo voice trên ElevenLabs (user, 2026-12-23).

Kiểm tra format (khối số thứ tự / thời gian / lời, nhãn [cảm xúc/hành động]); mỗi câu
một file mp3 đánh số theo câu (``video/1.mp3``) để hậu kỳ.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

# The user's cap per generation (a free account has 10,000 credits).
LIMIT = 10000

_TIME = r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})"
_TIMING = re.compile(rf"^{_TIME}\s*-->\s*{_TIME}(?:\s.*)?$")
_FORMATTING = re.compile(r"</?[a-zA-Z][^>]*>")  # <i>, <b>, <font ...>: not read aloud
_TAGS = re.compile(r"\[[^\[\]]*\]")


@dataclass(frozen=True)
class Cue:
    index: int
    text: str


@dataclass(frozen=True)
class Part:
    index: int  # cue number in the subtitle file
    text: str
    path: Path


def _ms(h: str, m: str, s: str, ms: str) -> int:
    return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms)


def _tags_ok(text: str) -> bool:
    tags = _TAGS.findall(text)
    rest = _TAGS.sub("", text)
    return "[" not in rest and "]" not in rest and all(tag[1:-1].strip() for tag in tags)


def parse_srt(content: str) -> tuple[list[Cue], list[str]]:
    """(các câu, lỗi). Hai kiểu: SRT chuẩn (số thứ tự + thời gian, câu nhiều dòng gộp làm một)
    hoặc văn bản thường (mỗi dòng một câu). Câu đánh số theo thứ tự trong file, không theo số ghi sẵn."""
    blocks = [b for b in re.split(r"\n\s*\n", content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").strip())
              if b.strip()]
    if not blocks:
        return [], ["File phụ đề trống."]
    cues: list[Cue] = []
    errors: list[str] = []
    for block in blocks:
        lines = [line.strip() for line in block.split("\n")]
        label = f"Câu {len(cues) + 1}"
        if lines[0].isdigit() and len(lines) > 1:
            lines = lines[1:]  # SRT number: only the order counts
            if not _TIMING.match(lines[0]):
                errors.append(f"{label}: dòng thời gian sai, cần dạng 00:00:01,000 --> 00:00:03,000.")
                continue
        timing = _TIMING.match(lines[0])
        if timing:
            if _ms(*timing.groups()[4:]) < _ms(*timing.groups()[:4]):
                errors.append(f"{label}: thời gian kết thúc trước thời gian bắt đầu.")
            texts = [" ".join(lines[1:])]  # SRT cue: wrapped lines are one sentence
        else:
            texts = lines  # plain text: one sentence per line
        for text in texts:
            text = re.sub(r"\s+", " ", _FORMATTING.sub("", text)).strip()
            text = re.sub(r"\s*\|$", "", text)  # voice files end each sentence with " |": a separator, not speech
            label = f"Câu {len(cues) + 1}"
            if not text:
                errors.append(f"{label}: không có lời.")
            elif not _tags_ok(text):
                errors.append(f"{label}: nhãn cảm xúc/hành động hỏng (thiếu [ hoặc ], hoặc nhãn rỗng/lồng nhau): \"{text}\"")
            cues.append(Cue(len(cues) + 1, text))
    return cues, errors


def plan_parts(srt: Path, limit: int = LIMIT) -> tuple[list[Part], list[str]]:
    """(một đoạn cho mỗi câu, lỗi). Mp3 nằm trong thư mục mới cạnh file phụ đề: video.srt -> video/1.mp3."""
    try:
        content = srt.read_bytes().decode("utf-8-sig")
    except UnicodeDecodeError:
        return [], ["File phụ đề không phải UTF-8: lưu lại file dạng UTF-8 rồi chọn lại."]
    except OSError as error:
        return [], [f"Không đọc được file phụ đề: {error}"]
    cues, errors = parse_srt(content)
    errors += [f"Câu {c.index} dài {len(c.text)} ký tự, vượt giới hạn {limit} của một lần tạo: tách câu này trong file phụ đề."
               for c in cues if len(c.text) > limit]
    if errors:
        return [], errors
    folder = srt.with_suffix("")
    return [Part(c.index, c.text, folder / f"{c.index}.mp3") for c in cues], []


def split_text_to_sentences(raw: str) -> list[str]:
    """Tách đoạn văn bản dán tay thành từng câu nhỏ (mỗi dòng 1 câu) để render từng file mp3."""
    lines: list[str] = []
    for paragraph in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        text = re.sub(r"\s+", " ", paragraph).strip()
        if not text:
            continue
        # Tách sau dấu kết câu (. ! ?) hoặc sau (... / …) khi câu sau viết hoa/có nhãn [tag].
        parts = re.split(
            r"(?:(?<!\.\.)(?<=[.!?])\s+|(?<=\.\.\.)\s+(?=[A-ZÀ-Ỹ\[])|(?<=…)\s+(?=[A-ZÀ-Ỹ\[]))",
            text,
        )
        for part in parts:
            cleaned = part.strip()
            if cleaned:
                lines.append(cleaned)
    return lines


def _split_long_sentence(sentence: str, max_chars: int) -> list[str]:
    """Cắt câu quá dài vượt ``max_chars`` theo dấu phẩy/chấm phẩy hoặc khoảng trắng."""
    if len(sentence) <= max_chars:
        return [sentence]
    chunks: list[str] = []
    rest = sentence
    while len(rest) > max_chars:
        window = rest[:max_chars]
        cut = max(window.rfind(", "), window.rfind("; "), window.rfind(": "), window.rfind(" — "))
        if cut < max_chars // 3:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = max_chars
        else:
            cut += 1  # giữ dấu câu ở cuối vế trước
        chunks.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        chunks.append(rest)
    return [c for c in chunks if c]


def chunk_text(raw: str, max_chars: int = 0) -> list[str]:
    """Cắt văn bản thành danh sách các lần tạo.

    ``max_chars <= 0``: mỗi câu nhỏ một lần tạo (1 câu = 1 file mp3).
    ``max_chars > 0``: gộp các câu liên tiếp sao cho mỗi lần tạo ``<= max_chars`` ký tự.
    """
    sentences = split_text_to_sentences(raw)
    if max_chars <= 0:
        return sentences
    chunks: list[str] = []
    current = ""
    for sentence in sentences:
        for piece in _split_long_sentence(sentence, max_chars):
            if not current:
                current = piece
            elif len(current) + 1 + len(piece) <= max_chars:
                current = f"{current} {piece}"
            else:
                chunks.append(current)
                current = piece
    if current:
        chunks.append(current)
    return chunks


AUTO_TAG_STYLES = (
    "Tự động theo nội dung",
    "Kinh dị / Bí ẩn",
    "Kể chuyện / Tâm sự",
    "Viral / Phấn khích",
)

_LEADING_TAG = re.compile(r"^\s*\[[^\[\]]+\]\s*")
_TAG_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("gasp", re.compile(r"\b(bất ngờ|đột nhiên|bỗng nhiên|bỗng dưng|giật mình|kinh hoàng|sững sờ|hốt hoảng|không thể tin|chết lặng|shock|suddenly)\b", re.I)),
    ("whispers", re.compile(r"\b(thì thầm|bí mật|đáng sợ|không ai biết|bóng tối|lạnh gáy|rùng mình|ám ảnh|ma quái|lặng lẽ|im lặng|kỳ lạ|rợn người|whisper|secret|creepy)\b", re.I)),
    ("curious", re.compile(r"(\?\s*$|\b(tại sao|vì sao|có bao giờ|liệu rằng|phải chăng|ai biết|tự hỏi|như thế nào|là gì|why|wonder)\b)", re.I)),
    ("sighs", re.compile(r"\b(thở dài|mệt mỏi|cô đơn|đau đớn|nước mắt|mất mát|tiếc nuối|thất vọng|trống rỗng|buồn bã|kiệt sức|chán nản|sigh|tired|lonely)\b", re.I)),
    ("serious", re.compile(r"\b(sự thật|nghiêm trọng|cảnh báo|nguy hiểm|hậu quả|đừng bao giờ|tuyệt đối|vấn đề|bắt buộc|thừa nhận|đáng tiếc|warning|serious|truth)\b", re.I)),
    ("warmly", re.compile(r"\b(đừng vội|yêu thương|ấm áp|mỉm cười|bình yên|cảm ơn|hạnh phúc|dịu dàng|tha thứ|trân trọng|chữa lành|hy vọng|warm|smile|gentle)\b", re.I)),
    ("excited", re.compile(r"(!\s*$|\b(tuyệt vời|bùng nổ|thành công|chiến thắng|đỉnh cao|phi thường|không ngờ tới|kỳ diệu|bước tiến|amazing|incredible)\b)", re.I)),
    ("confident", re.compile(r"\b(chắc chắn|khẳng định|bắt đầu lại|quyết tâm|làm chủ|bạn có thể|đứng dậy|vững tin|không gì cản|confident|definitely)\b", re.I)),
    ("thoughtful", re.compile(r"\b(mỗi sáng|đôi khi|có lẽ|nhớ lại|ngày xưa|suy nghĩ|trầm ngâm|những năm tháng|thời gian trôi|cuộc sống|perhaps|sometimes|remember)\b", re.I)),
)
_STYLE_DEFAULT_TAG = {
    "Tự động theo nội dung": "",
    "Kinh dị / Bí ẩn": "tense",
    "Kể chuyện / Tâm sự": "softly",
    "Viral / Phấn khích": "confident",
}


def strip_tags(raw: str) -> str:
    """Xóa mọi nhãn ``[cảm xúc]`` khỏi từng dòng văn bản."""
    out: list[str] = []
    for line in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        cleaned = re.sub(r"\s+", " ", _TAGS.sub("", line)).strip()
        if cleaned:
            out.append(cleaned)
    return "\n".join(out)


def auto_tag_line(line: str, style: str = AUTO_TAG_STYLES[0]) -> str:
    """Gắn nhãn cảm xúc Eleven v4 (vd. ``[whispers]``) vào đầu câu nếu chưa có nhãn."""
    text = re.sub(r"\s+", " ", line).strip()
    if not text or _LEADING_TAG.match(text):
        return text
    for tag, pattern in _TAG_RULES:
        if pattern.search(text):
            if style == "Kinh dị / Bí ẩn" and tag in {"warmly", "excited"}:
                tag = "tense"
            return f"[{tag}] {text}"
    default_tag = _STYLE_DEFAULT_TAG.get(style, "")
    return f"[{default_tag}] {text}" if default_tag and len(text) >= 18 else text


def auto_tag_lines(lines: list[str], style: str = AUTO_TAG_STYLES[0]) -> list[str]:
    return [auto_tag_line(line, style) for line in lines if line.strip()]
