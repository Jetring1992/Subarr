# Subtitle clean-up

The goal: each video ends up with only your language's subtitles, meaning **one regular, one SDH and one forced**, and with the one that works when there were several.

It's on by default (Settings → *Keep only my language's subtitles*) and applies to **monitored** titles once dry run is off. Turn it off to keep every subtitle.

## What's removed

| What | Removed? |
|---|---|
| Subtitles in other languages, embedded in the video | Yes |
| Subtitle files in other languages next to the video (`.es.srt`, `.fr.srt`) | Yes, moved to `.subarr-backup` |
| Languages listed in *Also keep subtitles in* (e.g. `Japanese` for anime) | No |
| Untagged embedded tracks | No: there's no telling what they are |
| Untagged files next to the video (`Show.srt`) | Treated as your language when *Treat subtitle files with no language in the name as your language* is on |
| Extra embedded SDH or forced tracks in your language | All but one (the one Subarr checked, else the default, else text before picture) |
| Extra regular subtitles in your language (tracks or files) | Only once one has **checked out**. Then the others go, including a bad one Subarr replaced with a fixed or new file. Until then they all stay |

Forced subtitles in your language are kept: they translate foreign-language scenes in English films.

## The "Remove other subtitles" button

On an episode or movie whose subtitle checked out, **Remove other subtitles** keeps that subtitle plus one SDH and one forced subtitle in your language (Settings → *Keep SDH and forced subtitles in my language*), and removes everything else: other languages, extra copies, untagged tracks and stray files. Embedded tracks count as SDH when they're flagged hearing-impaired or their title says SDH, CC, HI or hearing. Show and season headers have **Remove other subtitles (n)**, where n counts the files that actually have other subtitles. The button disappears when there's nothing to remove. It works whether or not the automatic clean-up is on, and the originals are kept for Restore.

Use it when a player keeps picking the wrong subtitle, e.g. an untagged track from another episode.

## How

- **Embedded tracks:** the video is remuxed without them. Nothing is re-encoded, and the new file is checked (same audio, same length) before it replaces the original. The original video is kept for *Keep original videos for* days (7 by default), a full copy per episode. Files that are hardlinked (still seeding) are skipped.
- **Files next to the video** are moved into the hidden `.subarr-backup` folder.
- Each change appears in the episode's **History** with a **Restore** button.
- The subtitle's verdict stands afterwards, so nothing is re-checked.

## With Dubbarr

When [[Dubbarr]] is connected, **Subarr's setting decides for both apps**: Dubbarr asks Subarr which subtitle languages to keep whenever it remuxes. Subarr also hands its list of tracks to remove to Dubbarr, so each file is rewritten once (with the audio clean-up), not twice. Without Dubbarr, or with an older Dubbarr, Subarr remuxes the file itself.

## Bazarr

Bazarr re-downloads subtitle files for every language in its profile. Set Bazarr's language profile to only your language (and any *Also keep* languages), or the removed files come back.
