# Settings reference

Defaults are in brackets.

## Connections

| Setting | What it does |
|---|---|
| Sonarr / Radarr URL and API key | Where your library comes from. Subarr only reads from them |
| Bazarr URL and API key | See [[Bazarr]] |
| Dubbarr URL and API key | See [[Dubbarr]] |
| Path mappings | `path in Sonarr=path in Subarr`, one per line. Usually added automatically |

## What to do

| Setting | What it does |
|---|---|
| Subtitle language [English] | The language you want subtitles in |
| Monitor new shows and movies [off] | New titles from Sonarr/Radarr start monitored |
| Dry run [on] | Check and report only; nothing is written |
| Re-time out-of-sync subtitles automatically [on] | For monitored files |
| Generate a new subtitle when one can't be fixed [on] | For monitored files (not anime, see below) |
| Ask Bazarr for a better subtitle first [on] | Before generating |
| Set up shows in Bazarr when needed [on] | Try Bazarr syncs the title into Bazarr and gives it a languages profile with your language when it has none |
| Bazarr languages profile to use [empty] | Name or ID; empty picks the one that's only your language |
| Bazarr downloads to try per file [3] | |
| Bazarr downloads per day [20] | For all files together |
| Look after files with no dub [on] | Needs Dubbarr |
| Generate subtitles for files that have none [off] | Full Whisper run per file: slow on a CPU |
| Treat subtitle files with no language in the name as your language [on] | `Show.srt` counts as yours |
| Trust disc subtitles [on] | PGS/VobSub count as good unless clearly off |
| Handle anime differently [on] | See [[Anime]] |
| Let Whisper generate for anime on its own [off] | Otherwise only Bazarr is asked for anime |
| Anime: allowed gap when only a dub can be checked [0.75 s] | |
| Also check forced subtitles [off] | Forced tracks only cover a few lines |
| Clean formatting codes out of subtitle files [on] | Removes `\h`, `\N`, `{\i1}` etc. that players show as text, from .srt/.vtt files Subarr checks or writes. Italics are kept; originals can be restored |
| Keep only my language's subtitles [on] | See [[Subtitle Clean-up]]. Off: keep every subtitle |
| Also keep subtitles in [empty] | e.g. `Japanese` |
| Remove bad embedded tracks [off] | Remux out an embedded track that was bad, once a replacement is written. No re-encode; needs free space the size of the file; skipped while seeding |
| Library scan every [360 min] | Picks up new and changed files |
| Keep original subtitles for [30 days] | For Restore |
| Keep original videos for [7 days] | After subtitle tracks were removed from a video |
| Backups: Clear video backups / Clear all backups | Shows how much room the `.subarr-backup` folders take, and deletes them now instead of waiting. Restore stops working for whatever is deleted |

## Whisper

| Setting | What it does |
|---|---|
| Device [auto] | auto, cpu or cuda |
| Model for checks [small] | |
| Model for generating [auto] | auto: `large-v3-turbo` with a GPU, `small` on a CPU |
| CPU threads [0 = automatic] | |
| Release the GPU after [5 min idle] | Stops the Whisper process to free GPU memory |
| Characters per subtitle line [42] | For generated subtitles |

## Schedule

Days, *Run checks between* and *Generate subtitles between* (24h, e.g. `1-7`). See [[Schedule and Performance]].

## Sync check (advanced)

| Setting | Default |
|---|---|
| Spots to check per file | 5 |
| Minimum usable spots for a verdict | 3 (fewer: Needs review) |
| Clip length | 30 s |
| In-sync tolerance | 0.35 s (at least 0.5 s for timing checks) |
| Skip the first/last | 120 s |

## Other cards

- **Webhooks:** copy the Sonarr/Radarr webhook URLs.
- **Plex / Jellyfin:** refresh items after a change (with their own path mappings).
- **Notifications:** Apprise URLs and which events to send: fixed, generated, needs review, failed.
- **Security:** login method, local-address exception, and the **API key** (Copy / Regenerate).
- **Diagnostics:** checks ffmpeg, the GPU, Whisper, and whether a few media paths are found and writable.

Secrets can also come from environment variables. Settings set that way are greyed out in the UI.
