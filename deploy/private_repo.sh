#!/bin/bash
# Let the box keep updating after the GitHub repository is made PRIVATE. Run as root, in this order:
#   1. bash /opt/sportsbot/deploy/private_repo.sh          makes a key and prints its PUBLIC half
#   2. GitHub > this repository > Settings > Deploy keys > Add: paste that line, leave "write access" OFF
#   3. bash /opt/sportsbot/deploy/private_repo.sh switch   tests the key, then points the box at it
#   4. only after step 3 says SAFE: make the repository private
# The private half never leaves the box. Until the key works, nothing is changed. No live test is restarted.
set -e
SLUG=pointlessbassmusic-byte/pointless-repo
K=/etc/sportsbot-deploy; KEY=$K/id_ed25519
SSH="ssh -i $KEY -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile=$K/known_hosts"
mkdir -p $K
[ -f $KEY ] || ssh-keygen -q -t ed25519 -N "" -C "sportsbot box (read only)" -f $KEY
chown -R sportsbot:sportsbot $K; chmod 700 $K; chmod 600 $KEY
if [ "${1:-}" != "switch" ]; then
  echo "Add this line at https://github.com/$SLUG/settings/keys/new (leave 'Allow write access' unticked):"
  echo; cat $KEY.pub; echo
  echo "Then run: bash /opt/sportsbot/deploy/private_repo.sh switch"; exit 0
fi
if ! sudo -u sportsbot env GIT_SSH_COMMAND="$SSH" git ls-remote --exit-code git@github.com:$SLUG.git refs/heads/main >/dev/null; then
  echo "NOT SAFE: GitHub does not accept the key yet. Nothing changed; keep the repository public."; exit 1
fi
for D in /opt/sportsbot /opt/pointless-repo; do
  [ -d $D/.git ] || continue
  U=$(stat -c %U $D/.git)
  OLD=$(sudo -u $U git -C $D remote get-url origin)
  case "$OLD" in *$SLUG*) ;; *) echo "$D: a different repository, left alone"; continue;; esac
  sudo -u $U git -C $D config core.sshCommand "$SSH"
  sudo -u $U git -C $D remote set-url origin git@github.com:$SLUG.git
  if sudo -u $U git -C $D ls-remote --exit-code origin refs/heads/main >/dev/null; then echo "$D: reads GitHub with the key"
  else
    sudo -u $U git -C $D remote set-url origin "$OLD"; sudo -u $U git -C $D config --unset core.sshCommand
    echo "NOT SAFE: $D could not read with the key and was put back. Keep the repository public."; exit 1
  fi
done
echo "SAFE: the box no longer needs the repository to be public."
