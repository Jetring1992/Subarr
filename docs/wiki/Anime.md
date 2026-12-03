# Anime

Anime subtitles are usually translated from the Japanese. An English dub has its own script, so its words don't match those subtitles, even when the timing is perfect. Comparing words would call good subtitles wrong, so Subarr handles anime differently.

## What counts as anime

Automatically (Settings → *Handle anime differently*, on by default):

- Sonarr's **series type** is *Anime*
- the show or movie has an **`anime` tag** in Sonarr/Radarr
- its genre is **Anime**, or it's Animation with Japanese as the original language

Anime titles get an **Anime** chip on their page. The **Anime** card on each page overrides detection: **Auto**, **Always anime**, or **Never**. Tags are read on each library sync, so press **Sync Library** after tagging. A change applies to the next check; use **Check all** on the show to re-check now.

## What changes

1. **Timing instead of words.** The check lines up "someone is talking" with "a subtitle is on screen", against the **original-language track** (Japanese first).
2. **Signs and songs are left out of the check:** sign/song/OP/ED styles, karaoke lines, translator notes, lines placed at the top or middle of the screen, and short all-caps lines like `SHIBUYA STATION`. They're still re-timed with everything else.
3. **Dub-only files get some slack.** With no Japanese track, the timing is checked against the dub. Dub lines are written to fit the original mouth movements, so translated subtitles land close, but not exactly: within 0.75 s counts as in sync (Settings → *Anime: allowed gap when only a dub can be checked*).
4. **Bazarr only, by default.** When an anime subtitle can't be fixed, only [[Bazarr]] is asked on its own. Whisper generates when you press **Generate**. Turn on *Let Whisper generate for anime on its own* to change that.
5. **Generating from the dub.** On a dual-audio file, Generate transcribes the English dub, which is more accurate than Whisper's translation of the Japanese. A Japanese-only file is translated (use `large-v3` for that).

## Tips

- Fansub ASS files often have many sign lines. Subarr leaves them out of the check and keeps them, styling and all, when re-timing.
- Add character names to **Names & words for Whisper** before generating: made-up names are what Whisper gets wrong most.
- If an anime show still comes out wrong, open **Spots checked** on an episode. It shows which audio track was used and the gap at each spot. Post it in [Discussions](https://github.com/Jetring1992/Subarr/discussions).
