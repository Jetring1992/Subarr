# Changelog

Subarr is created and maintained by [Jetring1992](https://github.com/Jetring1992). New versions are listed on the [Releases](https://github.com/Jetring1992/Subarr/releases) page, which starts at 0.16.3; earlier versions are below.

## 0.19.1 (2026-12-29)

- Much less memory: whole audio tracks go to a temporary file instead of RAM, speech detection for a whole file runs in Whisper's process in 10-minute pieces, and freed memory is handed back after each job (a 90-minute film: about 1.3 GB less at the peak)

## 0.19.0 (2026-12-26)

- Fine-tune each line onto the speech after Generate and Fix (and once for earlier ones, in the background)
- Check thoroughly: 18 spots instead of 5
- A gap chart under Spots checked

## 0.18.1 (2026-12-09)

- Remove other subtitles keeps your language's SDH and forced subtitles (setting, on by default); SDH files it had removed are put back from the backup folder; SDH tracks titled CC/HI/hearing are recognised

## 0.18.0 (2026-12-08)

- Generated subtitles: names the show's subtitles capitalise (and "I") are capitalised; learned per show; earlier generated subtitles fixed once

## 0.17.0 (2026-12-08)

- Settings → Backups: see how much room the backups take, and Clear video backups / Clear all backups

## 0.16.3 (2026-12-07)

- Releases: a GitHub release for every version, versioned images (`:0.16.3`, `:0.16.3-cuda`), and credits for Jetring1992 in the releases, images and README

## 0.16.2 (2026-12-06)

- Clean formatting codes out of every subtitle file Subarr checks (not just ones it wrote), once for the library and at each check; originals restorable

## 0.16.1 (2026-12-06)

- Clean ASS codes (`\h`, `\N`, `{\i1}`) out of SRT/VTT files Subarr writes; clean earlier ones once

## 0.16.0 (2026-12-05)

- Always write Show.en.srt (drop the extra-name option Bazarr can't read); rename existing files once; ask Bazarr to re-read shows after changes; Bazarr setup guide

## 0.15.2 (2026-12-04)

- Show/season buttons wrap instead of being cut off; episode rows stack on phones

## 0.15.1 (2026-12-04)

- Fix clean-up treating the subtitle Subarr wrote (re-timed/Bazarr/generated) as an extra; put back files it moved; count other subtitles, not episodes

## 0.15.0 (2026-12-04)

- Try Bazarr sets the title up in Bazarr (sync + a languages profile with your language) before searching; Remove other subtitles only counts files that have some

## 0.14.0 (2026-12-04)

- Tasks page: see what's running and queued, stop, cancel, run next, change a generation's model

## 0.13.0 (2026-12-04)

- Remove other subtitles button (episode, season, show); clean-up also removes duplicate files of your language once one checked out

## 0.12.2 (2026-12-03)

- Bazarr search crashing (HTTP 500): say why (no languages profile, show unknown to Bazarr, file not reachable) instead of the raw error, once

## 0.12.1 (2026-12-03)

- Bazarr: look up a file's Sonarr episode IDs when they weren't stored instead of giving up

## 0.12.0 (2026-12-03)

- Subtitle clean-up: keep only your language (one regular, one SDH, one forced), other languages out; Dubbarr follows Subarr's choice and can do the remux

## 0.11.0 (2026-12-03)

- Anime: check timing against the original audio, leave signs/songs/notes out, slack for dub-only, unclear dub falls back, Bazarr-only by default; per-show Auto/Always/Never

## 0.10.0 (2026-12-03)

- Bulk Fix all / Try Bazarr / Generate all in the library selection bar; failed Fix stops at Can't be fixed; fix episode page crash on results saved by older versions

## 0.9.2 (2026-12-03)

- Settings: Sonarr-style API key with Copy and Regenerate; real-port examples

## 0.9.1 (2026-12-03)

- Release the GPU when idle: Whisper runs in its own process

## 0.9.0 (2026-12-03)

- Connect to Dubbarr (optional): status both ways, shared audio info, take turns

## 0.8.0 (2026-12-03)

- Check All (monitored or not) and a library report

## 0.7.3 (2026-12-03)

- Select all / Clear in select mode (posters and table), readable Monitor button

## 0.7.2 (2026-12-03)

- Pick the Whisper model when generating too, not only when regenerating

## 0.7.1 (2026-12-02)

- Regenerate with another model (per episode and per season)

## 0.7.0 (2026-12-02)

- Better generated subtitles: name hints, keep old lines, model advice

## 0.6.2 (2026-12-02)

- Remove bad embedded tracks: also PGS, also after Bazarr; never a good one

## 0.6.1 (2026-12-02)

- Keep open sections and scroll position across refreshes; Expand/Collapse all

## 0.6.0 (2026-12-02)

- Fix all / Generate all / Check all per show and season; poster triangles

## 0.5.0 (2026-12-02)

- Ask Bazarr for a better subtitle before generating

## 0.4.0 (2026-12-02)

- Picture subtitles (PGS/VobSub): timing check, and trusted as good otherwise

## 0.3.0 (2026-11-30)

- Opt-in monitoring per show, and a schedule for automatic checks

## 0.2.0 (2026-11-30)

- Sonarr-style library to match Dubbarr: icon toolbar, filter menu, poster bars, select mode

## 0.1.0 (2026-11-30)

- Subarr: check subtitle sync, re-time or generate with Whisper

