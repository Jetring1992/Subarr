# How sync checking works

## 1. Pick the subtitle

In order: a subtitle file next to the video in your language (`Show - S01E01.en.srt`), then an untagged one (`Show - S01E01.srt`, if Settings → *Treat subtitle files with no language in the name as your language* is on), then an embedded text track, then an embedded picture track (PGS/VobSub). Forced subtitles are skipped unless you turn on *Also check forced subtitles*.

## 2. Pick spots with dialogue

Subarr uses the subtitle itself to find stretches with lots of ordinary dialogue. It leaves out songs (♪ lines), signs and typesetting, karaoke, translator notes, sound descriptions like `[door slams]`, and the first and last 2 minutes (openings and credits).

## 3. Listen

At each spot it cuts a clip of audio. Voice detection (Silero VAD) checks that someone is actually talking. If not (a concert, a fight scene, silence), it tries another spot 2 minutes later, then earlier.

## 4. Measure the gap

- **Same language** (English audio, English subtitles): Whisper writes down what's said, with a time for every word. Each subtitle line is matched to the words it contains (fuzzy matching), and the gap is *subtitle time − spoken time*.
- **Different language** (English subtitles over Japanese audio), picture subtitles, and [[Anime]]: there are no shared words, so Subarr lines up the pattern of "someone is talking" with the pattern of "a subtitle is on screen". It also tries the common framerate ratios.

If the file has a dub in your language and the words only partly match (dubs have their own script), Subarr re-checks against the original-language track instead of calling the subtitle wrong.

## 5. Read the pattern

| Gaps across the spots | Verdict | What happens |
|---|---|---|
| all under 0.35 s | In sync | Nothing |
| all the same (+2.2, +2.2, +2.1 …) | Out of sync: offset | Shift every line |
| growing steadily (0 → 4 → 8 s) | Out of sync: framerate drift | Stretch the timing |
| jump once or twice (0, 0, +45, +45) | Out of sync: different cut | Find each jump by checking in between, then shift each part |
| people talking, nothing matches | Can't be fixed (wrong subtitle) | Bazarr, then Whisper |
| no pattern | Can't be fixed | Bazarr, then Whisper |
| not enough usable spots | Needs review | Nothing |

## 6. Fix and confirm

A re-timed subtitle is checked again at **new** spots, not the ones the fix was worked out from. Only if that confirms it is the file saved. Otherwise the file goes to **Can't be fixed**.

If an old subtitle has the right words but its timing is a mess, Subarr keeps its lines (names, punctuation, song labels) and places each one where it's actually spoken, instead of writing new text.

## Seeing the details

On an episode, open **Spots checked** to see every spot: the gap it measured, how (words or timing), or why it was skipped.

## Picture subtitles (PGS / VobSub)

These are images, so there are no words to compare. Subarr reads when each picture appears and runs the timing check against the original audio. Clearly off means flagged (they can't be re-timed, only replaced). Otherwise, with *Trust disc subtitles* on, they count as good: **Disc subs (trusted)**.
