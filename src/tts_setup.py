"""Cấu hình trang Text to Speech của ElevenLabs (user, 2026-12-23).

DOM đo bằng tools/probe_tts*.py (docs/elevenlabs-dom.md). Mỗi script làm một
bước rồi trả JSON {"status": ...}; StepRunner chạy lại tới khi xong, như
vòng đăng nhập. Menu Radix mở bằng pointerdown, slider chỉnh bằng phím.
"""
from __future__ import annotations

import json
from typing import Callable

from PySide6.QtCore import QObject, QTimer, QUrl, Signal

TTS_URL = "https://elevenlabs.io/app/speech-synthesis/text-to-speech"
_TTS_PATH = "/app/speech-synthesis/text-to-speech"
AUTO_LANGUAGE = "Auto (Recommended)"

# Bảng đề xuất của user: (Stability %, Similarity %).
PRESETS: dict[str, tuple[int, int]] = {
    "Kể chuyện, storytelling": (35, 80),
    "Video viral, gây tò mò": (30, 80),
    "Tâm sự, truyền cảm hứng": (35, 85),
    "Review sản phẩm": (45, 80),
    "Kiến thức, giải thích": (50, 85),
    "Tin tức, phân tích": (65, 85),
    "Kể chuyện kinh dị, bí ẩn": (30, 80),
    "Phim tài liệu": (55, 85),
}

# Tên = ô "Language override" trên trang (đo 2026-12-23), đúng tên ElevenLabs dùng.
# ISO code cho tham số required_languages của API shared-voices (picker dùng ja, vi...).
LANGUAGE_CODES: dict[str, str] = {
    "Acehnese": "ace", "Afrikaans": "af", "Amharic": "am", "Antillean Creole": "gcf",
    "Arabic": "ar", "Armenian": "hy", "Assamese": "as", "Asturian": "ast", "Azerbaijani": "az",
    "Balinese": "ban", "Baoulé": "bci", "Bashkir": "ba", "Basque": "eu", "Belarusian": "be",
    "Bengali": "bn", "Betawi": "bew", "Bhili": "bhb", "Bikol": "bik", "Bosnian": "bs",
    "Bulgarian": "bg", "Burmese": "my", "Cantonese": "yue", "Catalan": "ca", "Cebuano": "ceb",
    "Chichewa": "ny", "Chinese": "zh", "Croatian": "hr", "Czech": "cs", "Danish": "da",
    "Dogri": "doi", "Dutch": "nl", "English": "en", "Estonian": "et", "Ewe": "ee", "Fang": "fan",
    "Filipino": "fil", "Finnish": "fi", "French": "fr", "Fula (Pulaar)": "ff", "Galician": "gl",
    "Georgian": "ka", "German": "de", "Greek": "el", "Gujarati": "gu", "Hausa": "ha",
    "Hebrew": "he", "Hindi": "hi", "Hungarian": "hu", "Icelandic": "is", "Ilocano": "ilo",
    "Indonesian": "id", "Irish": "ga", "Italian": "it", "Jamaican Creole": "jam", "Japanese": "ja",
    "Javanese": "jv", "Kabyle": "kab", "Kamba": "kam", "Kannada": "kn", "Kashmiri": "ks",
    "Kazakh": "kk", "Khmer": "km", "Kinyarwanda": "rw", "Kirghiz": "ky", "Konkani": "kok",
    "Korean": "ko", "Lao": "lo", "Latvian": "lv", "Lingala": "ln", "Lithuanian": "lt",
    "Luganda": "lg", "Luhya": "luy", "Luxembourgish": "lb", "Macedonian": "mk", "Makasar": "mak",
    "Malagasy": "mg", "Malay": "ms", "Malayalam": "ml", "Maltese": "mt", "Maori": "mi",
    "Marathi": "mr", "Mongolian": "mn", "Morisyen": "mfe", "Nepali": "ne", "Norwegian": "no",
    "Occitan": "oc", "Odia": "or", "Okinawan": "ryu", "Papiamento": "pap", "Pashto": "ps",
    "Persian": "fa", "Polish": "pl", "Portuguese": "pt", "Punjabi": "pa", "Romanian": "ro",
    "Russian": "ru", "Sasak": "sas", "Serbian": "sr", "Shona": "sn", "Sindhi": "sd",
    "Sinhala": "si", "Slovak": "sk", "Slovenian": "sl", "Somali": "so", "Sorani Kurdish": "ckb",
    "Spanish": "es", "Sukuma": "suk", "Sundanese": "su", "Swahili": "sw", "Swedish": "sv",
    "Tajik": "tg", "Tamil": "ta", "Tatar": "tt", "Telugu": "te", "Thai": "th", "Tibetan": "bo",
    "Tigrinya": "ti", "Tswana": "tn", "Turkish": "tr", "Ukrainian": "uk", "Urdu": "ur",
    "Uyghur": "ug", "Uzbek": "uz", "Vietnamese": "vi", "Welsh": "cy", "Wolof": "wo", "Yoruba": "yo",
    "Zaza": "zza", "Zulu": "zu",
}
LANGUAGES = tuple(LANGUAGE_CODES)


def is_tts_url(url: QUrl) -> bool:
    return url.host().casefold() == "elevenlabs.io" and url.path().startswith(_TTS_PATH)


_HELPERS = r"""
  const txt = (e) => ((e && (e.innerText || e.textContent || e.getAttribute('aria-label'))) || '')
    .replace(/\s+/g, ' ').trim();
  const vis = (e) => { if (!e) return false; const r = e.getBoundingClientRect();
    const s = getComputedStyle(e); return r.width > 0 && r.height > 0 && s.visibility !== 'hidden'; };
  const press = (el) => { const r = el.getBoundingClientRect();
    const o = {bubbles: true, cancelable: true, composed: true, clientX: r.x + r.width / 2,
      clientY: r.y + r.height / 2, button: 0, buttons: 1, pointerId: 1, pointerType: 'mouse', isPrimary: true};
    el.dispatchEvent(new PointerEvent('pointerdown', o)); el.dispatchEvent(new MouseEvent('mousedown', o));
    el.dispatchEvent(new PointerEvent('pointerup', {...o, buttons: 0}));
    el.dispatchEvent(new MouseEvent('mouseup', {...o, buttons: 0}));
    el.dispatchEvent(new MouseEvent('click', {...o, buttons: 0})); };
  const setValue = (field, value) => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(field, value);
    field.dispatchEvent(new Event('input', {bubbles: true}));
    field.dispatchEvent(new Event('change', {bubbles: true})); };
  const selector = () => document.querySelector('[data-testid="tts-voice-selector"]');
  // The voice picker; in a narrow window the settings panel is a role=dialog drawer too.
  const dialog = () => [...document.querySelectorAll('[role=dialog]')].find((d) => vis(d) &&
    [...d.querySelectorAll('h2')].some((h) => txt(h) === 'Select a voice')) || null;
  // Narrow window: the settings panel hides behind the "Settings" tab button.
  const openPanel = () => { const t = document.querySelector('[data-testid="tts-settings-tab"]');
    if (vis(t)) { press(t); return true; } return false; };
  const escape = () => [document.activeElement, document].forEach((t) => t && t.dispatchEvent(
    new KeyboardEvent('keydown', {key: 'Escape', bubbles: true})));
  const tab = (dlg, name) => [...dlg.querySelectorAll('[role=tab]')].find((t) => txt(t) === name);
"""


def _script(body: str, **values: object) -> str:
    consts = "".join(f"  const {k} = {json.dumps(v, ensure_ascii=False)};\n" for k, v in values.items())
    return "JSON.stringify((() => {\n" + _HELPERS + consts + body + "\n})());"


def settings_script(language: str, stability: int, similarity: int) -> str:
    """Ngôn ngữ ("" = Auto), Stability/Similarity (%), rồi đọc model + audio effects để báo."""
    return _script(r"""
  const slider = (name) => document.querySelector(`[role=slider][aria-label="${name}"]`);
  const st = slider('Stability'), si = slider('Similarity');
  const lang = document.querySelector('[role=combobox][aria-label="Language override"]');
  const model = document.querySelector('[data-testid="tts-model-selector"]');
  if (!vis(st) || !vis(si) || !model) return {status: openPanel() ? 'panel-opening' : 'loading'};
  if (!lang) {  // some accounts show "Language" as a closed collapsible row: the combobox appears once open
    const row = [...document.querySelectorAll('button[aria-expanded="false"]')].find((b) => vis(b) && /^Language\b/.test(txt(b)));
    if (row) { press(row); return {status: 'language-expanding'}; }
    return {status: 'loading'};
  }
  const wanted = language || autoLanguage;
  if (txt(lang) !== wanted) {
    const options = [...document.querySelectorAll('[role=listbox] [role=option]')].filter(vis);
    if (options.length) {
      const option = options.find((o) => language ? o.getAttribute('aria-label') === language
                                                  : txt(o) === autoLanguage);
      if (!option) return {status: 'language-missing'};
      press(option);
      return {status: 'language-picked'};
    }
    press(lang);
    return {status: 'language-opening'};
  }
  // Radix slider: keys move the thumb; React shows the new value a moment later,
  // so the keys go one at a time and the next step reads the result.
  window.__ttsAdjusting = window.__ttsAdjusting || {};
  for (const [s, target, key] of [[st, stability, 'stability'], [si, similarity, 'similarity']]) {
    const current = Math.round(+s.getAttribute('aria-valuenow') * 100);
    if (current === target) continue;
    if (!window.__ttsAdjusting[key]) {
      window.__ttsAdjusting[key] = true;
      const tick = (n) => {
        const now = Math.round(+s.getAttribute('aria-valuenow') * 100);
        if (now === target || n > 120) { delete window.__ttsAdjusting[key]; return; }
        const far = Math.abs(target - now) >= 10;
        const key2 = now < target ? (far ? 'PageUp' : 'ArrowRight') : (far ? 'PageDown' : 'ArrowLeft');
        s.focus();
        s.dispatchEvent(new KeyboardEvent('keydown', {key: key2, bubbles: true}));
        setTimeout(() => tick(n + 1), 60);
      };
      tick(0);
    }
    return {status: 'adjusting-' + key};
  }
  const fx = [...document.querySelectorAll('button')].find((b) => vis(b) && txt(b) === 'Audio effects');
  if (fx && fx.getAttribute('aria-expanded') !== 'true' && fx.dataset.state !== 'open') {
    press(fx);
    return {status: 'effects-opening'};
  }
  // Effects sit between the "Audio effects" header and "Output Format": only "Add effect" = off.
  const buttons = [...document.querySelectorAll('button')].filter(vis);
  const from = buttons.indexOf(fx), to = buttons.findIndex((b) => txt(b) === 'Output Format');
  const effects = from >= 0 && to > from
    ? buttons.slice(from + 1, to).map(txt).filter((t) => t && t !== 'Add effect') : [];
  return {status: 'settings-done', model: txt(model), effects};
""", language=language, stability=stability, similarity=similarity, autoLanguage=AUTO_LANGUAGE)


# Gắn vào profile (DocumentCreation, MainWorld): nhớ header Authorization mà chính trang
# gửi tới api*.elevenlabs.io, để voice_preload_script gọi API như picker giọng. Token
# chỉ nằm trong trang và chỉ được gửi lại đúng origin API đã ghi.
AUTH_HOOK = r"""(() => { const send = window.fetch;
  window.fetch = function (input, init) {
    try { const url = String((input && input.url) || input);
      const auth = new Headers((init && init.headers) || {}).get('authorization');
      if (auth && /^https:\/\/api(\.[a-z]+)?\.elevenlabs\.io\//.test(url))
        window.__xiAuth = {api: new URL(url).origin, auth}; } catch (e) {}
    return send.apply(this, arguments); }; })()"""


def voice_preload_script(codes: dict[str, str], run_id: str) -> str:
    """Tải sẵn giọng miễn phí cho mọi ngôn ngữ qua API của trang (không đụng giao diện).

    Thư viện: cùng truy vấn picker gửi (shared-voices, required_languages, bỏ giá riêng),
    lấy giọng free_users_allowed. Mặc định: /v1/voices có ngôn ngữ đó trong verified_languages.
    Một lần chạy = một run_id; trang tải lại thì chạy lại từ đầu.
    """
    return _script(r"""
  let job = window.__xiPreload;
  if (!job || job.runId !== runId) {
    const auth = window.__xiAuth;
    if (!auth) return {status: 'waiting-auth'};
    job = window.__xiPreload = {runId, done: 0, voices: {}, failed: [], finished: false};
    (async () => {
      const get = async (path) => {
        const r = await fetch(auth.api + path, {headers: {Authorization: auth.auth}});
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return r.json(); };
      let mine = [];
      try { mine = (await get('/v1/voices')).voices || []; } catch (e) {}
      const queue = Object.entries(codes);
      const worker = async () => {
        for (let item = queue.shift(); item; item = queue.shift()) {
          const [language, code] = item;
          try {
            const page = await get('/v1/shared-voices?include_custom_rates=false&required_languages=' +
              encodeURIComponent(code) + '&sort=trending&page_size=100&page=0');
            job.voices[language] = {
              library: (page.voices || []).filter((v) => v.free_users_allowed).map((v) => v.name.trim()),
              default: mine.filter((v) => (v.verified_languages || []).some((l) => l.language === code))
                .map((v) => v.name.trim())};
          } catch (e) { job.failed.push(language); }
          job.done++;
        } };
      await Promise.all(Array.from({length: 6}, worker));
      job.finished = true;
    })();
  }
  if (!job.finished) return {status: 'preloading', done: job.done};
  return {status: 'preloaded', voices: job.voices, failed: job.failed};
""", codes=codes, runId=run_id)


def voice_resolve_script(voice_id: str, run_id: str) -> str:
    """Tra tên giọng từ Voice ID qua API của trang (My voices / default / Voice Library)."""
    return _script(r"""
  let job = window.__xiResolveVoice;
  if (!job || job.runId !== runId) {
    const auth = window.__xiAuth;
    if (!auth) return {status: 'waiting-auth'};
    job = window.__xiResolveVoice = {runId, finished: false, name: '', source: ''};
    (async () => {
      const get = async (path) => {
        const r = await fetch(auth.api + path, {headers: {Authorization: auth.auth}});
        if (!r.ok) return null;
        return r.json();
      };
      try {
        const mine = await get('/v1/voices/' + encodeURIComponent(voiceId));
        if (mine && typeof mine.name === 'string' && mine.name.trim()) {
          job.name = mine.name.trim();
          job.source = 'mine';
        }
      } catch (e) {}
      if (!job.name) {
        try {
          const shared = await get('/v1/shared-voices?search=' + encodeURIComponent(voiceId) + '&page_size=20');
          const hit = ((shared && shared.voices) || []).find((v) => v && v.voice_id === voiceId && v.name);
          if (hit) {
            job.name = String(hit.name).trim();
            job.source = 'library';
          }
        } catch (e) {}
      }
      job.finished = true;
    })();
  }
  if (!job.finished) return {status: 'voice-resolving'};
  if (job.name) return {status: 'voice-resolved', name: job.name, source: job.source, voice_id: voiceId};
  return {status: 'voice-not-found', voice_id: voiceId};
""", voiceId=voice_id, runId=run_id)


def voice_select_script(name: str, *, voice_id: str = "") -> str:
    """Chọn giọng theo tên đầy đủ ("Tên - mô tả") hoặc Voice ID: tìm ở Explore rồi My voices, bấm Use."""
    return _script(r"""
  const sel = selector();
  if (!sel) return {status: openPanel() ? 'panel-opening' : 'loading'};
  const currentName = txt(sel);
  const dlg = dialog();
  const targetName = name || (dlg && dlg.dataset.ttsPicked) || '';
  if (targetName && (currentName === targetName || sel.getAttribute('aria-label') === 'Select voice - ' + targetName)) {
    if (dlg) escape();
    return {status: 'voice-done', selected: currentName};
  }
  if (!dlg) {
    if (!vis(sel)) return {status: openPanel() ? 'panel-opening' : 'loading'};
    press(sel);
    return {status: 'picker-opening'};
  }
  // The picker remembers its tab (e.g. "My voices"): start at Explore.
  const explore = tab(dlg, 'Explore');
  if (!dlg.dataset.ttsPhase) {
    dlg.dataset.ttsPhase = 'explore';
    if (explore && explore.getAttribute('aria-selected') !== 'true') { press(explore); return {status: 'voice-tab'}; }
  }
  // It remembers the language filter too: a voice of another language would never show.
  const clear = [...dlg.querySelectorAll('button[aria-label="Clear languages"]')].find(vis);
  if (clear) { press(clear); return {status: 'filter-clearing'}; }
  const search = [...dlg.querySelectorAll('input')].find((i) => vis(i) && /start typing|search/i.test(i.placeholder || '')
    && !/languages/i.test(i.placeholder || ''));
  if (!search) return {status: 'picker-loading'};
  const phase = dlg.dataset.ttsPhase;
  const query = phase === 'explore-id' || !name ? voiceId : name.split(/ [-–] /)[0];
  if (search.value !== query) { setValue(search, query); return {status: 'voice-searching'}; }
  const useButtons = [...dlg.querySelectorAll('button[aria-label^="Select "]')].filter(vis);
  const use = (name && useButtons.find((b) => b.getAttribute('aria-label').slice(7).trim() === name))
    || (voiceId && query === voiceId && useButtons.length === 1 ? useButtons[0] : null);
  if (use) {
    const pickedName = use.getAttribute('aria-label').slice(7).trim();
    if (!name && pickedName) dlg.dataset.ttsPicked = pickedName;
    press(use);
    return {status: 'voice-picked'};
  }
  const waited = +(dlg.dataset.ttsWait || 0) + 1;
  dlg.dataset.ttsWait = waited;
  const mine = tab(dlg, 'My voices');
  if (waited > 4 && phase === 'explore' && mine) {
    press(mine); dlg.dataset.ttsWait = 0; dlg.dataset.ttsPhase = 'mine';
    return {status: 'voice-tab'};
  }
  if (waited > 4 && phase === 'mine' && voiceId && name && explore) {
    press(explore); dlg.dataset.ttsWait = 0; dlg.dataset.ttsPhase = 'explore-id';
    return {status: 'voice-tab'};
  }
  return {status: 'voice-waiting'};
""", name=name, voiceId=voice_id)


def generate_script(
    text: str, filename: str, run_id: str, voice: str = "", *, auto_tag: bool = False
) -> str:
    """Một đoạn: xóa ô văn bản, dán ``text``, bấm Generate speech, chờ bản ghi History mới
    rồi tải audio về với tên ``filename`` (QtWebEngine phát downloadRequested).

    Đo 2026-12-23: ô soạn là TipTap (.ProseMirror, ``editor.getJSON()``), dán = sự kiện paste
    (xuống dòng thành hardBreak, trang đếm 1 ký tự); free tier có thể bị chặn bằng hộp thoại
    "Unusual activity detected". Audio lấy qua API History (cùng token với AUTH_HOOK).
    Xóa chữ cũ bằng ``editor.commands.deleteRange`` trong khối người nói, không bấm nút X.
    Hết credit -> {"status": "quota"}: kiểm trước bằng /v1/user/subscription (character_limit -
    character_count, đo 2026-12-23) và bắt thông báo lỗi quota trên trang (chưa đo được).
    ``voice`` (rỗng = Auto-select): trước Generate giọng trên trang phải đúng ("voice-mismatch" nếu không);
    sau đó bản ghi History phải mang đúng giọng ("voice-wrong"). Đo 2026-12-26: trang tự đổi sang Roger
    giữa chừng; mỗi lần Generate có 2 bản ghi: "eleven_v4" (trừ credit) và "eleven_v4_exp" (không) -> lấy bản đầu.
    """
    return _script(r"""
  const block = [...document.querySelectorAll('[role=dialog],[role=alertdialog]')]
    .find((d) => /unusual activity|free tier usage/i.test(txt(d)));
  if (block) return {status: 'blocked', message: txt(block).slice(0, 400)};
  const quota = [...document.querySelectorAll('[role=dialog],[role=alertdialog],[role=alert],[role=status],[data-sonner-toast]')]
    .find((d) => /exceeds your quota|quota.exceeded|not enough credits|insufficient credits|out of credits/i.test(txt(d)));
  if (quota) return {status: 'quota', message: txt(quota).slice(0, 400)};
  const ed = document.querySelector('.ProseMirror[contenteditable=true]');
  if (!ed || !ed.editor) return {status: 'loading'};
  const auth = window.__xiAuth;
  if (!auth) return {status: 'waiting-auth'};
  let job = window.__xiGen;
  if (!job || job.runId !== runId) job = window.__xiGen = {runId, phase: 'fill'};
  if (job.quota) return {status: 'quota', message: job.quota};
  if (job.wrong) return {status: 'voice-wrong', used: job.wrong};
  const api = (path) => fetch(auth.api + path, {headers: {Authorization: auth.auth}})
    .then((r) => { if (!r.ok) throw new Error('HTTP ' + r.status); return r; });
  const content = () => (ed.editor.getJSON().content || []).map((node) => (node.content || [])
    .map((n) => n.type === 'hardBreak' ? '\n' : (n.text || '')).join('')).join('\n');
  const history = () => api('/v1/history?page_size=20').then((r) => r.json()).then((d) => d.history || []);
  const generate = document.querySelector('[data-testid="tts-generate"]');
  if (job.phase === 'fill') {
    const now = content();
    if (now === text) { job.phase = autoTag ? 'autotag' : 'snapshot'; }
    else if (now) {
      // Delete only the text inside the speaker node: the X ("Clear text") drops the whole speaker
      // block and the new one comes back with the default voice (real run 2026-12-26).
      const node = ed.editor.state.doc.firstChild;
      if (!ed.editor.commands || !ed.editor.commands.deleteRange || !node) return {status: 'clear-missing'};
      ed.editor.commands.deleteRange({from: 1, to: 1 + node.content.size});
      return {status: 'clearing'};
    } else {
      job.pastes = (job.pastes || 0) + 1;
      if (job.pastes > 3) return {status: 'paste-mismatch', editor: now.slice(0, 200)};
      ed.focus();
      const target = ed.querySelector('[data-node-view-content-react]') || ed;
      const range = document.createRange(); range.selectNodeContents(target); range.collapse(false);
      const sel = getSelection(); sel.removeAllRanges(); sel.addRange(range);
      const data = new DataTransfer(); data.setData('text/plain', text);
      ed.dispatchEvent(new ClipboardEvent('paste', {clipboardData: data, bubbles: true, cancelable: true}));
      return {status: 'pasting'};
    }
  }
  if (job.phase === 'autotag') {
    const enhance = document.querySelector('[data-testid="tts-v3-enhance-button"]');
    if (!enhance) {
      job.phase = 'snapshot';
    } else if (!job.enhanceClicked) {
      if (enhance.disabled) return {status: 'auto-tagging'};
      job.beforeTag = content();
      job.enhanceClicked = Date.now();
      enhance.click();
      return {status: 'auto-tagging'};
    } else {
      const busy = enhance.disabled || /loading/i.test(txt(enhance)) || (generate && generate.disabled);
      const elapsed = Date.now() - job.enhanceClicked;
      const changed = content() !== job.beforeTag;
      if ((!busy && (changed || elapsed > 1500)) || elapsed > 25000) {
        job.phase = 'snapshot';
      } else {
        return {status: 'auto-tagging'};
      }
    }
  }
  if (job.phase === 'snapshot') {  // History before generating (the new item is ours) + credits left
    if (!job.busy) { job.busy = true;
      const needed = (content() || text).length;
      history().then((items) => { job.before = items.map((h) => h.history_item_id);
        return api('/v1/user/subscription').then((r) => r.json()); })
        .then((sub) => { const left = sub.character_limit - sub.character_count;
          if (left < needed) job.quota = `Hết credit: còn ${left}, câu này cần ${needed}.`;
          else job.phase = 'generate'; })
        .catch((e) => { job.error = String(e); }).finally(() => { job.busy = false; }); }
    return {status: job.error ? 'api-error' : 'preparing', error: job.error};
  }
  if (job.phase === 'generate') {
    if (!generate || generate.disabled) return {status: 'loading'};
    const sel = selector();
    if (voice && !(sel && (txt(sel) === voice || sel.getAttribute('aria-label') === 'Select voice - ' + voice)))
      return {status: 'voice-mismatch', current: sel ? txt(sel) : ''};
    press(generate);
    job.phase = 'waiting'; job.polled = 0;
    return {status: 'generating'};
  }
  if (job.phase === 'waiting') {
    if (!job.busy && Date.now() - job.polled > 2500 && !(generate && generate.disabled)) {
      job.busy = true; job.polled = Date.now();
      history().then((items) => {
        const fresh = items.find((h) => !job.before.includes(h.history_item_id) && !/_exp$/.test(h.model_id || ''));
        if (!fresh) return;
        const used = (fresh.dialogue || []).map((d) => (d.voice_name || '').trim()).filter(Boolean);
        if (voice && used.some((name) => name !== voice)) { job.wrong = used.join(', '); return; }
        job.item = fresh.history_item_id; job.phase = 'download'; })
        .catch(() => {}).finally(() => { job.busy = false; });
    }
    return {status: 'generating'};
  }
  if (job.phase === 'download') {
    if (!job.busy) { job.busy = true;
      api('/v1/history/' + job.item + '/audio').then((r) => r.blob()).then((blob) => {
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob); a.download = filename;
        document.body.appendChild(a); a.click(); a.remove();
        job.phase = 'done';
      }).catch((e) => { job.error = String(e); }).finally(() => { job.busy = false; }); }
    return {status: 'downloading', error: job.error};
  }
  return {status: 'download-started', item: job.item};
""", text=text, filename=filename, runId=run_id, voice=voice, autoTag=auto_tag)


class StepRunner(QObject):
    """Chạy ``script()`` mỗi ``retry_ms`` tới khi trạng thái thuộc ``done``, khi trang còn
    thỏa ``on_page`` (mặc định: trang Text to Speech)."""

    progress = Signal(str)
    # (trạng thái cuối, dữ liệu kèm theo). "failed": hết lượt; "left-page": on_page sai.
    finished = Signal(str, dict)

    def __init__(
        self,
        page,
        script: Callable[[], str],
        done: set[str],
        parent: QObject | None = None,
        *,
        retry_ms: int = 700,
        max_attempts: int = 60,
        on_page: Callable[[QUrl], bool] = is_tts_url,
    ) -> None:
        super().__init__(parent)
        self._page = page
        self._on_page = on_page
        self._script = script
        self._done = done
        self._retry_ms = retry_ms
        self._max_attempts = max_attempts
        self._generation = 0
        self._attempts = 0
        self._last = ""

    def start(self) -> None:
        self._generation += 1
        self._attempts = 0
        self._last = ""
        self._step(self._generation)

    def stop(self) -> None:
        self._generation += 1

    def _finish(self, status: str, data: dict) -> None:
        self._generation += 1
        self.finished.emit(status, data)

    def _step(self, generation: int) -> None:
        if generation != self._generation:
            return
        try:
            on_page = self._on_page(self._page.url())
        except RuntimeError:  # page deleted
            on_page = False
        if not on_page:
            self._finish("left-page", {})
            return
        self._attempts += 1
        self._page.runJavaScript(
            self._script(), 0, lambda result, current=generation: self._on_result(current, result)
        )

    def _on_result(self, generation: int, result: object) -> None:
        if generation != self._generation:
            return
        try:
            data = json.loads(result)
            status = str(data.pop("status", ""))
        except (TypeError, ValueError, AttributeError):
            data, status = {}, ""
        if status in self._done:
            self._finish(status, data)
            return
        if status != self._last:
            self.progress.emit(status)
        self._last = status
        if self._attempts >= self._max_attempts:
            self._finish("failed", {"last": status})
            return
        QTimer.singleShot(self._retry_ms, lambda current=generation: self._step(current))
