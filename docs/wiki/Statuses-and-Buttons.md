# Statuses and buttons

## File statuses

| Status | Colour | Meaning |
|---|---|---|
| In sync | green | Checked and fine |
| Re-timed | green | Was out of sync; Subarr fixed and confirmed it |
| Replaced via Bazarr | green | A Bazarr subtitle that checked out |
| Generated | green | Made by Whisper (the model is shown) |
| Disc subs (trusted) | green | Picture subtitles from the disc that aren't clearly off |
| Out of sync | yellow | Can be re-timed: press **Fix** (or it's fixed automatically when monitored and dry run is off) |
| Can't be fixed | red | Wrong episode, wrong language, or no pattern. Use **Try Bazarr** or **Generate** |
| Missing | red | No subtitle in your language |
| Needs review | blue | Not enough clear dialogue to judge. Nothing was changed |
| Picture subs only | blue | Picture subtitles that couldn't be confirmed (when *Trust disc subtitles* is off) |
| Asking Bazarr… / Waiting for Bazarr | | Working through Bazarr's subtitles, or the daily download cap is used up |
| Generating… | | Queued for Whisper |
| Error | | Usually the file can't be found (check path mappings) or read |
| Not checked | grey | Not checked yet |
| Left alone | grey | You pressed **Ignore** |

## On an episode or movie

- **Check:** check it again now.
- **Fix:** re-time it. A Fix you press never generates by itself: if re-timing can't work, the file goes to *Can't be fixed* and you choose what's next.
- **Try Bazarr:** download Bazarr's subtitles one by one, best score first, and keep the first that checks out.
- **Generate ▾:** make a new subtitle with Whisper. Pick the model, or use the default from Settings.
- **Regenerate ▾:** for generated subtitles, make it again with another model (the next bigger one is suggested).
- **Remove other subtitles:** keep only the subtitle that checked out; every other one goes (originals kept). See [[Subtitle Clean-up]].
- **Restore original:** put back what was there before Subarr changed anything.
- **Ignore:** leave the file alone from now on.

## On a show or season

**Check all**, **Fix all (n)**, **Try Bazarr all (n)**, **Generate all (n) ▾**, **Regenerate all (n) ▾** and **Remove other subtitles (n)**. Each only touches the files it applies to (Fix: out of sync; Bazarr and Generate: missing or can't be fixed). **Expand all / Collapse all** opens every season.

The **Names & words for Whisper** box keeps spellings Whisper should use for this show. The **Anime** card switches [[Anime]] handling between Auto, Always and Never.

## In the library

- **Poster triangles:** orange (top right) means episodes need re-syncing; red (top left) means some need a new subtitle. Both are also filters.
- **Select:** tick shows, or filter and press *Select all*, then use **Monitor / Unmonitor**, **Check all files again**, **Fix all**, **Try Bazarr** or **Generate all ▾**.
- **Check All:** check every file once, report only for unmonitored titles. The tiles at the top show how the library stands.
- **Sync Library:** re-read the list of shows, movies and files from Sonarr/Radarr. It doesn't check anything by itself.

## Top bar and Tasks

The top bar shows what's running and how many jobs are queued, or *Waiting for schedule* when work is held for the [[Schedule and Performance|schedule]]. Click it, or **Tasks** in the sidebar, to open the Tasks page:

- **Running now**, with **Stop**. A running Whisper is stopped at once; checks stop at their next step. Anything already finished is kept.
- **Waiting**, in the order it will run: *Your clicks* (run first, any time), *Library syncs*, *Checks and fixes* (follow the check hours) and *Generating* (follow the generation hours).
- Per task: **Run next** (jumps the queue, whatever the schedule), **Model ▾** for generations (change the Whisper model before it starts), and **Cancel**. Each section has **Cancel all**, the × on a chip cancels every task of that kind, and **Pause / Resume** holds background work.
- A cancelled generation or Bazarr request puts the file back to how it was.
