# Bazarr

Human-made subtitles are better than generated ones, so when a subtitle can't be fixed, Subarr asks Bazarr first.

## Connect

Settings → **Bazarr**: Bazarr's URL (e.g. `http://192.168.1.10:6767`) and API key (Bazarr → Settings → General → Security). Press **Test**, then **Save**. *Ask Bazarr for a better subtitle first* must be on (it is by default).

## What happens

For a file whose subtitle can't be fixed, or that has none (when generating for missing files is on):

1. If Bazarr downloaded the current subtitle, Subarr **blacklists** it in Bazarr. Bazarr deletes it, never picks it again, and searches for another, which Subarr checks next.
2. Otherwise Subarr asks Bazarr for its list of subtitles and downloads the best-scoring one it hasn't tried yet.
3. Each one is **checked by listening**. In sync: keep it. Fixable: re-time it, confirm, keep it. Neither: try the next one (3 per file by default).
4. If nothing works, the original is put back. Then Whisper generates one, if that's allowed (for [[Anime]], only when you press Generate, unless you allow it).

The first (bad) subtitle is kept, so **Restore original** works as usual.

**Try Bazarr** on an episode, season, show or library selection does the same on demand. It never falls through to Whisper.

## Daily cap

Subtitle sites limit free accounts (OpenSubtitles: about 20 downloads a day). Subarr counts its downloads across all files: 20 a day by default (Settings → *Bazarr downloads per day*). When the cap is reached, files show **Waiting for Bazarr** and continue the next day.

## Paths

Subarr and Bazarr must see the same files. Bazarr's *System → Status* page lists root folders it can't reach; fix those in Bazarr's path mappings, or its downloads won't show up next to the video.
