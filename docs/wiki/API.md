# API

Every endpoint takes the API key from Settings → Security, either as an `X-Api-Key` header or as `?apikey=`. Bodies are JSON. `app` is `sonarr` or `radarr`. `ids` are Sonarr series / Radarr movie IDs for `items`, and episode-file / movie-file IDs for `files`.

```bash
curl -H "X-Api-Key: $KEY" http://SERVER:6464/api/status
```

## Status

| Method | Path | Notes |
|---|---|---|
| GET | `/api/health` | `{"status":"ok"}`, no key needed. For container health checks |
| GET | `/api/status` | Version, current job, queue size, paused, waiting for schedule, counts per status, dry run |
| POST | `/api/pause` | `{"paused": true}` |
| POST | `/api/scan` | Sync the library from Sonarr/Radarr |

## Tasks

| Method | Path | Body |
|---|---|---|
| GET | `/api/tasks` | What's running and every waiting task (first 200 per section), with IDs |
| POST | `/api/tasks/stop` | Stop the running task |
| POST | `/api/tasks/cancel` | `{"ids": [...]}`, or `{"lane": "urgent" \| "sync" \| "light" \| "heavy"}`, `{"kind": "generate"}`, or `{"all": true}` |
| POST | `/api/tasks/next` | `{"id"}`: run it next |
| POST | `/api/tasks/model` | `{"id", "model"}`: change a waiting generation's model (`""` for the default) |

## Shows and movies

| Method | Path | Body |
|---|---|---|
| POST | `/api/items/enable` · `/api/items/disable` | `{"app","ids"}`: monitor or unmonitor |
| POST | `/api/items/check` | `{"app","ids"}`: check every file again |
| POST | `/api/items/fix` | `{"app","ids"}`: re-time the out-of-sync files |
| POST | `/api/items/bazarr` | `{"app","ids"}`: Try Bazarr for files missing a subtitle or that can't be fixed |
| POST | `/api/items/generate` | `{"app","ids","model"?}`: generate for those files |
| POST | `/api/library/check` | `{"app","ids"?}`: Check All (every title if `ids` is left out) |
| POST | `/api/items/{app}/{id}/anime` | `{"mode": "auto" \| "on" \| "off"}` |
| POST | `/api/items/{app}/{id}/words` | `{"words": "Name One, Name Two"}` |

## Files

`POST /api/files/{action}` with `{"app","ids"}`, where `action` is:

| Action | Does |
|---|---|
| `check` | Check now |
| `fix` | Re-time |
| `bazarr` | Try Bazarr |
| `generate` | Generate with Whisper (`"model"` optional) |
| `regenerate` | Generate again (`"model"` optional) |
| `ignore` | Leave alone |

`fix`, `bazarr`, `generate` and `regenerate` are refused while dry run is on.

## Webhooks

`POST /api/webhook/sonarr?apikey=KEY` and `/api/webhook/radarr?apikey=KEY` take Sonarr/Radarr's webhook payloads (*On Import*, *On Upgrade*). Settings shows the full URLs ready to copy.
