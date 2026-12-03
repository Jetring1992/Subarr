# Subarr

Subarr checks whether the subtitles in your Sonarr and Radarr library actually line up with the audio, and fixes the ones that don't. It works alongside Bazarr: Bazarr finds and downloads subtitles, and Subarr makes sure they're in sync.

For every file it:

1. **Checks sync by listening.** At 5 spots spread through the file, it compares *when people talk* with *when the subtitle shows their lines*.
2. **Re-times** what's off: a constant offset, framerate drift, or a different cut. Then it checks the result again at new spots before saving.
3. **Asks Bazarr** for a better subtitle when one can't be fixed, and checks each candidate by listening.
4. **Generates** a new subtitle with Whisper, on your own server, when nothing else works.

It starts in **dry-run mode** (report only) and with **nothing monitored**, so nothing changes until you choose.

## Where to start

| I want to… | Read |
|---|---|
| Install it | [[Installation]] |
| Connect Sonarr/Radarr and run a first check | [[First Setup]] |
| Understand what a status or button means | [[Statuses and Buttons]] |
| Know how it decides a subtitle is out of sync | [[How Sync Checking Works]] |
| Use Bazarr with it | [[Bazarr]] |
| Get better generated subtitles | [[Generating Subtitles]] |
| Handle anime (translated subtitles, dubs) | [[Anime]] |
| Keep only English (and SDH) subtitles | [[Subtitle Clean-up]] |
| Pair it with Dubbarr | [[Dubbarr]] |
| Keep it from hogging the server | [[Schedule and Performance]] |
| Look up a setting | [[Settings Reference]] |
| Fix a problem | [[Troubleshooting and FAQ]] |
| Script it | [[API]] |

## Getting help

- **Questions and ideas:** [Discussions](https://github.com/Jetring1992/Subarr/discussions)
- **Bugs:** [open an issue](https://github.com/Jetring1992/Subarr/issues/new/choose). Include what Settings → Diagnostics shows and the file's details from its page.
- **Security problems:** please report them privately. See the [security policy](https://github.com/Jetring1992/Subarr/security/policy).
