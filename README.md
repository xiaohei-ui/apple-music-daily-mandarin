# Apple Music 每日国语推荐 30 首（网易云精选 + GitHub Actions + iPhone 快捷指令）

每天北京时间 **06:30** 在 GitHub 云端自动从网易云音乐「华语」热门/精选歌单采集并去重生成 30 首优质国语歌，再通过 iPhone 自带的「快捷指令」自动生成当天 Apple Music 歌单或直接开播。

- **零费用、免 Apple 开发者账号、免网易云登录**
- **近 14 天自动去重**（`output/history.json`），同一歌手每天最多推 2 首
- **电脑不开机也能每天自动更新**

---

## 第一步：上传到 GitHub 开启每日自动生成（约 3 分钟）

1. 登录 GitHub，点击右上角 **+** → **New repository**，新建一个 **Public（公开）** 仓库（例如 `apple-music-daily-mandarin`）。
   > 设为 Public 仓库：GitHub Actions 免费不限量，且 iPhone 快捷指令可以直接免登录读取 Raw 链接。
2. 将本文件夹全部内容推送到该仓库（确保包含 `.github/workflows/daily-playlist.yml`）。
3. 在 GitHub 仓库页顶部进入 **Actions** → 左侧点击 **Daily Mandarin Playlist for Apple Music** → 右侧点击 **Run workflow** 测试运行一次。
4. 你的歌单纯文本直链（直接复制到 iPhone 快捷指令）：
   ```text
   https://raw.githubusercontent.com/xiaohei-ui/apple-music-daily-mandarin/main/output/daily_30.txt
   ```
   > 提示：如果你手机网络访问 `raw.githubusercontent.com` 较慢，也可以改用 jsDelivr 镜像链接：
   > `https://cdn.jsdelivr.net/gh/xiaohei-ui/apple-music-daily-mandarin@main/output/daily_30.txt`

---

## 第二步：在 iPhone 上搭建「快捷指令」（约 2 分钟）

打开 iPhone 自带的 **快捷指令** App，点右上角 **+** 新建，命名为 **`每日国语30首`**，按顺序添加以下动作：

1. **URL**：填入第一步拿到的 `daily_30.txt` 链接
2. **获取 URL 内容**（自动连接上一步的 URL）
3. **拆分文本**：拆分「URL 内容」，按 **新行** 拆分
4. **重复每一项**：重复「拆分文本」中的每一项
   - （循环内）**如果**：「重复项目」**有任何值**
     - **搜索 iTunes Store**：
       - 搜索内容选 **重复项目**
       - 媒体选 **音乐**
       - 实体选 **歌曲**
       - 国家/地区选 **中国大陆**
       - 结果数改为 **1**
     - **添加到变量**：将「iTunes Store 产品」添加到变量，变量名填 **`今日歌单`**
   - **结束如果**
5. **结束重复**
6. **最后一步（两种听歌模式二选一）**：
   - **模式 A：每天自动建一个当天歌单（推荐）**
     - 添加 **创建播放列表**
     - 播放列表名称填：`每日国语 ` + 点击键盘上方插入 **当前日期**（点一下当前日期，将日期格式设为自定义 `MM-dd`，效果如 `每日国语 12-30`）
     - 曲目选变量 **`今日歌单`**
   - **模式 B：直接开听，不在歌单列表里留旧歌单**
     - 添加 **播放音乐** → 选择变量 **`今日歌单`**

点击右下角 **▶ 运行** 试一次，几秒到十几秒后你的 Apple Music 里就会出现今天全新的 30 首国语歌！

---

## 第三步：设成每天早上自动执行（零手动操作）

1. 在 iPhone「快捷指令」App 底部切换到 **自动化** 标签页。
2. 点右上角 **+** → 选择 **特定时间**。
3. 时间设为 **07:30**（比云端 06:30 生成晚一点，确保已经更新），重复选 **每天**。
4. 选择 **立即运行**（这样完全后台自动跑，不用你点确认）→ 点下一步 → 选择刚刚建好的 **`每日国语30首`**。

---

## 第四步：越用越懂你的小技巧

- **加入你最爱的网易云歌单**：编辑 `config.json` 中的 `custom_netease_playlists`，填入你平时在网易云喜欢的华语歌单 ID（网易云分享链接里的 `id=数字`），脚本会优先从你的私藏歌单池抽选。
- **调教 Apple Music 算法**：听到喜欢的歌顺手在 Apple Music 点一下 **星标（喜爱）**，坚持一两周后 Apple Music 自己的推荐也会明显更偏向你的华语口味。
- **修改数量或过滤词**：都在 `config.json` 里直接修改即可（`target_count`、`exclude_keywords`、`max_per_artist`、`history_days`）。
