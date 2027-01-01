# Edge on the NAS (trial)

A second container that runs a clean Microsoft Edge with PathBrain's own extension, to see whether it
can replace the Playwright page loads. Playwright stays until the trial has an answer.

## Add it

Update PathBrain first: the container uses the same image. Then add this under `services:` in the
compose file that runs PathBrain, and bring the stack up.

```yaml
  pathbrain-edge:
    image: ghcr.io/jmorganthall/pathbrain:latest
    container_name: pathbrain-edge
    restart: unless-stopped
    command: python -m pathbrain.edge_container
    user: pwuser
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    shm_size: 1gb
    mem_limit: 3g
    pids_limit: 2048
    labels:
      - "com.centurylinklabs.watchtower.enable=true"
```

It appears on the Devices page as **NAS Edge** after a minute or two. If PathBrain isn't the service named `pathbrain`
in the same file, put its address at the end of `command`. To remove it, delete the block, bring the
stack up with orphans removed, and press Disconnect on the Devices page.

## What it does

- **Installs itself.** Edge comes from Microsoft each time the container is created (about 200 MB) and
  is checked for a newer version at each start. The extension comes from the image, so both change
  only when the container starts, never during a test.
- **Connects itself**, with a new key at each start. Nothing is stored between containers.
- **Stays on trial.** Only Force test now and trial nights use it. Its loads are shown on its own row and in the feed,
  and never count for a profile, a head-to-head or the crown (`PcKey.trial`, `LabSample.trial`).
- **Has no rights.** An ordinary user, no capabilities, no Docker access, none of PathBrain's data.
  Edge's own sandbox is off, because Docker's default rules don't let it start one. The container can
  still reach the home network, PathBrain included, like any device on it.

## Trial nights

**Book a trial night** in its row on the Devices page takes the nightly race's hours once
(`nas_trial.py`). The PC and the NAS test the same profile one after the other, never at once: first the
live profile against itself, 20 times, then profiles that are far apart on the PC, the fastest against the slowest, 20 pairs each.
The row then shows both side by side: usable page loads, how far apart two tests of the same settings
land, and whether the NAS names the same winner. If the NAS is offline when the race is due, the race
runs as usual.

What leaves with Playwright once it has worked: `docs/playwright-removal.md`.
