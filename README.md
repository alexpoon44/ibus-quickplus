# 極速成（QuickPlus）

**廣東話速成輸入法**（IBus）：用速成碼打繁體字，候選按粵語（廣東話）詞頻、上文同用家習慣智能排序，專為香港用家而寫。

| | |
| --- | --- |
| 引擎名 | `quickplus`（顯示名「極速成」） |
| 編碼 | 廣東話速成：每個字最多兩碼（頭碼＋尾碼），詞語＝首字頭碼＋尾字尾碼 |
| 平台 | Debian 13（IBus 1.5.32、Python 3.13）測過；其他用 IBus 嘅桌面理應啱用 |

## 一分鐘開始

1. 砌兼安裝：
   ```sh
   ./build-deb.sh
   sudo dpkg -i build/ibus-quickplus_1.1.6-1_all.deb
   ```
2. **登出再登入**（或重開機），等 IBus 讀到新引擎。
   IBus 1.5.32 行緊嘅 daemon 唔會監察 `/usr/share/ibus/component/` 有冇新檔案，所以裝完一定要重啟 daemon 先見到。
3. 加輸入來源：撳 Super 搵「極速成設定」開一次，或者行
   `quickplus-setup --enable`（亦可以自己去 設定 → 鍵盤 → 輸入來源 加）。
4. 撳 **Super + 空白鍵** 切去「極速成」。

## 點打

| 鍵 | 中文模式 | 英文模式 |
| --- | --- | --- |
| `a`–`z` | 打速成碼（最多兩碼）；打第三個字母會**自動上第一個候選**再開新碼 | 直接打英文字母 |
| `1`–`9` | 揀候選／聯想／Emoji（冇候選就照出數字） | 直接打出數字 |
| 空白 | 上第一個候選（游標移咗就上游標嗰個）；冇碼就放行 | 直接出空格 |
| Enter | 原碼上屏（例如想打英文 `ba`） | 直接換行 |
| Backspace | 刪最後一個碼；冇碼就放行 | 直接刪字 |
| Esc | 清走個碼／收埋聯想 | 放行 |
| PageUp / PageDown、方向鍵 | 翻頁／郁游標 | 放行 |
| 單撳 Shift | 切換中／英（右上角指示器會由「速」變「英」）；Shift 鍵本身一定放行俾 app | 切換中／英 |
| Shift + 字母 | 直接出英文大楷（唔轉模式） | 正常大楷 |
| Shift + Enter／方向鍵／翻頁 | 上咗打緊嘅嘢先，再放行（換行、揀文字） | 放行 |
| Shift + 符號 | 當標點處理（見下面標點嗰兩行） | 放行（半形） |
| `` ` `` | 冇碼：入 Emoji 搜尋；打咗一個碼：萬能鍵（`b` `` ` `` ＝所有頭碼 b 嘅字） | 放行 |
| 標點 `, . ? ! : ; " '` | **即上屏**首選；連按同一個鍵輪流換其他標點；引號會自動開合配對 | 放行（半形） |
| 其他標點（`[ ] { } < > / \ | ( ) - ~` 等） | 當係一個碼，顯示候選（例如 `[` → 「〔［【〖［」） | 放行（半形） |
| Ctrl／Alt／Super + 鍵 | 有碼打緊會先上字，然後放行 | 放行 |

英文模式只係用來暫時唔好俾速成碼搶咗啲字母：所有鍵一律直接交返 app，冇 preedit、冇候選窗。

Shift 鍵嘅按下同放開唔會被輸入法食咗，所以 Shift+Enter、Shift+符號、Shift+方向鍵揀文字呢啲組合鍵，
喺任何 app 入面都同冇開輸入法嗰陣一樣；單撳 Shift（中間冇撳過其他鍵）依然切換中／英。

### 智能喺邊

- **智能排序**：候選分數 = log( λ·P(字|上文) + (1−λ)·P(字) )。
  P(字) 嚟自粵語詞頻（rime-cantonese）加少少書面語詞頻；P(字|上文) 嚟自粵語 n-gram 聯想詞庫。
  所以「香」之後打 `e`，「港」會排第一；「唔」之後打 `o`，「係」會排第一。
- **聯想**：上咗字停頓約 0.35 秒就彈出跟住嘅詞（撳數字揀）。延遲係為咗唔會搶咗你打數字嘅鍵。
- **詞語直接輸入**：兩碼出整個詞（`hu` → 香港），單字優先，詞語跟住。
- **學習**：你揀過嘅字詞會加分（常用嘅排前）；同一串字打過兩次就自動變成你嘅詞語。
  資料喺 `~/.local/share/quickplus/user.db`，可以喺設定介面管理或者清空。
- **容錯**：兩碼搵唔到字時，會試相近字根（目／日、口／田、木／禾…）同調轉次序，再唔係就退返頭碼。
- **萬能鍵**：唔記得尾碼就打 `` ` ``（`b` `` ` `` 列出所有頭碼 b 嘅字）。
- **Emoji**：`` ` `` 開頭打英文（`banana`）或者粵拼（`siu` → 笑、`sam` → 心）；冇打關鍵字就顯示最近用過＋常用 Emoji（多過一頁，PageUp／PageDown 翻頁、方向鍵郁游標、空白或 1–9 揀）。
- **輸出**：繁體（預設）／簡體／香港字形；候選窗已經顯示轉換後嘅字。
- **傳統排序**：想跟返字表次序，喺設定揀「傳統」。

## 設定

- 圖形介面：`quickplus-setup`（或者 IBus 狀態列選單 →「設定…」）
- 設定檔：`~/.config/quickplus/config.json`（改完即刻生效，唔使重啟）
- 學習資料：`~/.local/share/quickplus/user.db`
- 偵錯：開引擎前設 `QUICKPLUS_DEBUG=1`；想寫 log 檔就設 `QUICKPLUS_LOG=/path/to/log`

## 已知限制

- 失去焦點嗰陣，引擎會嘗試將打緊嘅碼上屏，但 IBus 1.5.32 嘅 daemon 唔會將 focus-out 之後嘅 commit 轉發俾程式，
  所以實際效果係「打咗一半轉咗視窗＝冇上到字」。
- 標點係按**打出嚟嘅字元**識別（`" ' , . / < > ? [ ] { } \ |` 等），唔係按實體鍵位；GNOME 會跟引擎 XML 嘅 `<layout>us</layout>` 切鍵盤佈局，所以喺 GNOME 用緊呢個引擎時標點鍵就係 US 位置。
- 自動上字（上第三個鍵）一定上排第一嘅候選；想要第二個就要先撳數字。
- 詞語表只收錄詞頻較高嘅詞（每個兩碼最多 60 個），罕有詞要逐個字打。
- 聯想詞庫係由語料 n-gram 抽出嚟嘅，跨詞嘅組合未必齊。

## 開發

```
src/quickplus/        引擎（core.py 係 pure Python 狀態機；ibus_engine.py 係 IBus 接駁）
tools/build_data.py       將 data/upstream/ 砌成 build/data.db（SQLite）
tools/import_rime_predict.py  由 predict-cantonese.db 匯出 derived/predict.tsv（要 python3-marisa）
tests/test_core.py        單元測試（48 個）
tests/e2e_ibus.py         端對端測試（起私人 ibus-daemon，經 D-Bus 撳鍵）
build-deb.sh              砌 .deb（dpkg-deb，唔使 debhelper）
debian/                   Debian 包裝（control / changelog / copyright / postinst / postrm / rules）
```

```sh
python3 tools/build_data.py                      # 砌字庫
python3 -m unittest discover -s tests            # 單元測試
python3 tests/e2e_ibus.py                        # 端對端測試（唔會碰你個 session 嘅 IBus）
./build-deb.sh                                   # 砌 .deb
```

`debian/rules`（debhelper 版）已經寫好但未喺呢部機測試過（冇 debhelper）；`build-deb.sh` 係實際用嚟出貨嗰條路。

## 字庫來源同授權

| 部分 | 來源 | 授權 |
| --- | --- | --- |
| 速成字表 | ibus-table-chinese `quick-classic` 1.8.14-1 | GPL-3.0-only |
| 粵語詞頻、聯想詞庫、粵拼、香港字形 | rime/rime-cantonese（CanCLID） | CC-BY-4.0 |
| 書面語詞頻 | hermitdave/FrequencyWords（2018） | CC-BY-SA-4.0 |
| 繁簡轉換表 | BYVoid/OpenCC | Apache-2.0 |
| Emoji 註解 | Unicode CLDR | Unicode-3.0 |

`/usr/share/quickplus/data.db` 係以上資料合併而成嘅彙編作品，整體按 CC-BY-SA-4.0 發佈；
程式碼（`src/`、`tools/`、`tests/`、`bin/`）係 MIT。詳情見 `debian/copyright`。
