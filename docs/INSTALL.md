# Installing Subarr

Subarr is one container. It needs:

- **a `/config` folder** for its database and settings, kept between updates
- **your media**, read/write, so Subarr can write subtitles (read-only works for checking only)
- **port 6464** for the web interface (keep it on your LAN or VPN)

**One thing matters everywhere: paths.** Sonarr and Radarr tell Subarr where each file is, using *their* paths, e.g. `/tv/Show/Season 1/ep.mkv`. The easiest setup mounts your media in Subarr at the **same path** Sonarr/Radarr use. If you can't, Subarr usually works out the mapping itself on the first library sync. If it doesn't, add one in Settings → *Path mappings* (`path in Sonarr=path in Subarr`).

Jump to: [Unraid](#unraid) · [Docker Compose](#docker-compose) · [docker run](#docker-run) · [TrueNAS SCALE](#truenas-scale) · [Synology](#synology) · [Kubernetes](#kubernetes)

---

## Unraid

Install **Subarr** from Community Apps (or **Subarr-GPU** for an NVIDIA card; it needs the *Nvidia Driver* plugin). Before it's listed there, you can load the template from the terminal:

```
wget -O /boot/config/plugins/dockerMan/templates-user/my-Subarr.xml https://raw.githubusercontent.com/Jetring1992/Subarr/main/unraid/subarr.xml
```

Then Docker → Add Container → Template → **Subarr** under *User templates*.

## Docker Compose

```yaml
services:
  subarr:
    image: ghcr.io/jetring1992/subarr:latest
    container_name: Subarr
    restart: unless-stopped
    ports:
      - "6464:6464"
    environment:
      - TZ=America/New_York
      - PUID=1000         # the user that owns your media
      - PGID=1000
    volumes:
      - ./subarr-config:/config
      - /path/to/media:/media     # ideally the same path Sonarr/Radarr use
    read_only: true
    tmpfs:
      - /tmp:size=2g         # audio is decoded here while generating subtitles (about 115 MB per hour of video)
    security_opt:
      - no-new-privileges:true
    cap_drop: [ALL]
    cap_add: [CHOWN, SETUID, SETGID]   # only to fix /config ownership and switch to PUID/PGID at start
```

`docker compose up -d`, then open `http://<server>:6464`.

### With an NVIDIA GPU

Use the `:cuda` image and give the container the GPU:

```yaml
services:
  subarr:
    image: ghcr.io/jetring1992/subarr:cuda
    # ...everything else as above...
    environment:
      - NVIDIA_VISIBLE_DEVICES=all
      - NVIDIA_DRIVER_CAPABILITIES=compute,utility
    deploy:
      resources:
        reservations:
          devices:
            - driver: nvidia
              count: 1
              capabilities: [gpu]
```

This needs the NVIDIA driver and the NVIDIA Container Toolkit on the host. Check with `nvidia-smi` on the host first.

## docker run

```
docker run -d --name Subarr --restart unless-stopped -p 6464:6464 \
  -e TZ=America/New_York -e PUID=1000 -e PGID=1000 \
  -v /path/to/subarr-config:/config -v /path/to/media:/media \
  --read-only --tmpfs /tmp:size=2g --security-opt no-new-privileges:true \
  --cap-drop ALL --cap-add CHOWN --cap-add SETUID --cap-add SETGID \
  ghcr.io/jetring1992/subarr:latest
```

## TrueNAS SCALE

TrueNAS SCALE 24.10 (Electric Eel) and later run apps with Docker, and **Install via YAML** takes a Docker Compose file.

1. **Make a dataset for the config**, e.g. `apps/subarr`. Give the `apps` user (UID/GID 568) read/write on it (dataset → Permissions).
2. **Media:** the `apps` user needs read/write access to your media dataset. Most TrueNAS media setups already grant this, because Sonarr and Radarr run as `apps` too.
3. Apps → **Discover Apps** → **⋮** (next to *Custom App*) → **Install via YAML**. Name it `subarr` and paste:

```yaml
services:
  subarr:
    image: ghcr.io/jetring1992/subarr:latest
    restart: unless-stopped
    ports:
      - "6464:6464"
    environment:
      - TZ=America/New_York
      - PUID=568
      - PGID=568
    volumes:
      - /mnt/tank/apps/subarr:/config
      - /mnt/tank/media:/media     # use the same path your Sonarr/Radarr app uses for media
    tmpfs:
      - /tmp
```

Change `tank/...` to your pool and datasets. Keep `restart: unless-stopped`: TrueNAS doesn't restart YAML apps after a reboot without it.

4. Open `http://<truenas-ip>:6464`.

**GPU on TrueNAS:** first turn on TrueNAS's NVIDIA driver (Apps → Configuration → Settings → *Install NVIDIA Drivers*) and check that `nvidia-smi` works in the TrueNAS shell. Then use `ghcr.io/jetring1992/subarr:cuda`, and add the `NVIDIA_*` lines and the `deploy:` block from [With an NVIDIA GPU](#with-an-nvidia-gpu) to the YAML.

**Updating:** TrueNAS can be slow to notice new `:latest` images for YAML apps. Use the app's **Update** button if it offers one; otherwise **Edit** → **Save** pulls the newest image.

## Synology

Container Manager (DSM 7.2+) → **Project** → **Create**. Pick a folder for the project, choose *Create docker-compose.yml*, and paste the [Docker Compose](#docker-compose) file above with:

- `PUID` / `PGID`: the user and group that own your media. Find them over SSH with `id <username>`.
- volumes: e.g. `/volume1/docker/subarr:/config` and `/volume1/media:/media`.

Then **Next** → **Done**. Open `http://<nas-ip>:6464`.

## Kubernetes

Ready-made manifests are in [`deploy/kubernetes/`](../deploy/kubernetes/): a Deployment, a Service and a PersistentVolumeClaim for `/config`.

```
kubectl create namespace media            # or use your own
kubectl -n media apply -f https://raw.githubusercontent.com/Jetring1992/Subarr/main/deploy/kubernetes/subarr.yaml
```

Before applying, edit the **media volume** at the bottom of the Deployment. It's a `hostPath` placeholder: point it at the same storage Sonarr/Radarr use (an existing PVC, NFS, or hostPath), ideally mounted at the same path as in Sonarr/Radarr. Then:

- **Web UI:** `kubectl -n media port-forward svc/subarr 6464:6464` and open `http://localhost:6464`, or add an Ingress or LoadBalancer in front of the Service.
- **User:** the pod runs as UID/GID 1000 with a read-only root filesystem and no extra privileges. Change `runAsUser`, `runAsGroup` and `fsGroup` to the user that owns your media.
- **One replica only:** Subarr keeps its database in SQLite on `/config`, so don't scale it beyond 1. The Deployment uses `strategy: Recreate` for this reason.
- **Sonarr/Radarr URLs** inside the cluster are usually `http://sonarr.media.svc.cluster.local:8989`. Use the same form for Bazarr and Dubbarr if you run them.

**GPU:** use `subarr-gpu.yaml` instead. It's the same but with the `:cuda` image and `nvidia.com/gpu: 1`. It needs the [NVIDIA device plugin](https://github.com/NVIDIA/k8s-device-plugin) (or the GPU Operator) on the cluster. If your cluster uses a runtime class for NVIDIA, uncomment `runtimeClassName: nvidia`.

---

Something not working? Settings → **Diagnostics** checks ffmpeg, Whisper and the GPU, and whether Subarr can see your media. Bugs and questions: [GitHub issues](https://github.com/Jetring1992/Subarr/issues).
