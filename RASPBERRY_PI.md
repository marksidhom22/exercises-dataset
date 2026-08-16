# Raspberry Pi home-server deployment

The FastAPI server is the source of truth for workout lists. Every browser that
opens the same Raspberry Pi address reads and writes the same JSON document.

```text
Android / iPad / laptop
          |
          | http://exercise-pi.local:8000
          v
     Raspberry Pi
       server.py
          |
          +-- exercise browser and media
          +-- GET/PUT /api/workouts
                     |
                     v
            storage/workouts.json
```

The exercise catalogue remains in `data/exercises.json`. Personal lists are
runtime data in `storage/workouts.json`, which is intentionally ignored by
Git.

## 1. Prepare Raspberry Pi OS

Connect the Pi and mobile device to the same non-guest home network.

```bash
sudo apt update
sudo apt install -y git python3 python3-venv
```

Optionally run `sudo raspi-config`, choose **System Options  Hostname**, and
set `exercise-pi`. A DHCP reservation in the router is also recommended.

## 2. Clone and install

```bash
cd ~
git clone https://github.com/marksidhom22/exercises-dataset.git
cd exercises-dataset
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
```

## 3. Run a foreground test

```bash
.venv/bin/python server.py
```

The server listens on every network interface on port 8000. Do not configure
multiple Uvicorn workers; JSON writes use one server process.

In another terminal, run `curl http://127.0.0.1:8000/api/health` and
`hostname -I`. If the Pi address is `192.168.1.42`, open
`http://192.168.1.42:8000` on the phone. You can also try
`http://exercise-pi.local:8000`. Stop the test with **Ctrl+C**.

## 4. Migrate old browser lists

Browser storage cannot move between `file://`, `127.0.0.1`, a Pi IP, and a
`.local` hostname because they are different browser origins.

If the server uses the old origin, the browser automatically uploads its cache
while the server is at its initial revision. For a different origin:

1. Open the updated `index.html` from the old file location or address.
2. Open **My Lists** and select **Export**.
3. Open the Pi-hosted application.
4. Open **My Lists**, select **Import**, and choose the JSON backup.
5. Verify all lists and memberships before deleting the backup.

Import replaces the shared collection and asks for confirmation if lists exist.

## 5. Install the boot service

```bash
sudo cp deploy/exercises-dataset.service.example /etc/systemd/system/exercises-dataset.service
sudo nano /etc/systemd/system/exercises-dataset.service
```

Replace every `YOUR_PI_USERNAME` with `whoami` output, then run:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now exercises-dataset
systemctl status exercises-dataset
```

View logs with:

```bash
journalctl -u exercises-dataset -n 100 --no-pager
```

## 6. Verify and maintain persistence

1. Create a list and add an exercise on the phone.
2. Open the Pi URL in another browser and verify it.
3. Already-open pages refresh when visible and every 15 seconds.
4. Restart with `sudo systemctl restart exercises-dataset`.
5. Reload both browsers and verify the data remains.

The first change creates `storage/workouts.json`. Each change atomically
replaces the file and increments its revision.

Back up:

```bash
cp storage/workouts.json ~/workouts-backup.json
```

Update:

```bash
cd ~/exercises-dataset
git pull --ff-only
.venv/bin/python -m pip install -r requirements.txt
sudo systemctl restart exercises-dataset
```

## Configuration

| Variable | Default | Purpose |
|---|---|---|
| `EXERCISE_SERVER_HOST` | `0.0.0.0` | Network interface |
| `EXERCISE_SERVER_PORT` | `8000` | HTTP port |
| `EXERCISE_WORKOUTS_FILE` | `storage/workouts.json` | Runtime JSON path |

## Troubleshooting and security

If the phone cannot connect, verify both devices use the same non-guest Wi-Fi,
try the numeric `hostname -I` address, check the service status, and check
router AP/client isolation.

If lists appear but cannot be changed, open
`http://PI_ADDRESS:8000/api/health`. The page may be showing a read-only cache
while the server is unavailable. Check service logs and storage permissions.

There are no user accounts in this version. Anyone on the home network who can
open the URL can modify shared lists. Do not forward port 8000 to the public
internet. For remote access, add authentication and HTTPS or use a trusted VPN.
