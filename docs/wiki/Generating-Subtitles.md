# Generating subtitles

When there's no subtitle, or one can't be fixed and Bazarr has nothing better, Subarr can generate one with [Whisper](https://github.com/SYSTRAN/faster-whisper), running locally on your server.

## When it generates

- **On its own:** for monitored files, if *Generate a new subtitle when one can't be fixed* or *Generate subtitles for files that have none* is on (and dry run is off). Not for [[Anime]], unless you allow it.
- **When you press Generate:** on an episode, season, show, or a library selection. You can pick the model each time.

## Models

| Model | Speed | Accuracy | Notes |
|---|---|---|---|
| `small` | fast | good | Default on a CPU. Fine for checks |
| `large-v3-turbo` | fast on a GPU | very good | Default with a GPU (included in the GPU image) |
| `large-v3` | slowest | best | The best for translating foreign audio into English |

Settings → Whisper → *Model for generating*. `auto` picks `large-v3-turbo` with a GPU and `small` on a CPU. Models that aren't in the image download once into `/config/models`.

**If generated subtitles get phrasing wrong** (like "into" where it should be "in two"), use a bigger model. Existing generated subtitles have a **Regenerate ▾** menu that suggests the next bigger one. Regenerating goes back to the subtitle that was there *before* Subarr changed anything for names and lines, never its own earlier output, and keeps the previous version for Restore.

## Getting names right

Whisper is told how names are spelled before it starts. It takes them from:

- the old subtitle, if there was one
- the show and episode titles
- the **Names & words for Whisper** box on each show's page (commas or one per line)

### Capital letters

Whisper sometimes writes names in lower case ("stan" for "Stan"). Subarr learns how each show spells its names from the subtitles it checks: a name counts once it's capitalised in at least two episodes' subtitles (one for a movie or short show), and Subarr's own generated subtitles don't count. Generated lines then get those names capitalised, plus "I". Names that are also everyday words (Will, Bill, Grace, Mark…) are only capitalised if you list them in **Names & words for Whisper**. Subtitles generated before 0.18 were fixed once when 0.18 first started, and can be restored.

## Translating

With English as your subtitle language, Whisper can translate foreign audio straight into English subtitles. It can only translate *into* English: Japanese audio to Spanish subtitles doesn't work.

## Line layout

Lines are split at natural pauses, at most 42 characters per line (Settings → *Characters per subtitle line*) and 2 lines per subtitle.

## Where the file goes

`Show - S01E01.en.srt` next to the video. A bad subtitle file is moved to the hidden `.subarr-backup` folder so players don't pick it, and **Restore original** puts it back.
