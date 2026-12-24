"""Parse a scriptbin-style script.md into a structured shot list (JSON).

Block conventions (from the script's own legend):
  [...]  = listener line (a silent gap where the listener would respond); some scripts write <...>
  [...]  = SFX, non-verbal vocals, or scene description
  (...)  = tone indicator (attached to the line it modifies)
Sounds are either marked ("[sighs, SFX: door opens]") or, in scripts with no SFX: markers,
named in the stage direction ("[phone starts buzzing]", "[slides closer, rain sfx]"); see sfxroles.py.

Prose (a fic imported for a podfic, see ao3.py) has none of that notation: parentheses, brackets
and angle brackets are part of the text. Only "[SFX: ...]", which you can add to script.md, is a
cue, and a line with no words in it (---, * * *) is a scene break.

Output: a list of items, each one of:
  {kind: "say",    id, idx, text, tones:[...], raw}      # performer speaks `text`
  {kind: "gap",    id, idx, raw}                          # listener gap
  {kind: "sfx",    id, idx, cues:[...], nonverbals:[...], scene, raw}
  {kind: "scene",  id, idx, text, raw}                    # scene-only description
Items keep source order so the booth can walk the script top to bottom.
"""
import os, sys, json, re

from .sfxroles import IMPLIED_RE

ELLIPSIS = "…"

def norm(s):
    return s.replace(ELLIPSIS, "...").replace("’", "'").replace("“", '"').replace("”", '"')

def is_gap(inner):
    # only dots / whitespace between the brackets
    return re.fullmatch(r"[.\s]*", inner.replace(ELLIPSIS, "...")) is not None

# vocab that marks a bracket chunk as a performed non-verbal vocalisation
# rather than an external sound effect or a pure scene note.
NONVERBAL = re.compile(r"\b(chuckles?|giggles?|laughs?|moans?|moaning|groans?|grunts?|grunting|"
                       r"sighs?|sighing|gasps?|gasping|pants?|panting|breathing|breath|smooch(es)?|"
                       r"snickers?|squeals?|whimpers?|whines?|kiss(es|ing)?)\b", re.I)

SFX_WORD = re.compile(r"\bsfx\b", re.I)

def split_bracket(inner, implied=False):
    """A bracket block can bundle several things, e.g.
       'chuckles, SFX: door opens' or 'sighs, SFX: rain on the window, wind picks up'.
       A chunk that says "sfx" ('slides closer, rain sfx') is a cue too, and with `implied`
       (a script that never writes "SFX:") so is one that names a sound ('phone buzzing').
       Return (sfx_cues, nonverbals, scene_text)."""
    sfx, nonverbals, scene = [], [], []
    # segments split on ; and , but keep 'SFX:' spans together as one cue each
    # strategy: find 'SFX:' markers; text after a marker (until next SFX: or ;) is an sfx cue.
    parts = re.split(r"\bSFX\s*:", inner)
    head = parts[0]
    for seg in re.split(r"[;,]", head):
        seg = seg.strip(" .")
        if not seg:
            continue
        if SFX_WORD.search(seg) or (implied and IMPLIED_RE.search(seg)):
            sfx.append(seg)
        else:
            (nonverbals if NONVERBAL.search(seg) else scene).append(seg)
    for tail in parts[1:]:
        # the sfx cue is everything up to the next ';' ... but a following ',' often
        # continues the same sfx description, so split only on ';'
        chunks = re.split(r";|\.\s+(?=[A-Z])", tail)
        cue = chunks[0].strip(" .")
        if cue:
            sfx.append(cue)
        for extra in chunks[1:]:
            extra = extra.strip(" .")
            if not extra:
                continue
            (nonverbals if NONVERBAL.search(extra) else scene).append(extra)
    return sfx, nonverbals, scene

SFX_CUE = r"\[[^\]]*\bSFX\s*:[^\]]*\]"

def parse_prose(text):
    items = []
    for b in re.split(r"\n\s*\n", norm(text)):
        b = re.sub(r"^#{1,6}\s+", "", b.strip())           # a chapter's heading is read out too
        if not b:
            continue
        idx = len(items)
        if re.fullmatch(SFX_CUE, b):
            sfx, nonverbals, scene = split_bracket(b[1:-1].strip())
            items.append({"kind": "sfx", "cues": sfx, "nonverbals": nonverbals, "scene": "; ".join(scene), "raw": b})
        elif not re.search(r"\w", b):
            items.append({"kind": "sfx", "cues": [], "nonverbals": [], "scene": "* * *", "raw": b})
        else:
            inline, words = [], []
            for tok in re.split(f"({SFX_CUE})", b):
                if re.fullmatch(SFX_CUE, tok):
                    sfx, nonverbals, scene = split_bracket(tok[1:-1].strip())
                    inline.append({"at_word": len(words), "cues": sfx, "nonverbals": nonverbals,
                                   "scene": "; ".join(scene)})
                    continue
                # words joined by a dash or an ellipsis are heard as separate words
                tok = re.sub(r"\s*(\u2014|\u2013|--+)\s*", r" \1 ", tok.replace("*", ""))
                words += re.sub(r"(\w[?!,]*\.{3,})(?=\w)", r"\1 ", tok).split()
            items.append({"kind": "say", "text": " ".join(words), "tones": [], "inline": inline,
                          "prose": True, "raw": b})
        items[-1].update(idx=idx, id=idx)
    return items

def parse(text, prose=False):
    if prose:
        return parse_prose(text)
    text = norm(text)
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text) if b.strip()]
    items = []
    # skip the front-matter (everything up to and including the legend line)
    start = 0
    for i, b in enumerate(blocks):
        if "listener lines" in b and "SFX" in b:
            start = i + 1
            break
    body = blocks[start:]
    # also drop the LS:/BS: glossary lines and a leading sample-quote block if present
    body = [b for b in body if not re.match(r"^(LS|BS)\s*:", b)]

    implied = not re.search(r"\bSFX\s*:", text, re.I)
    idx = 0
    for b in body:
        if re.fullmatch(r"<[^<>]*>", b):            # <...>: a listener line, however it's written
            items.append({"kind": "gap", "idx": idx, "raw": b})
            idx += 1
            continue
        m = re.fullmatch(r"\[(.*)\]", b, re.S)
        if m:
            inner = m.group(1).strip()
            if is_gap(inner):
                items.append({"kind": "gap", "idx": idx, "raw": b})
            else:
                sfx, nonverbals, scene = split_bracket(inner, implied)
                items.append({"kind": "sfx", "idx": idx, "cues": sfx,
                              "nonverbals": nonverbals, "scene": "; ".join(scene),
                              "raw": b})
            idx += 1
            continue
        # a spoken line. It may carry inline [..] cues (nonverbal / mid-line SFX /
        # pauses) and (..) tone indicators. Pull both out; keep the word position of
        # each inline cue so SFX can be placed at the right moment in the line.
        tones = [t.strip() for t in re.findall(r"\(([^)]*)\)", b)]
        no_tone = re.sub(r"\([^)]*\)", " ", b)
        inline, spoken_words = [], []
        for tok in re.split(r"(\[[^\]]*\])", no_tone):
            if tok.startswith("[") and tok.endswith("]"):
                inner = tok[1:-1].strip()
                if is_gap(inner):
                    inline.append({"at_word": len(spoken_words), "gap": True})
                    continue
                sfx, nonverbals, scene = split_bracket(inner, implied)
                inline.append({"at_word": len(spoken_words), "cues": sfx,
                               "nonverbals": nonverbals, "scene": "; ".join(scene)})
            else:
                spoken_words += tok.replace("*", "").split()
        spoken_plain = " ".join(spoken_words)
        if spoken_plain:
            items.append({"kind": "say", "idx": idx, "text": spoken_plain,
                          "tones": tones, "inline": inline, "raw": b})
            idx += 1
    for n, it in enumerate(items):
        it["id"] = n
    return items

def _main():
    items = parse(open(sys.argv[1], encoding="utf-8").read())
    out = sys.argv[2] if len(sys.argv) > 2 else None
    if out:
        json.dump(items, open(out, "w"), indent=2, ensure_ascii=False)
    from collections import Counter
    c = Counter(it["kind"] for it in items)
    print("items:", len(items), dict(c))
    print("sfx cues:", sum(len(it["cues"]) for it in items if it["kind"] == "sfx"))


# ---------------------------------------------------------------------------
# Word-level view used by the aligner.

_PUNCT = re.compile(r"[^\w']+")

def norm_word(w):
    w = norm(w).lower().replace("*", "")
    w = _PUNCT.sub("", w).strip("'")
    return w

def script_words(items):
    """Flatten spoken lines into [{w, raw, item, i}] and set item['w0'], item['w1']
    (global index range of the item's words, w1 exclusive)."""
    words = []
    for it in items:
        if it["kind"] != "say":
            continue
        it["w0"] = len(words)
        for i, raw in enumerate(it["text"].split()):
            nw = norm_word(raw)
            if not nw:          # pure punctuation like "..." -> not a spoken word
                continue
            words.append({"w": nw, "raw": raw, "item": it["id"], "i": i})
        it["w1"] = len(words)
    return words

def is_prose(path):
    """Whether this script.md is a fic: its project.json says so."""
    p = os.path.join(os.path.dirname(path), "project.json")
    if not os.path.exists(p):
        return False
    with open(p) as f:
        return json.load(f).get("kind") == "podfic"

def load(path):
    text = open(path, encoding="utf-8").read()
    items = parse(text, prose=is_prose(path))
    words = script_words(items)
    return items, words

if __name__ == "__main__":
    _main()
