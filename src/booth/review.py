"""Render a self-contained HTML review of a built project: the whole script with
each line's status (recorded / chosen take / missing), SFX placements with their
Freesound source + license, and the mastered audio with per-line seek. Open in a
browser to proof the edit."""
import html, json, os


def _fmt_t(t):
    if t is None:
        return "--:--"
    return f"{int(t)//60:d}:{int(t)%60:02d}"


def build(project, analysis, sfx=None, audio_rel=None):
    items, _ = __import__("booth.script", fromlist=["script"]).load(os.path.join(project, "script.md"))
    lines_by_item = {l["item"]: l for l in analysis.get("lines", [])}
    sfx_by_item = {}
    for m in (sfx or []):
        sfx_by_item.setdefault(m["item"], []).append(m)
    wt = analysis.get("word_times", [])
    name = os.path.basename(project)

    rows = []
    for it in items:
        iid = it["id"]
        if it["kind"] == "say":
            li = lines_by_item.get(iid)
            t = li["t"] if li else None
            miss = li["missing_words"] if li else 1
            takes = li["takes"] if li else []
            status = "missing" if (li is None or li["chosen"] < 0) else ("partial" if miss else "ok")
            tone = (" <span class=tone>(" + "; ".join(it["tones"]) + ")</span>") if it.get("tones") else ""
            badge = ""
            if len(takes) > 1:
                badge = f"<span class=retake title='{len(takes)} takes recorded; last kept'>↺ {len(takes)} takes</span>"
            seek = f"data-t='{t:.3f}'" if t is not None else ""
            inline_sfx = ""
            for m in sfx_by_item.get(iid, []):
                inline_sfx += _sfx_chip(m)
            rows.append(f"<div class='row say {status}' {seek}>"
                        f"<span class=tc>{_fmt_t(t)}</span>"
                        f"<div class=body><span class=txt>{html.escape(it['text'])}{tone}</span> {badge}{inline_sfx}</div></div>")
        elif it["kind"] == "gap":
            rows.append("<div class='row gap'><span class=tc></span>"
                        "<div class=body><span class=listener>[ listener line ]</span></div></div>")
        else:
            chips = "".join(_sfx_chip(m) for m in sfx_by_item.get(iid, []))
            label = "; ".join(it.get("cues", []) or it.get("nonverbals", []) or [it.get("scene", "")])
            vocal = "; ".join(it.get("nonverbals", []))
            extra = f"<span class=vocal>{html.escape(vocal)}</span>" if vocal else ""
            rows.append(f"<div class='row sfxrow'><span class=tc></span>"
                        f"<div class=body><span class=cue>▸ {html.escape(label)}</span> {extra}{chips}</div></div>")

    sess = analysis.get("sessions", [])
    cov = analysis.get("recorded_words", 0)
    tot = analysis.get("n_script_words", 1)
    credits = ""
    if sfx:
        seen = {}
        for m in sfx:
            c = m.get("sfx")
            if c and c["fs_id"] not in seen:
                seen[c["fs_id"]] = c
        if seen:
            credits = "<h2>SFX credits (Freesound)</h2><ul class=credits>" + "".join(
                f"<li><a href='{html.escape(c.get('url') or '#')}' target=_blank>{html.escape(c['name'])}</a>"
                f" — {html.escape(str(c.get('user')))} ({html.escape(str(c.get('license') or ''))})</li>"
                for c in seen.values()) + "</ul>"

    speeds = "".join(f"<option value={r}>{r:g}&times;</option>" for r in (1, 1.25, 1.5, 1.75, 2))
    audio_block = (f"<div class=play><audio id=player controls src='{html.escape(audio_rel)}'></audio>"
                   f"<select id=rate title='Playback speed, pitch kept ([ slower, ] faster)'>{speeds}</select></div>"
                   if audio_rel else "<em>No master rendered yet — run <code>booth render</code>.</em>")

    stats = (f"{cov}/{tot} script words recorded &middot; {len(sess)} session(s) &middot; "
             f"master {_fmt_t(analysis.get('duration'))} &middot; {len(analysis.get('pieces', []))} takes used")

    return _TEMPLATE.format(title=html.escape(name), stats=stats, audio=audio_block,
                            rows="\n".join(rows), credits=credits,
                            data=json.dumps({"dur": analysis.get("duration")}))


def _sfx_chip(m):
    c = m.get("sfx")
    kind = m.get("kind", "")
    if not c:
        return (f"<span class='chip missing' title='no source found'>⚠ {html.escape(m['text'][:30])}</span>")
    prev = ""
    if c.get("alts"):
        pu = c["alts"][0].get("preview")
        if pu:
            prev = f" data-preview='{html.escape(pu)}'"
    rate = m.get("rate", 1.0) or 1.0
    tempo = f" ×{rate:g}" if abs(rate - 1.0) > 1e-3 else ""
    title = f"{m.get('role', '')}: {c['name']} by {c.get('user')} — {c.get('license')}"
    return (f"<span class='chip {kind}'{prev} title='{html.escape(title)}'>"
            f"♪ {html.escape(m['text'][:26])}{tempo}</span>")


_TEMPLATE = """<!DOCTYPE html><html><head><meta charset=utf-8>
<title>{title} — voice booth review</title>
<style>
:root{{color-scheme:dark}}
body{{font:15px/1.6 -apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;margin:0;background:#15161a;color:#e7e7ea}}
header{{position:sticky;top:0;background:#1c1d23;padding:14px 22px;border-bottom:1px solid #30323b;z-index:5}}
h1{{font-size:18px;margin:0 0 6px}} .stats{{color:#9aa0ad;font-size:13px}}
.play{{display:flex;gap:10px;align-items:center;margin-top:10px}}
audio{{flex:1;height:34px}}
#rate{{background:#2a2c35;color:#e7e7ea;border:1px solid #3a3d48;border-radius:6px;padding:5px 6px;font:inherit}}
main{{max-width:900px;margin:0 auto;padding:18px 22px 80px}}
.row{{display:flex;gap:12px;padding:3px 8px;border-radius:6px;align-items:baseline}}
.row.say{{cursor:pointer}} .row.say:hover{{background:#23252d}}
.tc{{flex:0 0 46px;color:#6b7280;font-variant-numeric:tabular-nums;font-size:12px;text-align:right}}
.body{{flex:1}}
.say.ok .txt{{color:#e7e7ea}}
.say.partial .txt{{color:#e7e7ea;border-bottom:1px dashed #b9872f}}
.say.missing .txt{{color:#8a8f9a;text-decoration:line-through;text-decoration-color:#55585f}}
.say.missing{{opacity:.7}}
.tone{{color:#8aa0c8;font-style:italic;font-size:.9em}}
.listener{{color:#8a6fb0;font-style:italic;font-size:.92em}}
.sfxrow .cue{{color:#c9a24a}} .vocal{{color:#9aa0ad;font-style:italic;font-size:.9em;margin-left:6px}}
.gap{{opacity:.8}}
.retake{{font-size:11px;background:#394150;color:#b7c4dc;border-radius:10px;padding:1px 8px;margin-left:8px}}
.chip{{display:inline-block;font-size:11px;border-radius:10px;padding:1px 8px;margin:0 0 0 6px;cursor:pointer;white-space:nowrap}}
.chip.loop{{background:#2a3a30;color:#8fd3a6;border:1px solid #37553f}}
.chip.oneshot{{background:#33302a;color:#d8bd86;border:1px solid #55492f}}
.chip.missing{{background:#3a2a2a;color:#e0a0a0;border:1px solid #613a3a}}
.credits{{color:#9aa0ad;font-size:13px}} .credits a{{color:#8fb7e8}}
h2{{font-size:15px;color:#c3c7d0;margin-top:30px;border-top:1px solid #30323b;padding-top:16px}}
.legend{{font-size:12px;color:#777d8a;margin-top:4px}} .legend b{{font-weight:600}}
</style></head><body>
<header><h1>{title}</h1><div class=stats>{stats}</div>{audio}
<div class=legend><b style=color:#e7e7ea>plain</b>=recorded &nbsp; <b style="color:#8a8f9a;text-decoration:line-through">struck</b>=not yet recorded &nbsp; <span style=color:#b9872f>dashed</span>=partial &nbsp; ↺=multiple takes (last kept) &nbsp; ♪=SFX</div>
</header>
<main>{rows}{credits}</main>
<script>
var player=document.getElementById('player'), rate=document.getElementById('rate');
function setRate(r){{if(!player)return;player.defaultPlaybackRate=r;player.playbackRate=r;rate.value=String(r);try{{localStorage.setItem('boothRate',r);}}catch(e){{}}}}
if(player){{
  var saved=1;try{{saved=parseFloat(localStorage.getItem('boothRate'))||1;}}catch(e){{}}
  player.preservesPitch=true;
  player.addEventListener('ratechange',function(){{rate.value=String(player.playbackRate);}});
  rate.addEventListener('change',function(){{setRate(parseFloat(rate.value));}});
  setRate([1,1.25,1.5,1.75,2].indexOf(saved)>=0?saved:1);
  document.addEventListener('keydown',function(e){{
    if(e.metaKey||e.ctrlKey||e.altKey||(e.key!=='['&&e.key!==']'))return;
    var rs=[1,1.25,1.5,1.75,2],i=rs.indexOf(player.playbackRate);if(i<0)i=0;
    setRate(rs[Math.max(0,Math.min(rs.length-1,i+(e.key===']'?1:-1)))]);e.preventDefault();
  }});
}}
document.querySelectorAll('.row.say[data-t]').forEach(function(r){{
  r.addEventListener('click',function(){{if(player){{player.currentTime=parseFloat(r.dataset.t);player.play();}}}});
}});
var pv=null;
document.querySelectorAll('.chip[data-preview]').forEach(function(c){{
  c.addEventListener('click',function(e){{e.stopPropagation();if(pv)pv.pause();pv=new Audio(c.dataset.preview);pv.play();}});
}});
</script></body></html>"""


def write(project, analysis, sfx=None, audio_rel=None, out=None):
    out = out or os.path.join(project, "build", "review.html")
    open(out, "w", encoding="utf-8").write(build(project, analysis, sfx, audio_rel))
    return out
