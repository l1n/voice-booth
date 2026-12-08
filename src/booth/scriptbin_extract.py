"""Extract a scriptbin.works script page (saved HTML) into markdown-ish plain text.

Usage: python3 -I scriptbin_extract.py page.html out_dir
Writes out_dir/instructions.md and out_dir/script.md
"""
import sys, html, re
from html.parser import HTMLParser

class Grab(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sections = {}      # name -> list of text chunks
        self.cur = None
        self.depth = 0
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class", "") or ""
        if self.cur is None and tag == "div" and "markdown-script-real" in cls:
            self.cur = "instructions" if "markdown-script-instructions" in cls else "script"
            self.sections.setdefault(self.cur, [])
            self.depth = 1
            return
        if self.cur is None:
            return
        if tag == "div":
            self.depth += 1
        out = self.sections[self.cur]
        if tag in ("p", "div", "h1", "h2", "h3", "h4", "li", "blockquote"):
            out.append("\n\n")
            if tag.startswith("h"):
                out.append("#" * int(tag[1]) + " ")
            if tag == "li":
                out.append("- ")
        elif tag == "br":
            out.append("\n")
        elif tag in ("em", "i"):
            out.append("*")
        elif tag in ("strong", "b"):
            out.append("**")
        elif tag == "hr":
            out.append("\n\n---\n\n")
    def handle_endtag(self, tag):
        if self.cur is None:
            return
        out = self.sections[self.cur]
        if tag in ("em", "i"):
            out.append("*")
        elif tag in ("strong", "b"):
            out.append("**")
        elif tag == "div":
            self.depth -= 1
            if self.depth == 0:
                self.cur = None
    def handle_data(self, data):
        if self.cur is not None:
            self.sections[self.cur].append(data)

def clean(s):
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip() + "\n"

if __name__ == "__main__":
    src, outdir = sys.argv[1], sys.argv[2]
    g = Grab()
    g.feed(open(src, encoding="utf-8").read())
    for name, chunks in g.sections.items():
        with open(f"{outdir}/{name}.md", "w", encoding="utf-8") as f:
            f.write(clean("".join(chunks)))
        print(name, len("".join(chunks).split()), "words")
