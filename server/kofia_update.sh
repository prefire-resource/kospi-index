#!/bin/bash
# KOFIA (freesis) collector -> push kofia_funds.csv to GitHub
# Run daily by cron on the AWS server.
#   0 11 * * 1-5 /bin/bash $HOME/kospi-index/server/kofia_update.sh >> $HOME/kofia.log 2>&1

cd "$HOME/kospi-index" || exit 1
export PYTHONUNBUFFERED=1

echo "===== $(TZ=Asia/Seoul date '+%Y-%m-%d %H:%M KST')"

git pull -q --rebase
if [ $? -ne 0 ]; then
  echo "[FAIL] git pull"
  exit 1
fi

python3 -c "from collectors import kofia; kofia.run()"
if [ $? -ne 0 ]; then
  echo "[FAIL] kofia collect"
  exit 1
fi

git add data/kofia_funds.csv

if git diff --cached --quiet; then
  echo "[OK] no new data (holiday or already up to date)"
  exit 0
fi

git commit -q -m "kofia: $(TZ=Asia/Seoul date +%Y-%m-%d)"

git push -q
if [ $? -ne 0 ]; then
  echo "[RETRY] push rejected, rebasing"
  git pull -q --rebase
  git push -q
  if [ $? -ne 0 ]; then
    echo "[FAIL] push"
    exit 1
  fi
fi

LAST=$(python3 -c "import pandas as pd; print(pd.read_csv('data/kofia_funds.csv',parse_dates=['date']).date.max().date())")
echo "[OK] pushed. kofia_funds.csv latest = $LAST"
