# First setup

This assumes Subarr is running (see [[Installation]]) and you can open `http://SERVER:6464`.

## 1. Create your login

The first visit asks for a username and password. Settings → Security can switch to Basic auth, or to *External* if a reverse proxy already handles logins, and can skip the login for local addresses.

## 2. Connect Sonarr and Radarr

Settings → **Sonarr** / **Radarr**: paste the URL (e.g. `http://192.168.1.10:8989`) and the API key (Sonarr → Settings → General → Security). Press **Test**, then **Save**. Saving starts a library sync, which lists your shows and movies.

## 3. Check the paths

Sonarr and Radarr report files using *their* paths, e.g. `/tv/Show/Season 1/ep.mkv`. If Subarr sees your media at a different path, it usually works out the mapping on the first sync (e.g. `/tv=/media/tv`) and logs it in **Activity**.

If files show *Error: file not found*, add the mapping yourself: Settings → **Path mappings**, one per line, `path in Sonarr=path in Subarr`. For example:

```
/media/Media/TV Shows=/media/TV Shows
```

## 4. Choose what to check

Shows and movies start **unmonitored**, so a big library doesn't queue tens of thousands of checks at once.

- **See how the whole library stands:** press **Check All** on Series or Movies. Every file is checked once, report only, and the tiles at the top count Good, Out of sync, Can't be fixed, Missing, Can't read, Needs review and Not checked. Search or filter first to check only those titles.
- **Let Subarr look after a show:** click its bookmark, or **Monitor this** on its page. Its files are checked now, and every new import later.
- **Monitor everything new:** Settings → *Monitor new shows and movies*.

## 5. Look at the results, then turn off dry run

In dry run, Subarr reports what it *would* do. Open a few episodes and expand **Spots checked** to see the gap it measured at each spot. When the results look right, turn off **Dry run** in Settings. Monitored files are then fixed automatically, and the Fix, Try Bazarr and Generate buttons work.

## 6. Optional extras

- **Webhooks:** Settings shows a webhook URL for Sonarr and Radarr. Add it in Sonarr/Radarr → Settings → Connect → Webhook, with *On Import* and *On Upgrade* ticked, and new files are checked within seconds.
- **[[Bazarr]]:** ask Bazarr for a better subtitle before generating.
- **[[Dubbarr]]:** share what each audio track really is.
- **Plex / Jellyfin:** refresh the item right after a subtitle changes.
- **Notifications:** any [Apprise](https://github.com/caronc/apprise/wiki) URL (Discord, ntfy, Pushover, Telegram, email…).
- **[[Schedule and Performance]]:** limit automatic work to certain days and hours.
