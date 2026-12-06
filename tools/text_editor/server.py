#!/usr/bin/env python3
"""Team1337 text editor: every line of dialogue and text in the game on one page, edited in place.

Run from the project root:  python3 tools/text_editor/server.py
It opens http://127.0.0.1:8765 and writes straight back into the game's files:
  data/dialogues/*.dlg   story scenes (the line's text and its en: translation)
  teamlead/locale.gd     chat events, talks, reactions, interface (the "ru" and "en" tables)
  data/*.tsv             task and improvement texts (the *_ru / *_en columns)
Every text carries "ch", the chapters it's met in ("1".."4", "endless"): story scenes and tasks say so in
their own files, the rest comes from data/text_chapters.json (tools/text_chapters.gd).
Notes and "done" marks live in data/text_notes.json. Standard library only; listens on this machine only.
The scheme editor (a scene as a map of branches) reads and writes whole scenes through scenes.py.
"""
import json
import os
import re
import sys
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, unquote, parse_qs

import scenes as sc

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
DLG_DIR = ROOT / "data" / "dialogues"
LOCALE = ROOT / "teamlead" / "locale.gd"
NOTES = ROOT / "data" / "text_notes.json"
# Where each text is met: written by tools/text_chapters.gd (bots play runs and note what went on screen).
SEEN = ROOT / "data" / "text_chapters.json"
STORY_CHAPTERS = ["1", "2", "3", "4"]
PORT = 8765

PEOPLE = ["alex", "vika", "dima", "gena", "taras", "boss", "marina", "boris", "stas", "olga", "oleg", "palych", "buyer", "you"]

# ---------- story scenes (.dlg) ----------

LINE_RE = re.compile(r"^(?P<who>[a-z_0-9]+)(?:\s*\[(?P<emo>[a-z_]+)\])?:\s(?P<text>.*)$")
CHOICE_RE = re.compile(r"^(?P<mark>[*?])\s(?P<text>.*?)(?:\s\(open (?P<open>[+-]?\d+)\))?\s->\s(?P<to>[A-Za-z_0-9]+)\s*$")
COND_RE = re.compile(r"^(?P<cond>\{if [^}]*\})\s*(?P<rest>.*)$")


def _split_cond(s):
    m = COND_RE.match(s)
    return (m.group("cond"), m.group("rest")) if m else ("", s)


def parse_dlg(path):
    """A file as scenes, each a list of rows in order: text rows are editable, the rest is context."""
    lines = path.read_text(encoding="utf-8").split("\n")
    scenes, scene, last = [], None, None
    for i, raw in enumerate(lines):
        s = raw.strip()
        if not s:
            continue
        if s.startswith("#"):
            if scene is not None:
                scene["rows"].append({"type": "comment", "text": s[1:].strip()})
            continue
        if s.startswith("=="):
            scene = {"id": s[2:].strip(), "file": path.name, "meta": [], "rows": []}
            scenes.append(scene)
            last = None
            branch, n = "", 0
            continue
        if scene is None:
            continue
        if s.startswith("en:") and raw.startswith(" "):
            if last is not None:
                last["en"] = s[3:].strip()
                last["en_line"] = i
            continue
        if s.split(":")[0] in ("when", "at", "place", "who", "topic") and ":" in s:
            scene["meta"].append(s)
            continue
        cond, rest = _split_cond(s)
        row = None
        if rest.startswith("-- "):
            row = {"type": "label", "label": rest[3:].strip(), "cond": cond}
            branch, n = row["label"], 0
        elif rest.startswith("->"):
            row = {"type": "jump", "to": rest[2:].strip(), "cond": cond}
        elif rest.startswith(">"):
            row = {"type": "fx", "text": rest[1:].strip(), "cond": cond}
        elif rest.startswith("- "):
            row = {"type": "text", "kind": "narration", "who": "", "emo": "", "ru": rest[2:], "cond": cond}
        elif rest.startswith("* ") or rest.startswith("? "):
            m = CHOICE_RE.match(rest)
            if m:
                row = {"type": "text", "kind": "choice", "who": "you", "emo": "", "ru": m.group("text"), "to": m.group("to"), "cond": cond,
                       "mark": m.group("mark"), "open": m.group("open") or ""}
        else:
            m = LINE_RE.match(rest)
            if m:
                row = {"type": "text", "kind": "line", "who": m.group("who"), "emo": m.group("emo") or "", "ru": m.group("text"), "cond": cond}
        if row is None:
            row = {"type": "comment", "text": "(не разобрано) " + s}
        if row["type"] == "text":
            row["id"] = "dlg:%s:%d" % (path.name, i)
            row["nk"] = sc.note_key(scene["id"], branch, n)
            n += 1
            row["line"] = i
            row["en"] = ""
            row["en_line"] = -1
            last = row
        else:
            last = None
        scene["rows"].append(row)
    return scenes


def save_dlg(item_id, lang, old, new):
    _, name, line = item_id.split(":")
    path = DLG_DIR / name
    if path.parent != DLG_DIR or not path.exists():
        raise ValueError("нет такого файла")
    lines = path.read_text(encoding="utf-8").split("\n")
    line = int(line)
    row = None
    for sc in parse_dlg(path):
        for r in sc["rows"]:
            if r.get("id") == item_id:
                row = r
    if row is None:
        raise ValueError("строка сдвинулась, обновите страницу")
    if row[lang] != old:
        raise ValueError("текст в файле уже другой, обновите страницу")
    new = new.replace("\n", " ").strip()
    if lang == "en":
        if row["en_line"] < 0:
            indent = "  "
            lines.insert(line + 1, indent + "en: " + new)
        else:
            raw = lines[row["en_line"]]
            lines[row["en_line"]] = raw[: len(raw) - len(raw.lstrip())] + "en: " + new
    else:
        raw = lines[line]
        lead = raw[: len(raw) - len(raw.lstrip())]
        cond = (row["cond"] + " ") if row["cond"] else ""
        if row["kind"] == "narration":
            body = "- " + new
        elif row["kind"] == "choice":
            body = "%s %s%s -> %s" % (row["mark"], new, " (open %s)" % row["open"] if row["open"] else "", row["to"])
        else:
            body = row["who"] + (" [%s]" % row["emo"] if row["emo"] else "") + ": " + new
        lines[line] = lead + cond + body
    path.write_text("\n".join(lines), encoding="utf-8")


# ---------- locale.gd ----------

ENTRY_RE = re.compile(r'"([^"\\]+)":\s*"((?:[^"\\]|\\.)*)"')


def _unescape(s):
    return re.sub(r"\\(.)", lambda m: {"n": "\n", "t": "\t"}.get(m.group(1), m.group(1)), s)


def _escape(s):
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")


def _locale_sections(text):
    start = text.index("const S := {")
    ru = text.index('"ru": {', start)
    en = text.index('"en": {', ru)
    end = text.index("\n}", en)
    return {"ru": (ru, en), "en": (en, end)}


def parse_locale():
    text = LOCALE.read_text(encoding="utf-8")
    sec = _locale_sections(text)
    order, ru, en = [], {}, {}
    for lang, table in (("ru", ru), ("en", en)):
        a, b = sec[lang]
        for m in ENTRY_RE.finditer(text, a, b):
            table[m.group(1)] = _unescape(m.group(2))
            if m.group(1) not in order and lang == "ru":
                order.append(m.group(1))
    for k in en:
        if k not in ru:
            order.append(k)
    return order, ru, en


def save_locale(key, lang, old, new):
    text = LOCALE.read_text(encoding="utf-8")
    a, b = _locale_sections(text)[lang]
    pat = re.compile(r'"%s":\s*"((?:[^"\\]|\\.)*)"' % re.escape(key))
    m = pat.search(text, a, b)
    if m is None:
        if old != "":
            raise ValueError("ключа нет в файле")
        # A missing translation: add it as a line of its own at the end of that language's table.
        close = text.rindex("\t},", a, b) if "\t}," in text[a:b] else b
        line = '\t\t"%s": "%s",\n' % (key, _escape(new))
        text = text[:close] + line + text[close:]
    else:
        if _unescape(m.group(1)) != old:
            raise ValueError("текст в файле уже другой, обновите страницу")
        text = text[: m.start(1)] + _escape(new) + text[m.end(1):]
    LOCALE.write_text(text, encoding="utf-8")


def _locale_group(key):
    parts = key.split(".")
    if parts[0] in ("event", "talk", "init", "hire", "standup", "react", "story", "chapter", "ending", "fire", "review", "convo"):
        return ".".join(parts[:2])
    return parts[0]


def _speaker(key):
    parts = key.split(".")
    for p in parts:
        for who in PEOPLE:
            if p == who or p.startswith(who + "_"):
                return who
    return ""


# ---------- tables (.tsv) ----------

def parse_tsv(path):
    rows = path.read_text(encoding="utf-8").split("\n")
    head = rows[0].split("\t")
    pairs = [c[:-3] for c in head if c.endswith("_ru") and c[:-3] + "_en" in head]
    items = []
    for i, raw in enumerate(rows[1:], start=1):
        if not raw.strip():
            continue
        cols = raw.split("\t")
        if len(cols) < len(head):
            cols += [""] * (len(head) - len(cols))
        for field in pairs:
            ru = cols[head.index(field + "_ru")]
            en = cols[head.index(field + "_en")]
            if ru or en:
                items.append({"id": "tsv:%s:%s:%s" % (path.name, cols[0], field), "kind": field, "who": cols[head.index("from")] if "from" in head else "",
                              "ru": ru, "en": en, "group": "%s / %s" % (path.stem, cols[0]),
                              "row": cols[0], "chapter": cols[head.index("chapter")] if "chapter" in head else ""})
    return items


def save_tsv(item_id, lang, old, new):
    _, name, row_id, field = item_id.split(":")
    path = ROOT / "data" / name
    if path.parent != ROOT / "data" or path.suffix != ".tsv" or not path.exists():
        raise ValueError("нет такого файла")
    rows = path.read_text(encoding="utf-8").split("\n")
    head = rows[0].split("\t")
    col = head.index(field + "_" + lang)
    for i, raw in enumerate(rows):
        cols = raw.split("\t")
        if i > 0 and cols and cols[0] == row_id:
            if len(cols) <= col:
                cols += [""] * (col + 1 - len(cols))
            if cols[col] != old:
                raise ValueError("текст в файле уже другой, обновите страницу")
            cols[col] = new.replace("\t", " ").replace("\n", " ").strip()
            rows[i] = "\t".join(cols)
            path.write_text("\n".join(rows), encoding="utf-8")
            return
    raise ValueError("строка не найдена")


# ---------- chapters ----------

WHEN_CH_RE = re.compile(r"\bchapter (\d)(?:-(\d))?")


def scene_chapters(scene, seen):
    """A story scene's chapters from its when: line; a talk is met in every chapter (its own story, the thread
    topic, from chapter two; talks for newcomers, from chapter two and in the endless run). Plus wherever bots met it."""
    out = set(seen.get("scene:" + scene["id"], []))
    talk = any(m.startswith("topic:") for m in scene["meta"])
    for m in scene["meta"]:
        if m.startswith("when:"):
            w = WHEN_CH_RE.search(m)
            if w:
                a, b = int(w.group(1)), int(w.group(2) or w.group(1))
                out |= {str(c) for c in range(a, b + 1)}
    if talk:
        if scene["id"].startswith("talk_any_"):
            out |= {"2", "3", "4", "endless"}
        elif re.search(r"_thread\d*$", scene["id"]):
            out |= {"2", "3", "4"}
        else:
            out |= set(STORY_CHAPTERS)
    return sorted(out)


def table_chapters(item, seen):
    """A task's chapter column ("*" is every chapter of the story), and wherever bots saw its name or request."""
    out = set()
    c = item.get("chapter", "")
    if c == "*":
        out |= set(STORY_CHAPTERS)
    elif c.isdigit():
        out.add(str(max(1, int(c))))
    row = item["row"]
    for key in ("taskname." + row, "task.%s.ask" % row, "up.%s.name" % row, "up.%s.about" % row):
        out |= set(seen.get(key, []))
    return sorted(out)


# ---------- everything together ----------

def collect():
    order, ru, en = parse_locale()
    names = {p: ru.get("name.%s.nom" % p, p) for p in PEOPLE}
    names["you"] = "Вы"
    names[""] = ""
    seen = json.loads(SEEN.read_text(encoding="utf-8")) if SEEN.exists() else {}
    scenes = []
    for path in sorted(DLG_DIR.glob("*.dlg")):
        scenes += parse_dlg(path)
    for scene in scenes:
        scene["ch"] = scene_chapters(scene, seen)
    groups = {}
    for k in order:
        g = _locale_group(k)
        groups.setdefault(g, []).append({"id": "loc:" + k, "key": k, "who": _speaker(k), "ru": ru.get(k, ""), "en": en.get(k, ""),
                                         "ch": sorted(seen.get(k, []))})
    tables = []
    for path in sorted((ROOT / "data").glob("*.tsv")):
        tables += parse_tsv(path)
    for it in tables:
        it["ch"] = table_chapters(it, seen)
    notes = json.loads(NOTES.read_text(encoding="utf-8")) if NOTES.exists() else {}
    return {"names": names, "scenes": scenes, "locale": groups, "tables": tables, "notes": notes, "emotions": EMOTIONS,
            "seen_at": int(SEEN.stat().st_mtime) if SEEN.exists() else 0}


EMOTIONS = ["", "neutral", "happy", "excited", "annoyed", "angry", "tired", "sad", "worried", "embarrassed", "sarcastic"]


def save_emotion(item_id, old, new):
    """A scene line's emotion, the [tag] after the speaker: it picks the portrait."""
    if new not in EMOTIONS:
        raise ValueError("нет такой эмоции")
    _, name, line = item_id.split(":")
    path = DLG_DIR / name
    lines = path.read_text(encoding="utf-8").split("\n")
    line = int(line)
    row = None
    for sc in parse_dlg(path):
        for r in sc["rows"]:
            if r.get("id") == item_id:
                row = r
    if row is None or row["kind"] != "line" or row["emo"] != old:
        raise ValueError("строка уже другая, обновите страницу")
    raw = lines[line]
    lead = raw[: len(raw) - len(raw.lstrip())]
    cond = (row["cond"] + " ") if row["cond"] else ""
    lines[line] = lead + cond + row["who"] + (" [%s]" % new if new else "") + ": " + row["ru"]
    path.write_text("\n".join(lines), encoding="utf-8")


def save(item_id, lang, old, new):
    if lang == "emo" and item_id.startswith("dlg:"):
        return save_emotion(item_id, old, new)
    if lang not in ("ru", "en"):
        raise ValueError("язык ru или en")
    kind = item_id.split(":")[0]
    if kind == "dlg":
        save_dlg(item_id, lang, old, new)
    elif kind == "loc":
        save_locale(item_id[4:], lang, old, new)
    elif kind == "tsv":
        save_tsv(item_id, lang, old, new)
    else:
        raise ValueError("неизвестный источник")


def migrate_notes():
    """Marks used to hang on a line number ("dlg:file:line") and slid when lines above moved; now they
    hang on the line's place in its scene (scenes.note_key). Old ones are moved over once."""
    if not NOTES.exists():
        return
    notes = json.loads(NOTES.read_text(encoding="utf-8"))
    old = [k for k in notes if k.startswith("dlg:")]
    if not old:
        return
    where = {}
    for path in sorted(DLG_DIR.glob("*.dlg")):
        for scene in parse_dlg(path):
            for r in scene["rows"]:
                if r["type"] == "text":
                    where[r["id"]] = r["nk"]
    for k in old:
        v = notes.pop(k)
        if k in where:
            notes[where[k]] = v
    NOTES.write_text(json.dumps(notes, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


def save_done_all(ids, done):
    """The "checked it all" switch of a scene or group: every line in it marked done, or none, notes kept."""
    notes = json.loads(NOTES.read_text(encoding="utf-8")) if NOTES.exists() else {}
    for item_id in ids:
        entry = dict(notes.get(item_id, {}))
        entry.pop("done", None)
        if done:
            entry["done"] = True
        if entry:
            notes[item_id] = entry
        else:
            notes.pop(item_id, None)
    NOTES.write_text(json.dumps(notes, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


def save_note(item_id, note, done):
    notes = json.loads(NOTES.read_text(encoding="utf-8")) if NOTES.exists() else {}
    entry = {k: v for k, v in (("note", note.strip()), ("done", bool(done))) if v}
    if entry:
        notes[item_id] = entry
    else:
        notes.pop(item_id, None)
    NOTES.write_text(json.dumps(notes, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/":
            return self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        if path == "/scheme.js":
            return self._send(200, (HERE / "scheme.js").read_bytes(), "text/javascript; charset=utf-8")
        if path == "/api/all":
            return self._send(200, json.dumps(collect(), ensure_ascii=False))
        if path == "/api/catalog":
            # Everything the scheme editor offers in its lists, and the flag map.
            ctx = sc.context()
            files = sorted(f.name for f in sc.DLG_DIR.glob("*.dlg"))
            return self._send(200, json.dumps({"catalog": ctx["catalog"], "speakers": ctx["people"], "tasks": ctx["tasks"],
                                               "flags": sc.flag_map(), "files": files}, ensure_ascii=False))
        if path == "/api/scene":
            try:
                scene = sc.read_scene(parse_qs(urlparse(self.path).query).get("id", [""])[0])
            except ValueError as e:
                return self._send(404, json.dumps({"error": str(e)}, ensure_ascii=False))
            return self._send(200, json.dumps({"scene": scene, "problems": sc.check_scene(scene, flags=sc.flag_map())}, ensure_ascii=False))
        if path == "/api/check":
            return self._send(200, json.dumps(sc.check_all(), ensure_ascii=False))
        if path.startswith("/portrait/"):
            name = os.path.basename(unquote(path[len("/portrait/"):]))
            f = ROOT / "art" / "portraits" / name
            if f.suffix == ".png" and f.exists():
                return self._send(200, f.read_bytes(), "image/png")
        return self._send(404, '{"error": "нет"}')

    def do_POST(self):
        # Only the page itself may write: a request from another site can't set this header without asking first.
        if self.headers.get("X-Team1337") != "1":
            return self._send(403, '{"error": "нет"}')
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode("utf-8"))
            if self.path == "/api/save":
                save(body["id"], body["lang"], body["old"], body["new"])
            elif self.path == "/api/note":
                save_note(body["id"], body.get("note", ""), body.get("done", False))
            elif self.path == "/api/done_all":
                save_done_all(list(body["ids"]), bool(body["done"]))
            elif self.path == "/api/scene/check":
                return self._send(200, json.dumps(sc.check_scene(body["scene"], flags=sc.flag_map()), ensure_ascii=False))
            elif self.path == "/api/scene/save":
                scene = sc.save_scene(body["scene"], body.get("src", ""))
                return self._send(200, json.dumps({"scene": scene, "problems": sc.check_scene(scene, flags=sc.flag_map())}, ensure_ascii=False))
            elif self.path == "/api/scene/delete":
                sc.delete_scene(body["id"], body["src"])
            else:
                return self._send(404, '{"error": "нет"}')
            return self._send(200, '{"ok": true}')
        except (ValueError, KeyError, IndexError, TypeError) as e:
            return self._send(409, json.dumps({"error": str(e)}, ensure_ascii=False))


if __name__ == "__main__":
    migrate_notes()
    url = "http://127.0.0.1:%d" % PORT
    try:
        server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    except OSError:
        print("Редактор уже запущен в другом окне, открываю его: %s" % url)
        print("Если там старая версия (нет схемы сцен), закрой то окно терминала и запусти этот файл снова.")
        if "--no-browser" not in sys.argv:
            webbrowser.open(url)
        sys.exit(0)
    print("Редактор текстов: %s  (остановить: Ctrl+C)" % url)
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
