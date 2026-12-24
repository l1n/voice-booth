"""voice-booth command line. See `booth help`."""
import argparse, json, os, re, subprocess, sys, time

from .paths import ROOT, PROJECTS


def proj_dir(name):
    if os.path.isabs(name) or os.path.sep in name:
        return os.path.abspath(name)
    return os.path.join(PROJECTS, name)


def _load_analysis(p):
    ap = os.path.join(p, "build", "analysis.json")
    if not os.path.exists(ap):
        raise SystemExit("no build yet — run: booth build " + os.path.basename(p))
    return json.load(open(ap))


def cmd_new(a):
    from .fetch import import_script
    p = proj_dir(a.name)
    import_script(a.source, p)
    from . import script
    items, words = script.load(os.path.join(p, "script.md"))
    print(f"imported -> {p}")
    print(f"  {len(words)} spoken words, {sum(k['kind']=='say' for k in items)} lines, "
          f"{sum(k['kind']=='sfx' for k in items)} sfx/vocal cues")
    if script.is_prose(os.path.join(p, "script.md")):
        w = json.load(open(os.path.join(p, "project.json")))["work"]
        print(f"podfic of \u201c{w['title']}\u201d" + (f", {w['chapter']} only (a /works/... link without "
              "/chapters/ brings in all of it)" if w.get("chapter") else ""))
        print("check that the author welcomes podfic: their profile usually says")
    print(f"next: booth rec {a.name}")


def cmd_export_script(a):
    """Parsed script as JSON on stdout (consumed by Booth.app)."""
    from . import script
    items, words = script.load(os.path.join(proj_dir(a.name), "script.md"))
    json.dump({"items": items, "words": [w["w"] for w in words]}, sys.stdout, ensure_ascii=False)


def cmd_list(a):
    os.makedirs(PROJECTS, exist_ok=True)
    names = sorted(d for d in os.listdir(PROJECTS)
                   if not d.startswith("_") and os.path.exists(os.path.join(PROJECTS, d, "script.md")))
    print("\n".join(names))


def cmd_rec(a):
    from .record import run_booth
    run_booth(proj_dir(a.name), device=a.device, live_model=a.model,
              roomtone=a.roomtone, no_live=a.no_live)


def cmd_build(a):
    from . import process, progress
    progress.plan(["Transcribing", "Aligning takes", "Review page"])
    p = proj_dir(a.name)
    res = process.analyze(p, model=a.model, silence_cap=a.silence)
    final = not progress.planned("Mixing & mastering")     # `all` writes it once, at the end
    if final:
        progress.stage("Review page")
    _write_review(p, res)
    if final:
        progress.report(1.0)
    print("review -> " + os.path.join(p, "build", "review.html"))


def cmd_sfx(a):
    from . import process, sfx_freesound
    p = proj_dir(a.name)
    ap = os.path.join(p, "build", "analysis.json")
    plan = json.load(open(ap))["sfx_plan"] if os.path.exists(ap) else process.nominal_plan(p)
    token = sfx_freesound.find_token(p, a.token)
    if not token:
        raise SystemExit(
            "No Freesound API token. Get one at https://freesound.org/apiv2/apply/ and either:\n"
            f"  echo YOUR_TOKEN > {os.path.join(p, '.freesound_key')}\n"
            "  or: export FREESOUND_TOKEN=YOUR_TOKEN\n"
            "  or: booth sfx <name> --token YOUR_TOKEN")
    from . import progress
    progress.stage("Sound effects", "searching Freesound")
    srcs = sfx_freesound.resolve_roles(p, plan, token, log=print, allow_nc=a.allow_nc)
    progress.report(0.8)
    got = sum(1 for v in srcs.values() if v)
    print(f"sourced {got}/{len(srcs)} sound roles for {len(plan)} placements "
          f"-> {os.path.join(p, 'build', 'sfx.json')}")
    print("credits  -> " + os.path.join(p, "build", "credits.txt"))
    if not a.no_preview:
        from . import render
        from .process import attach_sources
        prev_plan = plan if os.path.exists(ap) else process.nominal_plan(p)
        out = render.sfx_preview(p, attach_sources(prev_plan, srcs), log=print)
        if out is None:
            print("preview  -> (none: no sound effects to place)")
        else:
            print("preview  -> " + out + ("" if os.path.exists(ap) else "   (estimated timing; re-run after recording)"))
    if os.path.exists(ap):
        _write_review(p, json.load(open(ap)))


def cmd_render(a):
    from . import progress, render
    progress.plan(["Mixing & mastering", "Review page"])
    p = proj_dir(a.name)
    res = _load_analysis(p)
    sfx = None if a.no_sfx else _current_sfx(p, res)
    out = render.build_final(p, res, sfx_manifest=sfx, out_name=a.out, fmt=a.format,
                             target_I=a.lufs, target_TP=a.tp, duck=not a.no_duck, log=print)
    m = render.measure(out)
    print(f"master: {out}\n  {m['I']} LUFS, true peak {m['TP']} dBTP, LRA {m['LRA']}")
    progress.stage("Review page")
    _write_review(p, res, sfx=sfx, audio_rel=os.path.basename(out))
    progress.report(1.0)


def cmd_review(a):
    p = proj_dir(a.name)
    res = _load_analysis(p)
    sfx = _current_sfx(p, res)
    audio = None
    for f in ("master.mp3", "master.wav", "master.opus"):
        if os.path.exists(os.path.join(p, "build", f)):
            audio = f; break
    out = _write_review(p, res, sfx=sfx, audio_rel=audio)
    if a.open:
        subprocess.run(["open", out])
    print(out)


def _current_sfx(p, res):
    """Sourced clips (cue -> file) attached to the latest build's real SFX timings."""
    from .process import attach_sources
    sp = os.path.join(p, "build", "sfx.json")
    if not os.path.exists(sp):
        return None
    d = json.load(open(sp))
    src = d.get("sources") or {}
    return attach_sources(res.get("sfx_plan", []), src)


def _write_review(p, res, sfx=None, audio_rel=None):
    from . import review
    if audio_rel is None:
        for f in ("master.mp3", "master.wav", "master.opus"):
            if os.path.exists(os.path.join(p, "build", f)):
                audio_rel = f; break
    if sfx is None:
        sfx = _current_sfx(p, res)
    return review.write(p, res, sfx=sfx, audio_rel=audio_rel)


def cmd_all(a):
    from . import progress, sfx_freesound
    progress.plan(["Transcribing", "Aligning takes", "Sound effects", "Mixing & mastering", "Review page"])
    cmd_build(a)
    progress.stage("Sound effects")
    p = proj_dir(a.name)
    sp = os.path.join(p, "build", "sfx.json")
    if os.path.exists(sp):
        have = {k for k, v in (json.load(open(sp)).get("sources") or {}).items() if v}
        need = {pl["role"] for pl in _load_analysis(p)["sfx_plan"]}
        if need <= have:
            progress.report(1.0, "reusing the clips already sourced")
            print("sfx: reusing sourced clips (run `booth sfx` to re-source)")
            cmd_render(a)
            return
    if sfx_freesound.find_token(p, a.token):
        try:
            cmd_sfx(a)
        except SystemExit as e:
            print("sfx:", e)
    else:
        print("sfx: (skipped — no Freesound token)")
    cmd_render(a)


def cmd_profile(a):
    from . import profile
    if a.action == "list":
        for n in profile.list_profiles():
            pr = profile.load(n)
            o = pr.get("outro")
            print(f"{n:16s} {pr['loudness']['I']} LUFS  outro: {str(o['seconds']) + ' s' if o else '-'}  ({pr.get('title') or pr['source']})")
        return
    if a.action == "make":
        if len(a.args) < 2:
            raise SystemExit("usage: booth profile make NAME SOURCE [--outro auto|START-END]")
        profile.make(a.args[0], a.args[1], outro=a.outro)
        return
    if a.action == "use":
        if len(a.args) < 2:
            raise SystemExit("usage: booth profile use PROJECT NAME|none")
        p = proj_dir(a.args[0])
        meta_p = os.path.join(p, "project.json")
        meta = json.load(open(meta_p)) if os.path.exists(meta_p) else {}
        name = None if a.args[1] == "none" else a.args[1]
        if name and not profile.load(name):
            raise SystemExit(f"no profile '{name}' (have: {', '.join(profile.list_profiles()) or 'none'})")
        meta["profile"] = name
        if a.amount is not None:
            meta["profile_amount"] = max(0.0, min(1.0, a.amount))
        json.dump(meta, open(meta_p, "w"), indent=1)
        print(f"{a.args[0]}: mic profile -> {name or 'none'}"
              + (f" at {meta.get('profile_amount', 1.0):.0%}" if name else ""))


def cmd_export(a):
    from . import progress, render
    p = proj_dir(a.name)
    if a.name_only:
        print(render.export_title(p))
        return
    fmt = a.format or (os.path.splitext(a.to)[1].lstrip(".").lower() if a.to else "mp3")
    if fmt not in ("mp3", "m4a", "wav", "flac"):
        raise SystemExit(f"unknown format {fmt} (mp3, m4a, wav, flac)")
    dest = a.to or os.path.join(p, "build", "export", f"{render.export_title(p)}.{fmt}")
    if os.path.splitext(dest)[1].lower() != "." + fmt:
        dest += "." + fmt
    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    progress.plan(["Exporting"])
    if a.start is not None and a.end is not None:
        render.export_range(p, dest, a.start, a.end, artist=a.artist, genre=a.genre, log=print)
    else:
        render.export_master(p, dest, target_I=a.lufs, target_TP=a.tp, artist=a.artist, genre=a.genre, log=print)
    progress.report(1.0)


def _clipboard(text):
    import shutil
    for cmd in (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"]):
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, input=text.encode(), check=True)
                return True
            except (OSError, subprocess.CalledProcessError):
                pass
    return False


def _publish_log(p):
    """What `booth publish` did, kept in <project>/build/publish/publish.log for when an upload goes wrong."""
    f = os.path.join(p, "build", "publish", "publish.log") if p else None

    def log(msg):
        if f:
            os.makedirs(os.path.dirname(f), exist_ok=True)
            with open(f, "a") as fh:
                fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
    return log


def _publish_ao3(a, p, d):
    """A podfic's AO3 post: note its links, or lay out the New Work form's fields to paste."""
    from . import ao3, progress, publish
    if not d["ao3_work"]:
        raise SystemExit("this project isn't of a work from AO3, so there's no podfic to post there")
    if a.ao3_audio is not None:
        if a.ao3_audio and not re.match(r"https://[^\s\"'<>]+$", a.ao3_audio):
            raise SystemExit("AO3's player needs an https:// link to the audio file")
        d["ao3_audio"] = a.ao3_audio or None
        print(f"audio for AO3: {a.ao3_audio or 'none'}")
    if a.ao3_url is not None:
        if a.ao3_url and not ao3.parse_url(a.ao3_url):
            raise SystemExit("that isn't an AO3 work's link (https://archiveofourown.org/works/...)")
        d["ao3_url"] = a.ao3_url or None
        print(f"on AO3: {a.ao3_url or 'none'}")
    if a.ao3_audio is not None or a.ao3_url is not None:
        publish.save(p, d)
    if not a.ao3:
        return
    post = ao3.post(d)
    progress.plan(["Preparing audio"])
    progress.stage("Preparing audio", "MP3, which plays in every browser")
    print(f"Audio file (for your host): {publish.audio_for(p, fmt='mp3')}")
    for label, text in ao3.fields(post):
        if text:
            print(f"\n{label}:\n  " + text.replace("\n", "\n  "))
    print("\nWork Text (HTML):\n  " + post["body"].replace("\n", "\n  ") + "\n")
    for x in post["problems"]:
        print(("must fix: " if x["blocking"] else "warning: ") + x["message"])
    if any(x["blocking"] for x in post["problems"]):
        raise SystemExit("not ready for AO3 yet (booth publish NAME --ao3-audio LINK sets the audio's link)")
    if _clipboard(post["body"]):
        print("The work text is on the clipboard: paste it with the editor set to HTML.")
    print("For Inspired by, tick \u201cThis work is a remix, a translation, a podfic, or was inspired by another work\u201d.")
    if not a.no_open:
        subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", ao3.NEW_WORK], check=False)
    print(f"Once it's posted: booth publish {a.name} --ao3-url LINK")


def cmd_publish(a):
    """Upload the master to Soundgasm and open Reddit's submit page (see publish.py)."""
    from . import ao3, progress, publish
    if a.login:
        import getpass
        user = input("Soundgasm username: ").strip()
        pw = getpass.getpass("Soundgasm password: ")
        if not user or not pw:
            raise SystemExit("nothing saved")
        try:
            publish.Soundgasm().login(user, pw)
        except publish.UploadError as e:
            raise SystemExit(str(e))
        publish.save_login(user, pw)
        print(f"saved (only you can read it): {publish.LOGIN_FILE}")
        return
    if a.whysper_login:
        import getpass
        email = input("Whysper email: ").strip()
        pw = getpass.getpass("Whysper password: ")
        if not email or not pw:
            raise SystemExit("nothing saved")
        w = publish.Whysper()
        try:
            try:
                w.login(email, pw, a.code)
            except publish.NeedsCode:
                w.login(email, pw, input("Two-factor code from your authenticator app: ").strip())
        except publish.UploadError as e:
            raise SystemExit(str(e))
        publish.save_whysper_login(email, pw)
        print(f"signed in as {w.name()}; saved (only you can read it): {publish.WHYSPER_LOGIN_FILE}")
        return
    if a.whysper_check:
        w = publish.Whysper()
        try:
            w.ensure(publish.load_whysper_login(), a.code)
        except publish.UploadError as e:
            raise SystemExit(str(e))
        print(f"signed in to Whysper as {w.name()}; new posts default to {w.default_visibility()}")
        return
    login = publish.load_login()
    if not a.name and not a.check:
        raise SystemExit("usage: booth publish NAME [--soundgasm] [--reddit]   (or: booth publish --login)")
    p = proj_dir(a.name) if a.name else None
    d = publish.draft(p) if p else None
    r = publish.rendered(d) if d else None
    if a.json:
        print(json.dumps(dict(d, rendered=r, ao3=ao3.post(d), reddit_urls=publish.reddit_submit_urls(d), problems=publish.reddit_problems(d),
                              offer_search=publish.offer_search_url(d),
                              whysper_problems=publish.whysper_problems(d),
                              whysper_file=publish.whysper_file(p) if os.path.exists(publish.whysper_file(p)) else None,
                              logged_in_as=login and login["username"],
                              whysper_login=bool(publish.load_whysper_login())), ensure_ascii=False))
        return
    if (a.check or a.soundgasm or a.find) and not login:
        raise SystemExit("no Soundgasm login saved yet: booth publish --login")
    if a.check:
        # log in and read the upload form; nothing is uploaded
        s = publish.Soundgasm()
        try:
            plan = publish.upload_plan(s.login(login["username"], login["password"]))
        except publish.UploadError as e:
            raise SystemExit(str(e))
        print(f"logged in as {login['username']}; upload form posts to {plan['action'] or '/upload'}")
        print(f"  file -> {plan['file']} (accepts {plan['accept'] or 'anything'})")
        print(f"  title -> {plan['title']} (max {plan['title_max'] or '?'}), "
              f"description -> {plan['description']} (max {plan['description_max'] or '?'})")
        print(f"  also sends: {', '.join(n for n, _ in plan['fixed']) or 'nothing else'}")
        if r:
            print(f"  this title is {len(r['title'])} characters, the description {len(r['description'])}")
        return
    log = _publish_log(p)
    if a.offer is not None:
        if a.offer and not publish.OFFER_RE.match(a.offer):
            raise SystemExit("that isn't a Reddit post's link (https://www.reddit.com/r/SUB/comments/...)")
        d["script_offer"] = a.offer or None
        publish.save(p, d)
        d = publish.draft(p)
        r = publish.rendered(d)
        print(f"script offer: {a.offer or 'none'}")
    if a.whysper_url is not None:
        if a.whysper_url and not re.match(r"^https://(www\.)?whysper\.me/", a.whysper_url):
            raise SystemExit("that isn't a Whysper link (https://whysper.me/p/...)")
        d["whysper_url"] = a.whysper_url or None
        publish.save(p, d)
        print(f"on Whysper: {a.whysper_url or 'none'}")
        return
    if a.ao3 or a.ao3_audio is not None or a.ao3_url is not None:
        _publish_ao3(a, p, d)
        return
    if a.whysper_draft:
        # upload the audio and save the post as a draft on Whysper, for you to look over and publish
        if d.get("whysper_url") and not a.again:
            raise SystemExit(f"already on Whysper: {d['whysper_url']}\n(run again with --again to make another)")
        bad = [x["message"] for x in publish.whysper_problems(d) if x["blocking"]]
        if bad:
            raise SystemExit("not sending it to Whysper yet:\n  " + "\n  ".join(bad))
        for x in publish.whysper_problems(d):
            print("warning: " + x["message"])
        if not a.yes and input("Upload to Whysper and save the post there as a draft? [y/N] ").strip().lower() != "y":
            raise SystemExit("not uploaded")
        progress.plan(["Preparing audio", "Uploading to Whysper", "Waiting for Whysper", "Saving the draft"])
        progress.stage("Preparing audio", "AAC 256k, which Whysper plays as uploaded")
        w = publish.Whysper(log=log)
        try:
            w.ensure(publish.load_whysper_login(), a.code)
            path = publish.audio_for(p, artist=login and login["username"], fmt="m4a", log=log)
            log(f"whysper: uploading {os.path.basename(path)} ({os.path.getsize(path)} bytes) as {w.name()}")
            progress.stage("Uploading to Whysper", os.path.basename(path))
            key = w.upload(path, on_progress=progress.report)
            progress.stage("Waiting for Whysper", "it analyzes and stores the audio")
            track = w.process(key, d["whysper_title"],
                              on_phase=lambda ph: progress.stage("Waiting for Whysper", ph or ""))
            log(f"whysper: track {track.get('id')} ready")
            progress.stage("Saving the draft", "")
            post = w.draft(publish.whysper_payload(d, track["id"], w.default_visibility()))
        except publish.UploadError as e:
            log(f"whysper: {e}")
            raise SystemExit(str(e))
        url = publish.whysper_post_url(post, w.site)
        d["whysper_url"] = url
        publish.save(p, d)
        log(f"whysper: draft saved: {url}")
        print(f"Saved as a draft on Whysper: {url}")
        try:
            sc = w.link_script(post)
        except publish.UploadError as e:
            sc = None
            log(f"whysper: couldn't look for the script: {e}")
        if sc:
            d["whysper_script"] = publish.whysper_post_url(sc, w.site)
            publish.save(p, d)
            log(f"whysper: linked the script: {d['whysper_script']}")
            print(f"Linked the writer's script on Whysper: {d['whysper_script']}")
        elif not d["ao3_work"]:
            print("The writer's script isn't on Whysper under that name: link it in the draft if it's there.")
        print("Look it over there (tags, visibility), then publish it.")
        if not a.no_open:
            subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", url], check=False)
        return
    if a.whysper:
        # Whysper has no public API: export the file, lay out the post, and open its upload page
        for x in publish.whysper_problems(d):
            print(("must fix: " if x["blocking"] else "warning: ") + x["message"])
        progress.plan(["Preparing audio"])
        progress.stage("Preparing audio", "AAC 256k, which Whysper plays as uploaded")
        path = publish.audio_for(p, artist=login and login["username"], fmt="m4a")
        print(f"Audio file (upload it, or drag it in): {path}")
        print(f"\nTitle:\n  {d['whysper_title']}\n\nTags:\n  {', '.join(d['whysper_tags'])}\n\nBody:\n  "
              + r["whysper_body"].replace("\n", "\n  "))
        if any(t.startswith("Script:@") for t in d["whysper_tags"]):
            print("  (the Script:@ credit uses the writer's scriptbin name: check it's theirs on Whysper)")
        if d.get("soundgasm_url"):
            print(f"\nAlso posted on:\n  {d['soundgasm_url']}")
        print("\n" + ("The body is on the clipboard." if _clipboard(r["whysper_body"]) else ""))
        if not a.no_open:
            subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", publish.WHYSPER + "/create/upload"], check=False)
        print(f"Once it's posted: booth publish {a.name} --whysper-url LINK")
        return
    if a.find_offer:
        u = publish.offer_search_url(d)
        print(u)
        if not a.no_open:
            subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", u], check=False)
        return
    if a.wait is None:
        a.wait = 300 if a.soundgasm else 0
    if a.find:
        # look for this title on your profile (Soundgasm takes a few minutes to process an upload)
        s = publish.Soundgasm(log=log)
        try:
            s.login(login["username"], login["password"])
            url = s.find(r["title"], wait=a.wait)
        except publish.UploadError as e:
            log(f"error: {e}")
            raise SystemExit(str(e))
        if not url:
            raise SystemExit("not on your Soundgasm profile yet" + (
                f" (uploaded {d['uploaded']}; Soundgasm takes a few minutes to process an upload)" if d.get("uploaded") else ""))
        d.update(soundgasm_url=url, uploaded=d.get("uploaded") or time.strftime("%Y-%m-%d %H:%M:%S"))
        publish.save(p, d)
        print(f"on Soundgasm: {url}")
    if a.soundgasm:
        if not a.again and (d.get("soundgasm_url") or d.get("uploaded")):
            raise SystemExit(f"already on Soundgasm: {d['soundgasm_url']}" if d.get("soundgasm_url") else
                             f"already uploaded {d['uploaded']}; Soundgasm may still be processing it "
                             f"(booth publish {a.name} --find looks for it)")
        print(f"Title:\n  {r['title']}\nDescription:\n  " + r["description"].replace("\n", "\n  "))
        if not a.yes and input("Upload to Soundgasm now? It goes public on your profile. [y/N] ").strip().lower() != "y":
            raise SystemExit("not uploaded")
        progress.plan(["Preparing audio", "Uploading to Soundgasm", "Waiting for Soundgasm"])
        progress.stage("Preparing audio", "logging in")
        s = publish.Soundgasm(log=log)
        lock = publish.upload_lock()     # one upload at a time  # noqa: F841
        try:
            page = s.login(login["username"], login["password"])
            plan = publish.upload_plan(page)
            if not a.again and (there := s.find(r["title"])):
                raise publish.UploadError(f"Your Soundgasm profile already has a sound with this title: {there}\n"
                                          f"If it's this one, booth publish {a.name} --find records it; --again uploads another copy.")
            before = set(s.sounds())
            path = publish.audio_for(p, plan["accept"], artist=login["username"])
            progress.stage("Uploading to Soundgasm", os.path.basename(path))
            landed = s.upload(path, r["title"], r["description"], upload_page=page, on_progress=progress.report)
            # it's taken: note that now, so a second click can't upload it twice
            d.update(soundgasm_url=None, uploaded=time.strftime("%Y-%m-%d %H:%M:%S"), file=os.path.basename(path))
            publish.save(p, d)
            progress.stage("Waiting for Soundgasm", "it takes a few minutes to process an upload")
            url = s.find(r["title"], before, landed, wait=a.wait, on_wait=progress.report)
        except publish.UploadError as e:
            log(f"error: {e}")
            raise SystemExit(str(e))
        if not url and not s.confirmed:
            raise SystemExit(f"Soundgasm showed its upload form again without saying the upload went through, "
                             f"and it hasn't appeared on your profile. If it doesn't show up, upload again: "
                             f"booth publish {a.name} --soundgasm --again  (--find picks it up if it does)")
        if not url:
            print(f"Uploaded. Soundgasm is still processing it; booth publish {a.name} --find "
                  "picks up the link once it shows up on your profile.")
            return
        d.update(soundgasm_url=url)
        publish.save(p, d)
        print(f"on Soundgasm: {url}")
    if a.reddit:
        d = publish.draft(p)
        problems = publish.reddit_problems(d)
        for x in problems:
            print(("not posting: " if x["blocking"] else "warning: ") + x["message"])
        urls = publish.reddit_submit_urls(d)
        if not urls:
            raise SystemExit("upload to Soundgasm first: booth publish NAME --soundgasm" if not d.get("soundgasm_url")
                             else "none of its subreddits takes this post")
        body = publish.rendered(d)["body"]
        print(("The post's body is on the clipboard; paste it into the post." if _clipboard(body)
               else "Paste this as the post's body:\n\n" + body + "\n"))
        for u in urls:
            print(u)
            if not a.no_open:
                opener = "open" if sys.platform == "darwin" else "xdg-open"
                subprocess.run([opener, u], check=False)
    if not (a.soundgasm or a.reddit):
        state = f"on Soundgasm: {d['soundgasm_url']}" if d.get("soundgasm_url") else "not uploaded yet"
        print(f"{state}\nSoundgasm login: {login['username'] if login else 'none saved (booth publish --login)'}\n")
        print(f"Soundgasm title:\n  {r['title']}\n\nDescription:\n  " + r["description"].replace("\n", "\n  "))
        print(f"\nReddit ({', '.join('r/' + x for x in d['subreddits']) or 'no subreddit set'}):\n  {r['reddit_title']}")
        print("\nBody:\n  " + r["body"].replace("\n", "\n  "))
        print(f"\nEdit any of it in {os.path.join(p, 'publish.json')}")


def cmd_models(a):
    """Download the whisper models Booth uses (about 640 MB, once)."""
    from . import asr, progress
    progress.plan(["Downloading models"])
    progress.stage("Downloading models", "speech recognition, about 640 MB (first time only)")
    names = list(asr.ALL_MODELS)
    for k, name in enumerate(names):
        def hook(done, total, k=k, name=name):
            if total > 0:
                progress.report((k + done / total) / len(names), f"{name}: {done / 1e6:.0f} of {total / 1e6:.0f} MB")
        print("ok  ", asr.model_path(name, on_progress=hook))
    progress.report(1.0, "done")


def cmd_import_audio(a):
    """Add an audio file recorded elsewhere as a new session of a project."""
    import subprocess, time as _t
    from .asr import BIN
    p = proj_dir(a.name)
    if not os.path.exists(os.path.join(p, "script.md")):
        raise SystemExit(f"no project at {p}")
    if not os.path.exists(a.file):
        raise SystemExit(f"no such file: {a.file}")
    sid = _t.strftime("%Y%m%d-%H%M%S")
    d = os.path.join(p, "sessions", sid)
    os.makedirs(d, exist_ok=False)
    out = os.path.join(d, "audio.flac")
    r = subprocess.run([os.path.join(BIN, "ffmpeg"), "-hide_banner", "-loglevel", "error", "-i", a.file,
                        "-vn", "-ac", "1", "-ar", "48000", "-c:a", "flac", "-sample_fmt", "s32", out])
    if r.returncode != 0:
        import shutil
        shutil.rmtree(d, ignore_errors=True)
        raise SystemExit("couldn't read that audio file")
    import soundfile as sf
    dur = sf.info(out).duration
    json.dump({"sr": 48000, "roomtone": None, "markers": [], "recorded": _t.strftime("%Y-%m-%d %H:%M:%S"),
               "duration": round(dur, 2), "source": "import", "file": os.path.basename(a.file)},
              open(os.path.join(d, "session.json"), "w"), indent=1)
    print(f"imported {os.path.basename(a.file)} ({dur / 60:.1f} min) as session {sid}")


def cmd_fx_preview(a):
    """Render a stretch of a session with an effect (plus a little context) to a wav, for auditioning."""
    import numpy as np, soundfile as sf
    from . import fx
    from .process import list_sessions, load_audio
    p = proj_dir(a.name)
    sess = next((s for s in list_sessions(p) if s["sid"] == a.sid), None)
    if sess is None:
        raise SystemExit(f"no session {a.sid}")
    x, sr = load_audio(sess["audio"])
    if sr != fx.SR:
        from .dsp import resample_poly
        x = resample_poly(x, fx.SR, sr).astype(np.float32)
    ctx = 0.5
    a0, b1 = max(0.0, a.t0 - ctx), min(len(x) / fx.SR, a.t1 + ctx)
    seg = x[int(a0 * fx.SR): int(b1 * fx.SR)]
    y = fx.apply(seg, [(a.t0 - a0, a.t1 - a0, a.fx)]) if a.fx != "none" else seg
    pk = float(np.abs(y).max()) or 1.0
    y = y * min(10 ** (-1 / 20) / pk, 10 ** (-20 / 20) / max(1e-6, float(np.sqrt((seg ** 2).mean()))))
    sf.write(a.out, y.astype(np.float32), fx.SR, subtype="PCM_16")
    print(a.out)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="booth", description="script-aware recording booth")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("new", help="import a script (scriptbin or AO3 URL, or a local file)")
    s.add_argument("source"); s.add_argument("name"); s.set_defaults(fn=cmd_new)
    s = sub.add_parser("export-script", help="parsed script as JSON (for Booth.app)")
    s.add_argument("name"); s.set_defaults(fn=cmd_export_script)
    s = sub.add_parser("list", help="list projects"); s.set_defaults(fn=cmd_list)
    s = sub.add_parser("rec", help="record a take, following the script live")
    s.add_argument("name"); s.add_argument("--device"); s.add_argument("--model", default="base.en")
    s.add_argument("--roomtone", type=float, default=3.0); s.add_argument("--no-live", action="store_true")
    s.set_defaults(fn=cmd_rec)
    s = sub.add_parser("build", help="transcribe, resolve takes, write review")
    s.add_argument("name"); s.add_argument("--model", default="small.en")
    s.add_argument("--silence", type=float, default=3.0); s.set_defaults(fn=cmd_build)
    s = sub.add_parser("sfx", help="source SFX from Freesound (works before recording)")
    s.add_argument("name"); s.add_argument("--token")
    s.add_argument("--allow-nc", action="store_true", help="also allow CC BY-NC clips")
    s.add_argument("--no-preview", action="store_true", help="skip the SFX-only preview render")
    s.set_defaults(fn=cmd_sfx)
    s = sub.add_parser("render", help="mix + master to a target loudness")
    s.add_argument("name"); s.add_argument("--out", default="master")
    s.add_argument("--format", default="mp3", choices=["mp3", "wav", "opus"])
    s.add_argument("--lufs", type=float, default=-16.0); s.add_argument("--tp", type=float, default=-1.5)
    s.add_argument("--no-sfx", action="store_true"); s.add_argument("--no-duck", action="store_true")
    s.set_defaults(fn=cmd_render)
    s = sub.add_parser("review", help="(re)write the HTML review page")
    s.add_argument("name"); s.add_argument("--open", action="store_true"); s.set_defaults(fn=cmd_review)
    s = sub.add_parser("profile", help="mic profiles: make NAME SOURCE | use PROJECT NAME | list")
    s.add_argument("action", choices=["make", "use", "list"]); s.add_argument("args", nargs="*")
    s.add_argument("--outro", help="lift the sign-off from the source: auto | START-END seconds")
    s.add_argument("--amount", type=float, help="with use: how much of the EQ match to apply, 0..1")
    s.set_defaults(fn=cmd_profile)
    s = sub.add_parser("export", help="master the last mix into mp3 / m4a / wav / flac")
    s.add_argument("name"); s.add_argument("--to", help="destination file (default build/export/<title>.<fmt>)")
    s.add_argument("--format", choices=["mp3", "m4a", "wav", "flac"])
    s.add_argument("--lufs", type=float, default=-16.0); s.add_argument("--tp", type=float, default=-1.5)
    s.add_argument("--name-only", action="store_true", help="just print the suggested title")
    s.add_argument("--artist", help="performer (artist tag)")
    s.add_argument("--start", type=float, help="export only from here (master seconds) ...")
    s.add_argument("--end", type=float, help="... to here")
    s.add_argument("--genre", help="genre tag (default Audio Roleplay, or Podfic)")
    s.set_defaults(fn=cmd_export)
    s = sub.add_parser("models", help="download the whisper models (once, about 640 MB)")
    s.set_defaults(fn=cmd_models)
    s = sub.add_parser("import-audio", help="add an audio file recorded elsewhere as a session")
    s.add_argument("name"); s.add_argument("file"); s.set_defaults(fn=cmd_import_audio)
    s = sub.add_parser("fx-preview", help="audition an effect on a stretch of a session")
    s.add_argument("name"); s.add_argument("--sid", required=True)
    s.add_argument("--t0", type=float, required=True); s.add_argument("--t1", type=float, required=True)
    s.add_argument("--fx", required=True); s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_fx_preview)
    s = sub.add_parser("publish", help="upload to Soundgasm, then open Reddit's submit page")
    s.add_argument("name", nargs="?")
    s.add_argument("--soundgasm", action="store_true", help="upload the master (asks first)")
    s.add_argument("--reddit", action="store_true", help="open Reddit's submit page; the body goes on the clipboard")
    s.add_argument("--login", action="store_true", help="save your Soundgasm login (only you can read it)")
    s.add_argument("--check", action="store_true", help="log in and read Soundgasm's upload form; uploads nothing")
    s.add_argument("--yes", action="store_true", help="don't ask before uploading")
    s.add_argument("--again", action="store_true", help="upload even if this project is already up")
    s.add_argument("--find", action="store_true", help="look for this title on your Soundgasm profile and note its link")
    s.add_argument("--offer", metavar="URL", help="the writer's script offer on Reddit; the post links it instead of the script")
    s.add_argument("--find-offer", action="store_true", help="open Reddit's search for the writer's script offer")
    s.add_argument("--whysper", action="store_true", help="export the audio for Whysper, lay out its post, open its upload page")
    s.add_argument("--whysper-url", metavar="URL", help="note the Whysper post's link once it's up")
    s.add_argument("--whysper-login", action="store_true", help="save your Whysper login (asks for it)")
    s.add_argument("--whysper-check", action="store_true", help="check that Booth can sign in to Whysper")
    s.add_argument("--whysper-draft", action="store_true",
                   help="upload to Whysper and save the post there as a draft (asks first)")
    s.add_argument("--code", metavar="CODE", help="a two-factor code, if Whysper asks for one")
    s.add_argument("--ao3", action="store_true", help="lay out a podfic's AO3 post and open AO3's New Work page")
    s.add_argument("--ao3-audio", metavar="URL", help="the direct link to the audio file on your own host, for AO3's player")
    s.add_argument("--ao3-url", metavar="URL", help="note the AO3 post's link once it's up")
    s.add_argument("--wait", type=float, default=None,
                   help="seconds to wait for Soundgasm to process an upload (default 300 after an upload, 0 for --find)")
    s.add_argument("--no-open", action="store_true", help="print Reddit's URL instead of opening it")
    s.add_argument("--json", action="store_true", help="the draft as JSON (for Booth.app)")
    s.set_defaults(fn=cmd_publish)
    s = sub.add_parser("all", help="build + sfx + render + review")
    s.add_argument("name"); s.add_argument("--model", default="small.en"); s.add_argument("--token")
    s.add_argument("--allow-nc", action="store_true")
    s.add_argument("--silence", type=float, default=3.0); s.add_argument("--out", default="master")
    s.add_argument("--format", default="mp3", choices=["mp3", "wav", "opus"])
    s.add_argument("--lufs", type=float, default=-16.0); s.add_argument("--tp", type=float, default=-1.5)
    s.add_argument("--no-sfx", action="store_true"); s.add_argument("--no-duck", action="store_true")
    s.add_argument("--no-preview", action="store_true")
    s.set_defaults(fn=cmd_all)
    a = ap.parse_args(argv)
    _confine(a)
    a.fn(a)


def _is_url(s):
    return "://" in (s or "")


def _confine(a):
    """Lock this run down to what its command needs before doing anything (see sandbox.py)."""
    from . import sandbox
    from .paths import HOME, MODELS
    # paths on the command line, made absolute first (the working folder may be off limits after)
    for k in ("source", "file", "to"):
        v = getattr(a, k, None)
        if v and not _is_url(v):
            setattr(a, k, os.path.abspath(os.path.expanduser(v)))
    if a.cmd == "fx-preview":
        a.out = os.path.abspath(a.out)
    if getattr(a, "name", None) and (os.path.isabs(a.name) or os.path.sep in a.name):
        a.name = os.path.abspath(a.name)
    if a.cmd == "profile":
        if a.action == "make" and len(a.args) > 1 and not _is_url(a.args[1]):
            a.args[1] = os.path.abspath(os.path.expanduser(a.args[1]))
        if a.action == "use" and a.args and os.path.sep in a.args[0]:
            a.args[0] = os.path.abspath(a.args[0])

    for d in (HOME, MODELS, os.path.join(HOME, "profiles")):
        os.makedirs(d, exist_ok=True)
    pol = sandbox.Policy(rw=[HOME, MODELS])
    projects = [a.name] if getattr(a, "name", None) else []
    if a.cmd == "profile" and a.action == "use" and a.args:
        projects.append(a.args[0])
    for n in projects:
        p = proj_dir(n)
        pol.rw.append(p if os.path.exists(p) else os.path.dirname(p))
    for k in ("source", "file"):
        v = getattr(a, k, None)
        if v and not _is_url(v):
            pol.ro.append(v)
    if a.cmd == "profile" and a.action == "make" and len(a.args) > 1 and not _is_url(a.args[1]):
        pol.ro.append(a.args[1])
    for out in (getattr(a, "to", None), a.out if a.cmd == "fx-preview" else None):
        if out:
            os.makedirs(os.path.dirname(out), exist_ok=True)
            pol.rw.append(os.path.dirname(out))

    # the web: only for commands that download something
    from .asr_models import ALL_MODELS
    models_missing = any(not os.path.exists(os.path.join(MODELS, f"ggml-{m}.bin")) for m in ALL_MODELS)
    pol.web = (a.cmd in ("models", "sfx")
               or (a.cmd == "publish" and (a.login or a.check or a.soundgasm or a.find
                                           or a.whysper_login or a.whysper_check or a.whysper_draft))
               or (a.cmd == "new" and _is_url(a.source))
               or (a.cmd == "profile" and a.action == "make" and len(a.args) > 1 and _is_url(a.args[1]))
               or (a.cmd == "all" and not a.no_sfx)
               or (a.cmd in ("build", "rec", "all") and models_missing))
    if a.cmd == "rec" and not a.no_live:
        from .asr_models import LIVE_PORT
        pol.local_ports.append(LIVE_PORT)
    sandbox.confine(pol)
    try:
        os.chdir(HOME)
    except OSError:
        pass


if __name__ == "__main__":
    main()
