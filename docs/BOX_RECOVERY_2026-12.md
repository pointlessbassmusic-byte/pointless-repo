# Box recovery checklist (server dark since 2026-11-16)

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
