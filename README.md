<p align="center"><img src="unraid/subarr.png" width="120" alt="Subarr logo"></p>

# Subarr

Subarr checks whether the subtitles in your Sonarr and Radarr library actually line up with the audio. If they don't, it fixes the timing. If a file has no subtitle, or one that can't be saved, it makes a new one with Whisper, running locally on your server.

It works alongside Bazarr: Bazarr finds and downloads subtitles, and Subarr makes sure they're in sync.

📖 **[Wiki](https://github.com/Jetring1992/Subarr/wiki)** (start with [Setting up Bazarr](https://github.com/Jetring1992/Subarr/wiki/Bazarr#setting-up-bazarr-to-work-with-subarr) if you use Bazarr): install guides, how checking works, every setting, troubleshooting. 💬 **[Discussions](https://github.com/Jetring1992/Subarr/discussions)** for questions and ideas.

- **Checks sync by listening.** At 5 spots spread through each file, Subarr compares *when people talk* with *when the subtitle shows their lines*.
- **Fixes timing.** It handles three cases:
  - a constant offset (everything 2 s late)
  - framerate drift (25 vs 23.976 fps, so the gap grows through the file)
  - a different cut (a recap or ad break moves everything after one point)

  After re-timing, it checks the result again at *new* spots before saving.
- **Asks Bazarr for a better one first.** When a subtitle can't be fixed, Subarr goes through Bazarr's other subtitles for that file, best score first, and checks each one by listening. It keeps the first one that's in sync, or one it can re-time. A bad one that Bazarr downloaded is blacklisted in Bazarr, so it never comes back. There's a daily download cap, because subtitle sites limit free accounts.
- **Keeps the old lines when it can.** If an old subtitle has the right words but its timing is a mess, Subarr keeps its lines (names, punctuation, song labels) and places each one where it's actually spoken, instead of writing new text.
- **Regenerate with another model.** Generated episodes show which Whisper model made them, and a **Regenerate ▾** menu (per episode, or *Regenerate all* per season) offers large-v3, large-v3-turbo and small, with the next bigger one suggested. It goes back to the subtitle that was there before Subarr changed anything for names and lines, never its own earlier output, and the previous version is kept for Restore.
- **Generates when nothing else works.** Whisper is given names first: from the old subtitle, the show and episode titles, and a word list you can keep per show. If generated subtitles get phrasing wrong (like "into" where it should be "in two"), use a bigger model for more accuracy: Settings → Whisper → *Model for generating* → `large-v3-turbo` (fast on a GPU) or `large-v3` (the most accurate, and the best for translating into English). It uses Whisper for a wrong-episode or wrong-language subtitle, a mess with no pattern, or no subtitle at all. With English as the target, it can translate foreign audio straight into English subtitles.
- **Never guesses.** If there isn't enough dialogue to judge (concerts, music-heavy episodes, silence), the file goes to *Needs review* and nothing is changed.
- **Tasks page.** See what's running and everything queued, in order. Stop the running task, cancel any waiting one (or all of a kind), move one to the front, or change a waiting generation's Whisper model. The top bar links there.
- **Subtitle clean-up.** For monitored titles, only your language's subtitles stay: one regular, one SDH and one forced. Other languages go, both embedded tracks and files next to the video, along with extra copies of your language once one has checked out (including a bad one Subarr replaced). Untagged subtitles are kept, *Also keep* adds languages (e.g. Japanese), and *Keep only my language's subtitles* off keeps everything. A **Remove other subtitles** button on each episode (and show/season) keeps only the subtitle that checked out. Remux only, originals kept for Restore. With Dubbarr connected, Dubbarr follows the same choice and does the remux, so a file isn't rewritten twice.
- **Anime.** Anime subtitles are usually translated from the Japanese, so an English dub's words won't match them even when the timing is perfect. For shows Sonarr types as *Anime*, tagged `anime`, or with the genre Anime (each show's page can switch it to Always or Never), Subarr skips the word comparison and checks the timing against the original-language audio. Signs, songs, karaoke and translator notes are left out of that check. If the only audio is a dub, the timing is checked against the dub with a little more slack (0.75 s by default). When an anime subtitle can't be fixed, only Bazarr is asked automatically. Whisper generates only when you press Generate, unless you allow it in Settings. Outside anime, a dub that only partly matches the subtitle's words is also re-checked against the original track instead of being called wrong.
- **Bulk buttons.** On a show's page, at the top and on each season: **Check all**, **Fix all (n)** (only files that need re-syncing) and **Try Bazarr all (n)** (Bazarr's subtitles, each checked by listening before it's kept) and **Generate all (n)** (Whisper, with a model menu), both only for files missing a subtitle or that can't be fixed. The library's selection bar has the same: **Fix all**, **Try Bazarr** and **Generate all ▾** for the shows you've selected. A Fix you press never generates by itself: if re-timing can't work, the file goes to *Can't be fixed* and you choose what's next. On posters, an orange triangle (top right) means episodes need re-syncing, and a red triangle (top left) means some need a new subtitle. Both are also filters.
- **Undo for everything.** Replaced files are moved into a hidden `.subarr-backup` folder next to the video (kept 30 days by default), and **Restore original** puts them back.
- **You choose what gets checked.** Shows and movies start unmonitored. Click the bookmark (or **Monitor this**) on the ones you want; Subarr checks their files and every new import. Settings → *Monitor new shows and movies* turns this on for everything Sonarr/Radarr add from then on.
- **Check All, monitored or not.** The **Check All** button on Series and Movies checks every file once (or just the titles shown by your search/filter), and a report at the top shows how the library stands: Good, Out of sync, Can't be fixed, Missing, Can't read, Needs review, Not checked. For titles you don't monitor it only reports and changes nothing; Fix and Generate stay available per episode. Episodes set to Ignore are skipped.
- **You choose when.** Settings → Schedule sets which days and hours automatic checks may run, plus a separate window for full generations. Buttons always run right away.
- **Starts in dry-run mode.** It checks and reports what it *would* do until you turn dry run off.

## How a check works

1. **Pick the subtitle.** The order is: a subtitle file next to the video in your language (e.g. `Show - S01E01.en.srt`), then an untagged one (`Show - S01E01.srt`), then an embedded text track. Picture-based tracks (PGS/VobSub) can't be read as text, so they're flagged and you can generate one instead.
2. **Pick spots with dialogue.** Subarr uses the subtitle itself to find stretches with lots of ordinary dialogue. It skips songs (♪ lines), signs and typesetting, sound descriptions like `[door slams]`, and the first and last 2 minutes (openings and credits).
3. **Listen.** At each spot it cuts a short clip of audio. Voice detection checks that someone is actually talking. If not (a concert, a fight scene, silence), the spot is thrown away and it tries another one 2 minutes later, then earlier.
4. **Measure the gap.** There are two ways:
   - **Same language** (English audio, English subtitles): Whisper writes down what's said, with a time for every word. Each subtitle line is matched to the words it contains, and the gap is *subtitle time − spoken time*. Matching is fuzzy, and lines that repeat in the clip ("No! No!") are skipped.
   - **Different language** (English subtitles over Japanese audio): there are no shared words, so Subarr lines up the pattern of "someone is talking" with the pattern of "a subtitle is on screen". It also tries the common framerate ratios.
5. **Read the pattern** across all the spots:

| Gaps | Verdict | What Subarr does |
|---|---|---|
| all under 0.35 s | In sync | Nothing |
| all the same (+2.2, +2.2, +2.1 …) | Constant offset | Shift every line |
| growing steadily (0 → 4 → 8 s) | Framerate drift | Stretch the timing |
| jump once or twice (0, 0, +45, +45) | Different cut | Locate each jump by checking in between, then shift each part |
| people talking, nothing matches | Wrong subtitle | Try Bazarr's other subtitles, then generate |
| not enough usable spots | Needs review | Nothing |

On the item page, open **Spots checked** to see every spot: the gap it measured, or why it was skipped.

### Accuracy

The test suite builds a synthetic episode with real speech and a 2-minute "concert". It checks: in sync, 2.2 s late, 1.5 s early, 25↔23.976 fps drift, a different cut (+45 s from 12:00), and a wrong episode. Every case is detected correctly in both modes. After fixing, 98% of lines are within 0.35 s of the correct time, usually within 0.05 s. Real recordings are messier than espeak, and the gaps Subarr reports are visible per spot, so start with dry run and look at the results.

## Bazarr

Settings → Sonarr / Radarr / **Bazarr**: add Bazarr's URL and API key (Bazarr → Settings → General → Security). For a file whose subtitle can't be fixed (or that has none, when generating is on):

1. If Bazarr downloaded the current subtitle, Subarr blacklists it in Bazarr. Bazarr deletes it, will never pick it again, and searches for another one, which Subarr checks next.
2. Otherwise Subarr asks Bazarr for its list of subtitles and downloads the best-scoring one it hasn't tried yet.
3. Each one is checked. In sync means keep it. Fixable means re-time it, confirm, and keep it. Neither means try the next one, up to 3 per file.
4. If nothing works, the original is put back and Whisper generates one (if that's turned on).

The first (bad) subtitle is kept, so **Restore original** works as usual. Downloads are capped per day (20 by default, OpenSubtitles' free limit). When the cap is reached, files show *Waiting for Bazarr* and continue the next day. Subarr and Bazarr must see the same files; Bazarr's *System → Status* page shows root folders it can't reach.

## Dubbarr (optional)

[Dubbarr](https://github.com/Jetring1992/Dubbarr) makes sure files have audio in your language. Connect the two (Settings → **Dubbarr** here, Settings → **Subarr** there: each takes the other's URL and API key) and:

- **Each shows the other's status** on episode pages ("Dub: English ✓" here, "Subs: In sync" there) with a link across.
- **Subarr uses what Dubbarr heard.** Dubbarr listens to audio tracks to find out what language they really are. Subarr trusts that over the tags, so it checks against, and generates from, the right track.
- **No dub? Subtitles first.** Files Dubbarr finds without audio in your language rely on their subtitles, so Subarr checks those first, and fixes or generates as usual even if the show isn't monitored here (Settings → *Look after files with no dub*).
- **They take turns.** Both can rewrite a video (Dubbarr strips extra tracks, Subarr strips a bad embedded subtitle), so before either does, it asks the other. If the other is busy with that file, it waits.
- **Files Dubbarr is replacing** are skipped until the new file arrives.

Either app works fine without the other.

## What gets written

| Situation | Result |
|---|---|
| Out-of-sync subtitle file | Re-timed in place, same format (SRT, ASS with all its styling, or VTT). Original goes to `.subarr-backup` |
| Out-of-sync embedded track | A fixed file next to the video (`Show.en.srt`, or `.ass` for ASS tracks). Optionally the bad embedded track is remuxed out (no re-encode, original kept, skipped while seeding) |
| No subtitle / can't be fixed | `Show.en.srt` generated by Whisper. A bad subtitle file is moved to `.subarr-backup` so players don't pick it |

Plex and Jellyfin can be told to refresh right away (Settings → Plex / Jellyfin).

## Install

**Step-by-step for Unraid, Docker Compose, `docker run`, TrueNAS SCALE, Synology and Kubernetes: [docs/INSTALL.md](docs/INSTALL.md).** Short versions below.

### Unraid

1. Unraid's template dropdown only lists templates already on the server, so download it there first. Open the terminal (the `>_` icon top right) and run:
   ```
   wget -O /boot/config/plugins/dockerMan/templates-user/my-Subarr.xml https://raw.githubusercontent.com/Jetring1992/Subarr/main/unraid/subarr.xml
   ```
   Then Docker → Add Container → Template → pick **Subarr** under *User templates*.
2. Map `/config` to appdata and your media share **read/write**. You don't need to match Sonarr's paths: on each library sync, Subarr looks for the show folders Sonarr reports (e.g. `/tv/Breaking Bad`) in what's mounted, and adds the mapping itself (e.g. `/tv=/media/tv`). It's logged in Activity and you can edit it in Settings → Path mappings.
3. Open `http://SERVER:6464`, create your login, connect Sonarr/Radarr, then press **Save**.
4. Optional: add a webhook in Sonarr/Radarr (Settings → Connect → Webhook, On Import + On Upgrade) using the URL shown in Subarr's settings, so new files are checked within seconds.

### Docker Compose

See [`docker-compose.yml`](docker-compose.yml). It runs with a read-only root filesystem, drops all capabilities except the three needed to switch to `PUID/PGID`, and sets `no-new-privileges`.

### NVIDIA GPU

Install the *Nvidia Driver* plugin first. Then use the GPU template instead of the normal one. It sets the `:cuda` image, `--runtime=nvidia`, `NVIDIA_VISIBLE_DEVICES=all` and `NVIDIA_DRIVER_CAPABILITIES=compute,utility`:

```
wget -O /boot/config/plugins/dockerMan/templates-user/my-Subarr-GPU.xml https://raw.githubusercontent.com/Jetring1992/Subarr/main/unraid/subarr-cuda.xml
```

The GPU image includes `large-v3-turbo` for generating. Outside Unraid, use `ghcr.io/jetring1992/subarr:cuda` with the NVIDIA Container Toolkit.

## How heavy is it?

These are rough figures for a typical 6–8 core home-server CPU.

| Job | CPU | NVIDIA GPU |
|---|---|---|
| Sync check, same language (`small` model, ~2.5 min of audio) | ~20–40 s per episode | a few seconds |
| Sync check, different language (voice detection only) | ~5 s per episode | same |
| Generate a 45-min episode, `small` | ~5–12 min | ~1 min |
| Generate a 45-min episode, `large-v3-turbo` | ~15–30 min | ~1–3 min |

The first scan of a large library takes a while, but only new or changed files are checked after that, including when Bazarr swaps in a new subtitle. Ways to keep it polite:
- **One job at a time**, with a Pause button.
- **CPU thread limit** in Settings.
- **Schedule** (e.g. checks `1-7` on weekdays, generation `2-6`): automatic work only runs in those windows, and the top bar shows *Waiting for schedule* when work is queued for later.

## Settings worth knowing

- **Subtitle language:** the language you want (English by default, 30+ available).
- **Re-time automatically / Generate when it can't be fixed / Generate when missing:** what Subarr may do on its own. Each file also has Check, Fix, Generate, Restore and Ignore buttons.
- **Model for checks / for generating:** `small` is the default for both. `large-v3-turbo` gives the best generated subtitles. Models not baked into the image download once into `/config/models`.
- **In-sync tolerance:** 0.35 s by default.

## Limits

- Whisper can only *translate* into English. Japanese audio → English subtitles works; Japanese audio → Spanish subtitles doesn't.
- In different-language mode, a subtitle for the wrong episode can't be told apart from a bad fit, so it goes to *Needs review* rather than being replaced.
- Picture-based subtitles (Blu-ray PGS, DVD VobSub) have no words to read. Subarr checks when each picture appears against when people talk; if that confirms it they're **In sync**, if they're clearly off they're flagged (they can't be re-timed, only replaced by generating), and otherwise they count as good: **Disc subs (trusted)** (Settings → *Trust disc subtitles*).
- Generated subtitles are only as good as Whisper: names and made-up terms (anime!) can be misspelled.

## Development

```
pip install -r requirements.txt          # plus ffmpeg and espeak-ng for the tests
python -m tests.test_sync                # sync checker on a synthetic episode (no model download)
python -m tests.test_text                # name hints and line-by-line re-timing
python -m tests.test_app                 # whole app: fake Sonarr and Bazarr, real files, engine, web UI
```

Subarr reuses the web app, login, Sonarr/Radarr plumbing and safe-file-swap approach from [Dubbarr](https://github.com/Jetring1992/dubbarr). GPL-3.0.

## Credits

Subarr is created and maintained by **[Jetring1992](https://github.com/Jetring1992)**, who also makes [Dubbarr](https://github.com/Jetring1992/Dubbarr). See the [Releases](https://github.com/Jetring1992/Subarr/releases) and the [changelog](CHANGELOG.md) for what changed in each version.
