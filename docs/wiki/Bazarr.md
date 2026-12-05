# Bazarr

Human-made subtitles are better than generated ones, so when a subtitle can't be fixed, Subarr asks Bazarr first.

## Connect

Settings → **Bazarr**: Bazarr's URL (e.g. `http://192.168.1.10:6767`) and API key (Bazarr → Settings → General → Security). Press **Test**, then **Save**. *Ask Bazarr for a better subtitle first* must be on (it is by default).

## Setting up Bazarr to work with Subarr

A checklist. Everything here is in Bazarr's own settings: nothing in Bazarr has to be modified.

1. **Subarr and Bazarr see the same files.** In Bazarr → *System → Status*, no root folder should be listed as inaccessible. Fix any that are in Bazarr's path mappings or container volumes. Subarr writes subtitles next to the video; if Bazarr can't reach that folder, it can't see them.
2. **Every show and movie has a languages profile.** Bazarr ignores titles without one: it shows *0 missing subtitles* and an empty Subtitles column, and its manual search fails. Set them in bulk with *Mass Edit* on Bazarr's Series and Movies pages. **Try Bazarr** in Subarr also sets one when it's missing (see below).
3. **The profile is just your language** (e.g. English, plus English SDH if you want it). Languages in the profile that Subarr's clean-up removes would just be downloaded again by Bazarr. If you keep another language on purpose, add it to Subarr's *Also keep subtitles in*.
4. **Re-index after big changes.** Bazarr → *System → Tasks* → run **Index All Existing Episodes Subtitles** and **Index All Existing Movies Subtitles**, and let them finish. Subarr also asks Bazarr to re-read a show's subtitles about half a minute after it writes or removes one.

### How to tell it's working

On a show's page in Bazarr, the EN badge for each episode is **purple** when Bazarr counts an English subtitle as present, and **yellow** when it thinks it's missing. An episode where Subarr has a good subtitle should be purple. Yellow there means Bazarr can't see or doesn't recognise the file: check the folder (step 1) and the file name below.

### File names

Subarr writes `Show - S01E01.en.srt` (`.en.ass` / `.en.vtt` to keep styling), the name Bazarr, Plex, Jellyfin and Emby all read the language from. Up to version 0.15, Subarr had an optional extra name (`Show.en.subarr.srt`). Bazarr doesn't recognise that, so it reports the subtitle missing and downloads another. That option is gone. On the first start of 0.16, files written that way are renamed to `Show.en.srt` once. If a `Show.en.srt` was already there, Subarr keeps the one it verified and moves the other to the backup folder, where Restore can bring it back. Bazarr is then asked to re-read those shows.

You don't need to patch Bazarr for Subarr. If you edited Bazarr's code to accept `.subarr.srt` names, that edit is no longer needed, and a Bazarr update removes it anyway.

## Shows Bazarr isn't set up for

Bazarr only searches shows and movies that have a **languages profile**. When you press **Try Bazarr** (or Subarr asks on its own) and Bazarr doesn't have the title, or it has no profile, Subarr first:

1. asks Bazarr to sync that show or movie from Sonarr/Radarr, if Bazarr doesn't have it yet;
2. gives it a languages profile with your language: the one named in Settings → *Bazarr languages profile to use*, else a profile that's only your language, else the smallest one that includes it;
3. then searches.

From then on Bazarr looks after that title itself too. A title that already has a profile is left as it is. Turn this off with *Set up shows in Bazarr when needed*. If no Bazarr profile includes your language, Subarr says so: create one in Bazarr → Settings → Languages.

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
