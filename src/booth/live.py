"""Live position tracking: match a rolling ASR transcript tail against upcoming
script words so the booth can highlight where the performer is."""
from rapidfuzz import fuzz
from .script import norm_word


class Tracker:
    def __init__(self, words, lookahead=60, lookbehind=25):
        self.sw = [w["w"] for w in words]
        self.words = words
        self.pos = 0                 # index of the next expected script word
        self.look_a, self.look_b = lookahead, lookbehind
        self.best_cover = 0

    def update(self, transcript):
        """Fuzzy-locate the tail of `transcript` within a window around self.pos.
        Advances self.pos to just past the matched span. Returns (pos, matched_text)."""
        toks = [norm_word(t) for t in transcript.split()]
        toks = [t for t in toks if t][-10:]
        if not toks or not self.sw:
            return self.pos, 0
        lo = max(0, self.pos - self.look_b)
        hi = min(len(self.sw), self.pos + self.look_a)
        best, best_end, best_sc = None, self.pos, -1
        L = len(toks)
        for start in range(lo, hi):
            end = min(start + L, len(self.sw))
            win = " ".join(self.sw[start:end])
            sc = fuzz.ratio(" ".join(toks), win)
            # prefer forward progress, lightly
            sc += max(0, start - lo) * 0.05
            if sc > best_sc:
                best_sc, best, best_end = sc, start, end
        if best is not None and best_sc >= 55:
            self.pos = best_end
            self.best_cover = max(self.best_cover, best_end)
        return self.pos, best_sc
