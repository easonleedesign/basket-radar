# basket-radar repo 清理清單（下次推送一起處理）

在 food_market 資料夾操作，用 GitHub Desktop 推送（CLI push 會被 osxkeychain 舊憑證擋 401）。

## 1. 加入 README
- [ ] 把新的 README.md 放進 food_market（已更新三分類、海鮮／家禽資料來源、177 顆 icon）

## 2. 移除探測腳本（repo 裡的）
- [ ] probe_meat_fish.py
- [ ] probe_meat2.py
- [ ] probe_poultry2.py
- [ ] probe_poultry3.py
（本機刪掉這四個檔案，GitHub Desktop 會顯示為刪除，一起 commit 即可）

## 3. 順手確認不要推上去的
- [ ] app_*.py 舊版備份、run_daily.sh、setup_schedule_mac.sh、auto_update.sh、archive.log、data/latest_rankings.md、data/weekly_rankings.json
- [ ] .gitignore 已涵蓋 __pycache__/、*.pyc、archive.log、.DS_Store、*.bak；probe_*.py 可加進 .gitignore 避免再推上去

## 4. 一次 commit 推送
- [ ] Commit：README.md、刪除的 probe 腳本、（若有）app.py／fetch_archive.py／analyze.py／data/basket_radar.db
- [ ] Push origin，等 Render 重部署，開 https://basket-radar.onrender.com 確認資料日期與三分類
- [ ] 推完跟湯圓說一聲，湯圓開公開站與 repo 核對
