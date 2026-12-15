# Box recovery checklist (server dark since 2026-11-16)

## Correction 2026-12-15: what was lost, and when

This page dated the outage from the last telemetry export. That export
was 2026-11-16 19:35Z: the delayed GitHub schedule's last run before the
shutdown. The host itself ran until **2026-11-17 17:47Z**. The box journal
(`docs/SIGNALS_2026-09-17.md`, 2026-12-10 entry; #144) shows the recorder
units Stopped 2026-11-17 17:47:32Z and Started 2026-12-10 01:20:46Z.

- **The hole every recorder shares:** 2026-11-17 17:47Z → 2026-12-10
  01:20Z, about 22.3 days. It covers queue, pre-match, book-lines, LIP,
  fresh-watch, weather snapshots and the sim book. Nothing is backfilled.
- **Not lost:** the databases from before the hole, including the
  queue recorder's from 2026-10-20. They came back with the restored image.
- **The fill-share test's window:** it ends partway through day 28, not
  day 27 as the Status section below says. Day 29 is missing. The
  amendment in #145 uses these figures.

The status section below is left as written on 2026-12-10.

## Status 2026-12-10 02:00Z: the box is back

The Linode was restored from a recovery image onto the same address. The
first telemetry export (01:59Z) shows the following.

- **Code and update.** The box is on main's latest (27cbed9) and the daily
  update reported ok. Telemetry reaches it again; GitHub reads the new host
  key at run time.
- **Queue data.** The queue recorder's database survived, from
  2026-10-20 11:50Z on, and recording has resumed. The next export prints
  the hole's exact edges ("gap last … resumed …").
- **Two units the image brought back that must not stay.**
  - `sportsbot-maker.service` is the old live maker unit, removed from the
    repo in October. It runs `maker_test.local.yaml` with
    `SPORTSBOT_LIVE=1`. It places nothing today: no keys, $0 budget. But
    the moment `keys.sh` sets live mode and the learning budget, it would
    trade real money without `golive.sh`'s typed confirmation, and beside
    `golive.sh` it would make two live processes on one account.
  - `sportsbot.service` is running its default paper config on the sim's
    database. That duplicates `sportsbot-sim`. `golive.sh` starts this
    unit itself, with the live drop-in, when you go live.

Run these three blocks now, one at a time, and paste the last output back:

```
systemctl disable --now sportsbot-maker sportsbot
```

```
rm -f /etc/systemd/system/sportsbot-maker.service && systemctl daemon-reload
```

```
systemctl list-units 'sportsbot*' --no-pager
```

The rest of this page is the original checklist, kept for the next outage.

The nightly telemetry job has failed at its first ssh contact
(`ssh-keyscan`) every night since 2026-11-17, so GitHub cannot reach the
box at all. Run these on the server as root, in Termius, one block at a
time, and paste every output back. Nothing here changes anything except
step 9, which runs the normal daily update.

## 0. Linode dashboard (Safari)

Linodes → the sportsbot box. Is it **Running**? If it is Offline, press
Power On. Note the public IPv4: telemetry and deploy expect
`97.107.138.196`. If it differs, the `SERVER_HOST` repository secret needs
the new one.

## 1. Up since when

```
uptime -s
```

## 2. Disk (a full disk stops every recorder)

```
df -h /
```

```
du -sh /opt/sportsbot/data
```

## 3. Why it went down: the end of the previous boot's log

```
journalctl -b -1 -n 40 --no-pager
```

## 4. Units

```
systemctl --failed --no-pager
```

```
systemctl list-units 'sportsbot*' 'weather*' --no-pager
```

```
systemctl list-timers --no-pager
```

## 5. The queue recorder's database (the fill-share test's data)

```
ls -la /opt/sportsbot/data/queue_forward.sqlite
```

## 6. Which code is deployed

```
cat /opt/sportsbot/data/update_status.json
```

```
sudo -u sportsbot git -C /opt/sportsbot log -1 --format='%h %ci %s'
```

## 7. Is ssh open to the world (what GitHub's telemetry needs)

```
ss -ltn | grep ':22 '
```

```
ufw status
```

## 8. The public IP the box sees

```
curl -s https://ifconfig.me
```

## 9. Run the daily update now (pulls main, reinstalls, restarts the paper units)

```
systemctl start sportsbot-update
```

```
cat /opt/sportsbot/data/update_status.json
```

`"status": "ok"` with a `head` matching main's latest commit means the
self-deploy works again. Then tell Claude, who re-runs the telemetry job
from GitHub to confirm the push path, so you do not need to.

## 10. If the queue recorder is not running after step 9

```
systemctl restart sportsbot-queuelog
```

```
systemctl is-active sportsbot-queuelog
```
