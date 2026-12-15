<h1><a href="https://github.com/tmorgan181/tabber"><img src="assets/icon.svg" alt="" width="34" align="absmiddle"></a> Tabber</h1>

Turns a recording into tabs and MIDI, on your own computer. Works for guitar, bass, drums, singing and full band.

It runs in your browser, but nothing is uploaded: the server only listens on your machine.

## What it does

- Transcribes a recording into notes, tab and MIDI
- Splits a full band recording into guitar, bass, vocals and drums
- Guesses the guitar tuning and tempo, and writes out lyrics (the lyrics can be redone without touching the notes)
- Lets you fix notes in an editor: drag, add, delete, split, join, cut, loop, undo
- Shows a fretboard. Set the fret for one note and the notes after it follow. Chords get the easiest shape to play
- Writes a drum tab (kick, snare, hi-hat, toms, cymbals) and plays the hits back
- Plays the notes, the recording, or both, with a volume slider for each
- Opens MIDI and tab files, and downloads them
- Keeps your songs under **Saved**, with numbered versions. Edits are saved as you go

How accurate it is depends on the recording. A clear single instrument works best. Expect to tidy up some notes.
Drums are the roughest part: Tabber finds kick, snare, hi-hat and cymbal hits with a simple detector, so busy playing,
fills and ghost notes will be missed, and toms are not detected. Fix them in the editor.

## Try it

`examples/sample-guitar.m4a` is a short guitar recording. Open the app, drop it on the page, pick **Guitar** and press
**Transcribe**. `examples/sample-guitar.mid` is what comes out of the command line below.

The first time the app runs, this sample is already in the **Saved** menu (named "Sample guitar"), so you can open it and
play with the editor right away. Delete it from the menu if you don't want it; it won't come back.

## Install (Windows)

**Easiest:** download `Tabber-Setup-<version>.exe` from the [Releases](../../releases) page and run it. It installs
for your account only (no administrator prompt), sets up Python and the libraries itself, and adds a Start menu
shortcut. Windows may warn that the installer is from an unknown publisher, because it isn't code-signed. Choose
**More info**, then **Run anyway**.

The install downloads several GB and usually takes 3 to 5 minutes on a fast connection. The first full band split and the first lyrics run also
download their models (about 500 MB for lyrics). You need an internet connection for those.

**From the source:**

1. Install [uv](https://docs.astral.sh/uv/).
2. Download this folder.
3. Double-click `start.bat`. It opens in your browser.

- `start-console.bat` does the same and keeps a window open showing the log.
- `stop.bat` stops the app. The page has **Restart server** and **Quit app** buttons too.

**Linux and macOS (from the source):**

1. Install [uv](https://docs.astral.sh/uv/) and ffmpeg (`sudo apt install ffmpeg` or `brew install ffmpeg`).
2. Download this folder and run `./start.sh`. It opens in your browser. `./start.sh console` keeps the log in the terminal.
3. `./stop.sh` stops the app. The **Restart server** and **Quit app** buttons work too.

The app itself is plain Python and runs the same way on Linux; I ran it there and the unit tests pass. The Linux script installs the CPU build of PyTorch to keep the download small. It hasn't been tested on a Mac, and there's no installer for Linux or macOS.

## Building the installer

Install [Inno Setup 6](https://jrsoftware.org/isinfo.php) (`winget install JRSoftware.InnoSetup`), then run
`installer\build.bat 0.1.0`. The result is `installer\Output\Tabber-Setup-0.1.0.exe`.

Pushing a tag such as `v0.1.0` builds it on GitHub and attaches it to a release:

```
git tag -a v0.1.0 -m "First release"
git push origin v0.1.0
```

## Command line

```
.venv\Scripts\python tabber.py song.wav --source guitar --midi song.mid
```

`--source` can be `guitar`, `bass`, `vocals`, `drums`, `band`, or a list such as `guitar,vocals`.
Run it with `--help` for the other options.

## Where your files go

These stay on your computer and are left out of git:

| Folder   | Holds                                         |
|----------|-----------------------------------------------|
| `saved/` | Your songs, edits and copies of the recordings |
| `stems/` | The last few instrument splits                |
| `logs/`  | The app's log                                 |

The installer keeps these in its own folder (by default `%LOCALAPPDATA%\Programs\Tabber`). Uninstalling asks whether to
keep `saved/`.

## Tests

```
.venv\Scripts\python -m unittest
```

## Built with

[Basic Pitch](https://github.com/spotify/basic-pitch) for notes,
[Demucs](https://github.com/facebookresearch/demucs) for splitting instruments,
[faster-whisper](https://github.com/SYSTRAN/faster-whisper) for lyrics and
[FastAPI](https://fastapi.tiangolo.com/) for the server.

## Licence

[MIT](LICENSE). The page embeds the Plus Jakarta Sans font, which has its own
[SIL Open Font License](FONT-LICENSE.txt).
