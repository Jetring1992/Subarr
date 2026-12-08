# Troubleshooting and FAQ

## Files show *Error: file not found*

Subarr can't see the file at the path Sonarr/Radarr reported. Compare the path in the error with what's mounted in the container, then add a mapping in Settings → **Path mappings**: `path in Sonarr=path in Subarr`. For example, if Sonarr says `/media/Media/TV Shows/Heroes/...` and the share is mounted at `/media/TV Shows`:

```
/media/Media/TV Shows=/media/TV Shows
```

Press **Sync Library** afterwards. Settings → **Diagnostics** shows whether a few library paths are found and writable.

## Nothing is being checked

- Shows start **unmonitored**. Monitor them, or use **Check All** for a one-off report. See [[First Setup]].
- The top bar says *Waiting for schedule*: automatic work is outside your Schedule window. Buttons still run immediately.
- The queue is **paused** (top bar).

## It found problems but didn't fix anything

**Dry run** is on (the default). Turn it off in Settings. In dry run, the Fix/Generate/Bazarr buttons also refuse.

## Lots of *Needs review*

Not enough clear dialogue at the spots checked (music-heavy episodes, concerts, very quiet audio). Nothing was changed. Open **Spots checked** to see why each spot was skipped. Raising *Spots to check per file* helps on music-heavy shows.

## A good subtitle was marked *Can't be fixed*

- **Anime or a dub:** the subtitle may be a translation of the original while the audio is a dub with its own script. See [[Anime]].
- **Wrong audio track:** the file's language tags may be wrong. [[Dubbarr]] fixes that by listening to the tracks.
- Open **Spots checked**: if the words matched at some spots and not others, it may be a different cut.

## Generated subtitles have wrong words or names

Use a bigger model (**Regenerate ▾** suggests one) and add names to **Names & words for Whisper** on the show's page. See [[Generating Subtitles]].

## Unraid says Subarr is using the GPU when nothing is running

That's the GPU being passed through to the container, not the GPU being in use. Whisper's process is stopped after 5 idle minutes, and GPU memory use drops to zero. See [[Schedule and Performance]].

## Bazarr subtitles never show up

Bazarr has to see the same files. Check Bazarr's *System → Status* for root folders it can't reach. See [[Bazarr]].

## Does Subarr change Sonarr, Radarr or Bazarr?

It only reads from Sonarr and Radarr. In Bazarr, it downloads subtitles and blacklists bad ones Bazarr downloaded.

## Can I undo a change?

Yes. Every replaced subtitle (and any video whose embedded track was removed) is kept in a hidden `.subarr-backup` folder next to the video: 30 days for subtitles, 7 for videos. **Restore original** puts it back. If the backups take too much room, Settings → *Backups* shows their size and has **Clear video backups** (the big ones) and **Clear all backups**.

## How do I update?

Pull the new image and recreate the container (Unraid: *Check for Updates*, then *Apply Update*). Settings and the database are in `/config`.

## Still stuck?

Run Settings → **Diagnostics** (ffmpeg, GPU, Whisper, media paths) and include what it shows, plus the file's details and **Spots checked**, when you post in [Discussions](https://github.com/Jetring1992/Subarr/discussions), or [open an issue](https://github.com/Jetring1992/Subarr/issues/new/choose) for a bug.
