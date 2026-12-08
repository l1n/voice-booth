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

You need macOS 14 or later on Apple silicon, [Nix](https://nixos.org/download) with flakes,
and Xcode (for the Swift compiler).

```
./booth models     # builds the Nix runtime, then downloads the whisper models (~640 MB, once)
macos/build.sh     # builds Booth.app next to this README
open Booth.app
```

The app runs the pipeline through `./booth` in this folder, so keep it here. For sound effects,
get a free [Freesound API token](https://freesound.org/apiv2/apply/) and put it in
`.freesound_key` or `$FREESOUND_TOKEN`.

## Scripts

Start a project from a [scriptbin.works](https://scriptbin.works) link or a Markdown file
(File ▸ New Project from Script…). Booth understands the usual notation:

| Notation | Meaning |
|---|---|
| `[...]` | the listener's line: a pause |
| `[SFX: door opens]` | a sound effect, sourced from Freesound |
| `[laughs]` | a non-verbal for you to perform |
| `(softly)` | a tone note for the line |
| `*word*` | emphasis |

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

## Sound effects

Cues map to a small set of sound roles (doors and footsteps, clothing, sheets, bed, rain,
fireplace, café), each sourced once so repeated cues sound consistent. Tempo words in a
cue (slow, faster) change the playback rate. Add your own roles in `sfxroles.local.json`;
the format is in [`src/booth/sfxroles.py`](src/booth/sfxroles.py). Only CC0 and CC-BY
clips are used by default, and `build/credits.txt` lists the attributions CC-BY requires.

## Command line

```
./booth new <scriptbin-url|file.md> <name>    # start a project
./booth rec <name>                            # record in the terminal
./booth all <name>                            # build + sfx + render + review
./booth export <name> --to out.m4a [--artist NAME] [--start S --end E]
./booth import-audio <name> <file>
./booth profile make NAME <file|url> [--outro auto]
./booth profile use <name> NAME [--amount 0..1]
```

## Tests

```
result/bin/python3 -I tests/unit_test.py
result/bin/python3 tests/make_synth.py projects/_synth    # synthetic sessions (macOS `say`)
./booth sfx _synth                                        # needs a Freesound token
result/bin/python3 -I tests/regression.py projects/_synth
result/bin/python3 -I tests/edits_test.py projects/_synth
Booth.app/Contents/MacOS/Booth --selftest
```

## Platforms

Booth.app needs macOS. The pipeline and the terminal recorder (`./booth rec`) use the same
flake on Linux (x86_64 and aarch64), where CI builds the runtime and runs the unit tests.

## Layout

```
booth, flake.nix   launcher and pinned runtime
macos/             Booth.app (SwiftUI) and build.sh
src/booth/         the pipeline: script parsing, alignment, SFX, render, profiles, export
tests/             synthetic project, regression and unit tests
projects/          your projects (git-ignored)
profiles/          your mic profiles (git-ignored)
```

## License

MIT, see [LICENSE](LICENSE).
