# Tabber

Turns a recording into tabs and MIDI, on your own computer. Works for guitar, bass, singing and full band.

It runs in your browser, but nothing is uploaded: the server only listens on your machine.

## What it does

- Transcribes a recording into notes, tab and MIDI
- Splits a full band recording into guitar, bass and vocals
- Guesses the guitar tuning and tempo, and writes out lyrics
- Lets you fix notes in an editor: drag, add, delete, cut, loop, undo
- Shows a fretboard. Set the fret for one note and the notes after it follow
- Plays the notes, the recording, or both
- Opens MIDI and tab files, and downloads them
- Keeps your songs under **Saved**, with numbered versions

How accurate it is depends on the recording. A clear single instrument works best. Expect to tidy up some notes.

## Install (Windows)

1. Install [uv](https://docs.astral.sh/uv/).
2. Download this folder.
3. Double-click `start.bat`. It opens in your browser.

The first start takes a while because it downloads several large libraries. The first full band split and the first
lyrics run also download their models (about 500 MB for lyrics). You need an internet connection for those.

- `start-console.bat` does the same and keeps a window open showing the log.
- `stop.bat` stops the app.

The scripts are Windows only. It has not been tested on Mac or Linux.

## Command line

```
.venv\Scripts\python tabber.py song.wav --source guitar --midi song.mid
```

`--source` can be `guitar`, `bass`, `vocals`, `band`, or a list such as `guitar,vocals`.
Run it with `--help` for the other options.

## Where your files go

These stay on your computer and are left out of git:

| Folder   | Holds                                         |
|----------|-----------------------------------------------|
| `saved/` | Your songs, edits and copies of the recordings |
| `stems/` | The last few instrument splits                |
| `logs/`  | The app's log                                 |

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
