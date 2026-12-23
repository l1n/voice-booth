<p align="center"><img src="docs/icon.png" width="128" alt=""></p>

# voice-booth

[![tests](https://github.com/l1n/voice-booth/actions/workflows/tests.yml/badge.svg)](https://github.com/l1n/voice-booth/actions/workflows/tests.yml)

A recording booth for performing scripts, for macOS. Booth shows the whole script as a
teleprompter that follows your voice, works out which reading of each line to keep (re-read
a line and the newest one wins), finds sound effects for the script's cues on Freesound, and
hands back an edited, mixed and mastered file — which you can then edit as text.

Everything runs on your machine: whisper.cpp for speech recognition, ffmpeg and
numpy/scipy for audio, and Praat (through parselmouth) for voice measures, all from a
pinned Nix runtime.

![Recording: the script follows your voice, with a waveform under each line you've read](docs/recording.png)

![Review: the master as text, with a pending cut, a corrected word and an effect](docs/review.png)

## Getting started

Booth needs macOS 14 or later on Apple silicon.

**The app.** `Booth-macos-arm64.zip` (from the latest
[CI run](https://github.com/l1n/voice-booth/actions/workflows/tests.yml)'s artifacts) holds a
standalone Booth.app (about 95 MB, a 32 MB download) that carries its own Python, whisper.cpp and ffmpeg. On first
launch it downloads the speech models (about 640 MB, once). It's signed ad hoc, not notarized,
so macOS blocks it the first time: open it, then allow it in System Settings ▸ Privacy &
Security ▸ Open Anyway. For sound effects, get a free
[Freesound API key](https://freesound.org/apiv2/apply/) and enter it in Booth ▸ Freesound API Key….

**From source.** You need [Nix](https://nixos.org/download) with flakes and Xcode (for the
Swift compiler).

```
./booth models       # builds the Nix runtime, then downloads the whisper models (~640 MB, once)
macos/build.sh       # builds Booth.app next to this README, running the pipeline from here
macos/package.sh     # or: builds the standalone app and its zip in dist/
```

A Booth.app from `build.sh` runs the pipeline through `./booth` in this folder, so keep it here.
Its Freesound key goes in `.freesound_key` or `$FREESOUND_TOKEN`.

## Scripts

Start a project from a [scriptbin.works](https://scriptbin.works) link, a work on
[AO3](https://archiveofourown.org) (see [Podfics](#podfics)), or a Markdown file
(File ▸ New Project from Script…). In a script, Booth understands the usual notation:

| Notation | Meaning |
|---|---|
| `[...]` or `<...>` | the listener's line: a pause |
| `[SFX: door opens]` | a sound effect, sourced from Freesound |
| `[sits down, rain sfx]`, `[phone starts buzzing]` | also sound effects, in scripts that don't write `SFX:` |
| `[rain sfx ends]`, `[sfx pause]` | the running sound stops |
| `[laughs]` | a non-verbal for you to perform |
| `(softly)` | a tone note for the line |
| `*word*` | emphasis |

## Podfics

Give New Project a link to a work on AO3 to record a podfic of it. A `/works/…` link brings in every
chapter; a `/works/…/chapters/…` link brings in only that chapter. The script starts with the title and
author, then has the chapter headings and the text. The summary and notes go in `instructions.md`.

AO3 turns programs away when it's busy, and some works show only to logged-in users. For those,
open the work in your browser, choose **Download ▸ HTML**, and pick that file in New Project. Before
you record, check that the author welcomes podfic; their profile usually says.

A fic is prose, so (parentheses) and [brackets] are read out like the rest. For a sound effect,
add `[SFX: door opens]` to the project's `script.md`.

## Recording

- **Record** (⌘R) captures 3 s of room tone, then scrolls the script with the current line
  following your voice. Click a line, or use ⌘↑/⌘↓, to move the cursor yourself.
- Fluffed a line? Press **Space** (or clap) and read it again, or just start it over. The
  newest reading is kept and the earlier one is shown struck through under the line.
  Repeats the script asks for ("Go back to sleep. Go back to sleep.") are kept.
- Record as many sessions as you like; **Build & Master** (⌘B) uses all of them.

## Review

The Review tab is the master's transcript. Select words, then **⌫** to cut them, **↩** to
correct the text, **Space** to play, **⌘Z** to undo. Right-click for effects (echo, reverb,
distant, muffled, telephone, pitch, louder/quieter, fades), with a preview. **Apply** (⌘↩)
re-renders. Edits are anchored to your recordings, so they survive rebuilds and new takes.

## Mix and master

The voice is cleaned up (high-pass, denoise, de-ess, levelling) and mixed over the sound
effects, which duck under it. Each effect sits at its own angle in the headphones, and a
clip that's used again moves to the other side. The master goes to −16 LUFS with
true-peak limiting at −1.5 dBTP.

**Mic profiles** match new recordings to an earlier release of yours (an audio file, or a
soundgasm.net post link). Booth measures the release's EQ balance, bass roll-off and noise
floor, plus pitch, HNR and CPPS with Praat (the same measures as the
[Tessitura trainer](https://l1n.github.io/praat.github.io/)), and fits the cleanup and EQ to
them. It can also lift the release's outro and add it to the end of new recordings.

## Files

The File menu works like Audacity's. **Save Project As…** and **Back Up Project…** copy the
whole project (recordings, edits, mix); Save As continues in the copy. **Export** writes MP3,
M4A, WAV or FLAC, tagged with the title, artist and script writer, with a link to the script.
**Export Selected Audio…** exports just the words selected in Review. **Import ▸ Audio…**
adds a recording made elsewhere as a new session.

The standalone app keeps your projects in its library, inside its sandbox container:
`~/Library/Containers/local.voicebooth.Booth/Data/Documents/Booth`. **Show Project in Finder**
goes there. Opening a project from somewhere else copies it into the library, and Save As to
somewhere else saves a copy there.

## Publishing

**File ▸ Publish…** (⇧⌘P) uploads the master to [Soundgasm](https://soundgasm.net) and then
opens Reddit's submit page for the post, or prepares a post for [Whysper](https://whysper.me). The sheet starts from the script page: the title with
all its tags, "Script by u/writer", the script's summary and a link to it. On Reddit the title
gets `[Script Fill]` after the name. Edit any of it; your changes are kept with the project.

- **Soundgasm** has no API, so Booth logs in as you and submits its upload form. Save your login
  once with **Booth ▸ Soundgasm Login…**. It's kept in your library, readable only by you, and
  sent only to soundgasm.net. Booth asks before every upload, since an upload goes public on
  your profile. Soundgasm takes a few minutes to process an upload before it shows up there, so
  Booth waits, and keeps checking while the Publish window is open. It won't upload a release
  twice, even while the first copy is still processing. Soundgasm quietly turns down a title over
  256 characters or any emoji, so its title drops tags from the end to fit and leaves emoji out
  (the Reddit title keeps them). What each upload did is logged in the project's
  `build/publish/publish.log`.
- **Reddit's** API needs Reddit's approval these days, so Booth doesn't post for you. It opens the
  submit page with the title and the Soundgasm link filled in, and copies the post's body for
  you to paste. You pick flair and click Post.
- **Whysper** hosts the audio and the post together. It has no public API, so Booth uses the API
  its own site does, signed in as you: save your login once with **Booth ▸ Whysper Login…**. It's
  kept in your library, readable only by you, and sent only to Whysper, with the session it opens,
  so a two-factor code is asked for only when Whysper signs you out. **Upload as Draft…** exports
  the master as AAC 256k, which Whysper plays as uploaded without re-encoding. It sends the file
  straight to Whysper's storage, waits while Whysper processes it, and saves the post as a draft
  with your default visibility. Nothing goes public until you check it on Whysper and publish it
  there. The Whysper tab lays out the post the way Whysper wants it: a title of at most 100
  characters with no tags, then the tags. Booth adds NSFW, Audio, Script Fill and a
  `Script:@writer` credit to the script's tags; the credit uses the writer's scriptbin name. It
  stops a post with no flair or two, and flags a missing gender tag and fewer than three content
  tags. Whysper's opt-in content tags can go in `publish.local.json` as rules under `"whysper"`,
  like a subreddit's. Without a login, **Export Audio Only** gives you the file, and each field
  has a Copy button.

- **AO3**, for podfics. AO3 has no API and doesn't host audio, so Booth lays out the fields of its
  New Work form for you to paste: `[Podfic] Title`, the fic's rating, warnings, fandoms and tags, the
  Podfic, Podfic Length and Audio Format tags, and the fic's link for "inspired by". Put the audio
  file on a host of your own and give Booth its direct link; the work text then has a player, a
  download link, the length and the credit. Without one, it links your Soundgasm upload instead.
  A podfic's Soundgasm, Reddit and Whysper posts are titled `[Podfic] Title by author` and credit the
  author and the fic, with no Script Fill tag.

Which subreddits a post goes to can follow its title, set in `publish.local.json` in your
library: `{"subreddits": [{"match": "\\[F4M\\]", "to": ["SomeSub"]}, {"match": ".", "to": ["OtherSub"]}]}`.
The first rule whose pattern matches the title wins.

Subreddits change their rules, so the same file can hold each one's, under `"rules"`:

```json
"rules": {"SomeSub": {
  "rename": {"Old Tag": "New Tag"},
  "split_gender_slash": true,
  "no_words_between_tags": true,
  "mandatory": ["Warning Tag", "Another Warning"],
  "needs": [{"if": "some act", "tag": "Its Warning Tag"}],
  "min_content_tags": 5,
  "disclaimer": {"if": "some tag", "text": "Made by an adult, for adults."},
  "link_offer": true,
  "not_allowed": ["some content tag"],
  "banned_words": ["some word"]
}}
```

In the Reddit title, retired tags are renamed, `[F4F/TF]` becomes `[F4F] [F4TF]`, stray words
between tags are dropped, and mandatory tags move to just after `[Script Fill]`. A disclaimer the
subreddit wants is added to the body. A missing mandatory tag, too few content tags, banned words
and a missing script offer link are flagged before Reddit opens. A post with content a subreddit
no longer takes isn't opened there at all; that's judged by the script's own tags, so leaving a
tag off the post doesn't count. Many subreddits want a fill to link the writer's script offer on
Reddit rather than the script: **Find on Reddit** searches the writer's posts for it, and the
link you paste into **Script offer on Reddit** replaces the script's in the post.

## Sandboxing

Booth decodes audio it downloads (Freesound clips, releases you make mic profiles from) with ffmpeg and
libsndfile. If one of those files ever exploited a decoder bug, it should find nothing else of
yours to read or change.

- **The standalone app** runs in the macOS App Sandbox, and so does everything it starts. It can
  reach its own container (your library and the speech models), files you pick in an Open or
  Save panel, the microphone, the network, and its own whisper-server on localhost.
- **Every `booth` command** locks itself down before it starts work (`src/booth/sandbox.py`),
  using Landlock on Linux (kernel 5.19+, or 6.7+ for the network rules) and Seatbelt on macOS.
  Each run can read and write only your library, the models, the temp folder and the paths
  named on its command line. It can also read its own code and the system, but nothing else in
  your home folder. It gets the web (ports 80 and 443) only when it has to download or upload
  something (`new` from a URL, `sfx`, `models`, `profile make` from a URL, a missing model, or
  `publish` to Soundgasm).
  `BOOTH_NO_SANDBOX=1` turns this off, and `BOOTH_REQUIRE_SANDBOX=1` makes a missing sandbox
  an error.
- The Booth.app that `build.sh` makes isn't sandboxed itself (it runs from your checkout and
  Nix store), but the pipeline runs it starts are.

## Sound effects

Cues map to a small set of sound roles (doors and footsteps, clothing, sheets, bed, rain,
fireplace, café), each sourced once so repeated cues sound consistent. A bed (rain, a
fireplace) runs until the next cue or a stop; incidental sounds (a phone buzzing, a zipper,
pouring, a knock) play over it. Tempo words in the cue's bracket (slow, faster, quicker)
change the playback rate. Add your own roles in `sfxroles.local.json`;
the format is in [`src/booth/sfxroles.py`](src/booth/sfxroles.py). Only CC0 and CC-BY
clips are used by default, and `build/credits.txt` lists the attributions CC-BY requires.

## Command line

```
./booth new <scriptbin-url|file.md> <name>    # start a project
./booth new <ao3-url|saved.html> <name>       # start a podfic of a work on AO3
./booth rec <name>                            # record in the terminal
./booth all <name>                            # build + sfx + render + review
./booth export <name> --to out.m4a [--artist NAME] [--start S --end E]
./booth import-audio <name> <file>
./booth profile make NAME <file|url> [--outro auto]
./booth profile use <name> NAME [--amount 0..1]
./booth publish --login                       # save your Soundgasm login
./booth publish <name>                        # show the post (edit it in <project>/publish.json)
./booth publish <name> --soundgasm --reddit   # upload (asks first), then open Reddit
./booth publish <name> --find                 # pick up the link once Soundgasm has processed it
./booth publish <name> --offer <reddit-url>   # link the writer's script offer (--find-offer searches)
./booth publish --whysper-login               # save your Whysper login (--whysper-check tries it)
./booth publish <name> --whysper-draft        # upload to Whysper as a draft (asks first; --code for 2FA)
./booth publish <name> --whysper              # or: export for Whysper and lay out its post yourself
./booth publish <name> --ao3 --ao3-audio <url> # a podfic: lay out its AO3 post, playing the file at that link
```

## Tests

```
result/bin/python3 -I tests/unit_test.py
result/bin/python3 -I tests/dsp_test.py                   # booth.dsp matches scipy.signal
result/bin/python3 tests/make_synth.py projects/_synth    # synthetic sessions (macOS `say`)
./booth sfx _synth                                        # needs a Freesound token
result/bin/python3 -I tests/regression.py projects/_synth
result/bin/python3 -I tests/edits_test.py projects/_synth
result/bin/python3 -I tests/sandbox_test.py               # the sandbox holds
result/bin/python3 -I tests/publish_test.py               # publishing, against a stand-in Soundgasm
result/bin/python3 -I tests/ao3_test.py                   # podfics, against a stand-in AO3
Booth.app/Contents/MacOS/Booth --selftest
macos/test_bundle.sh dist/Booth.app                        # the standalone app, without Nix
```

`test_bundle.sh` runs the tests on the standalone app's own runtime, in a sandbox that can't
read `/nix` or this checkout. It then runs the app's selftest under its App Sandbox.

## Platforms

Booth.app needs macOS. The pipeline and the terminal recorder (`./booth rec`) use the same
flake on Linux (x86_64 and aarch64), where CI builds the runtime and runs the unit and sandbox
tests. There's no Windows build. Under WSL it's the Linux one.

## Layout

```
booth, flake.nix   launcher and pinned runtime
macos/             Booth.app (SwiftUI), build.sh, and package.sh for the standalone app
src/booth/         the pipeline: script parsing, alignment, SFX, render, profiles, export
tests/             synthetic project, regression and unit tests
projects/          your projects (git-ignored)
profiles/          your mic profiles (git-ignored)
```

## License

MIT, see [LICENSE](LICENSE).
