# Schedule and performance

## How heavy is it?

Rough figures for a typical 6–8 core home-server CPU:

| Job | CPU | NVIDIA GPU |
|---|---|---|
| Sync check, same language (`small`, ~2.5 min of audio) | ~20–40 s per episode | a few seconds |
| Sync check by timing (other language, anime, picture subs) | ~5 s per episode | same |
| Generate a 45-min episode, `small` | ~5–12 min | ~1 min |
| Generate a 45-min episode, `large-v3-turbo` | ~15–30 min | ~1–3 min |

After the first pass, only new or changed files are checked, including when Bazarr swaps in a new subtitle.

## Keeping it polite

- **One job at a time**, with a **Pause** button in the top bar.
- **CPU threads** (Settings → Whisper): 0 lets Whisper decide.
- **Schedule** (Settings → Schedule):
  - *Days* automatic work may run
  - *Run checks between*, e.g. `1-7`
  - *Generate subtitles between*, e.g. `2-6`, for full generations, which are the heavy part

  Empty means any time. Work queued outside the window waits, and the top bar shows *Waiting for schedule*. **Buttons you press always run right away.**
- **Monitor only what you want** (see [[First Setup]]).

## GPU

Use the GPU image (`ghcr.io/jetring1992/subarr:cuda`, or the *Subarr-GPU* Unraid template). See [[Installation]].

Whisper runs in a separate process that is **stopped after 5 minutes idle** (Settings → *Release the GPU after*), which frees the GPU's memory. Some dashboards (Unraid's GPU plugin, `nvidia-smi`) list a container as "using the GPU" whenever the GPU is passed through to it, even with nothing running. Check the memory used instead: it drops to zero once Whisper is released.

The check model and the generate model are separate, so checks can stay on `small` while generation uses `large-v3-turbo`.

## Memory

Subarr itself needs around 150–300 MB. While Whisper is working, its separate process adds roughly 1–2 GB (the model and, with a GPU, NVIDIA's libraries); it's stopped after *Release the GPU after* minutes idle, and that memory goes with it. Whole audio tracks (for generating and fine-tuning) are decoded to a temporary file rather than held in memory, and speech detection over a whole film runs in pieces, so long films don't make Subarr balloon.
