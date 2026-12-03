# Dubbarr

[Dubbarr](https://github.com/Jetring1992/Dubbarr) makes sure files have audio in your language. The two apps can talk to each other. Either one works fine without the other.

## Connect

- In Subarr: Settings → **Dubbarr**: Dubbarr's URL and API key.
- In Dubbarr: Settings → **Subarr**: Subarr's URL and API key (Subarr → Settings → Security).

Press **Test** on both sides.

## What you get

- **Each shows the other's status** on episode pages ("Dub: English ✓" here, "Subs: In sync" there), with a link across.
- **Subarr uses what Dubbarr heard.** Dubbarr listens to audio tracks to learn what language they really are. Subarr trusts that over the file's tags, so it checks against, and generates from, the right track.
- **No dub? Subtitles first.** Files Dubbarr finds without audio in your language depend on their subtitles, so Subarr checks those first, and fixes or generates as usual even if the show isn't monitored here (Settings → *Look after files with no dub*).
- **They take turns.** Both can rewrite a video (Dubbarr strips extra tracks; Subarr can strip a bad embedded subtitle), so each asks the other first and waits if the other is busy with that file.
- **Files Dubbarr is replacing** are skipped until the new file arrives.
- **One subtitle choice for both.** Subarr's *Keep only my language's subtitles* (and *Also keep*) decides which subtitles Dubbarr keeps when it remuxes, and Subarr hands Dubbarr the extra or bad tracks to remove in the same remux. See [[Subtitle Clean-up]]. This needs a Dubbarr version that supports it; with an older one, each app does its own part.
