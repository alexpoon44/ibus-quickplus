# data/upstream — 上游字庫

`tools/build_data.py` 會讀呢個目錄入面嘅檔案，砌成 `build/data.db`。
呢度只放「直接用嚟砌字庫」嘅檔案同佢哋嘅授權；多餘嘅一律唔擺。

| 目錄／檔案 | 來源 | 授權 | 用途 |
| --- | --- | --- | --- |
| `ibus-table-chinese/quick-classic.db` | Debian 套件 `ibus-table-quick-classic_1.8.14-1_all.deb` 嘅 `/usr/share/ibus-table/tables/quick-classic.db`（上游 [mike-fabian/ibus-table-chinese](https://github.com/mike-fabian/ibus-table-chinese)） | GPL-3.0-only（見 `copyright`） | 速成字表（17,642 條單字） |
| `rime-cantonese/essay-cantonese.txt` | [rime/rime-cantonese](https://github.com/rime/rime-cantonese) `main` | CC-BY-4.0 | 粵語詞頻（226,318 個詞） |
| `rime-cantonese/derived/predict.tsv` | 由 `predict-cantonese.db` 用 `tools/import_rime_predict.py` 匯出 | CC-BY-4.0 | 聯想詞庫（62,675 個上文、265,464 對） |
| `rime-cantonese/predict-cantonese.db` | 同上 | CC-BY-4.0 | `derived/predict.tsv` 嘅原始檔（重新匯出先要用） |
| `rime-cantonese/jyut6ping3.chars.dict.yaml` | 同上 | CC-BY-4.0 | 單字粵拼（Emoji 粵拼關鍵字） |
| `rime-cantonese/opencc/HKVariantsFull.txt` | 同上 | CC-BY-4.0 | 香港字形 |
| `frequency-words/zh_tw_50k.txt`、`en_50k.txt` | [hermitdave/FrequencyWords](https://github.com/hermitdave/FrequencyWords) `content/2018` | CC-BY-SA-4.0（`LICENSE-CC-BY-SA-4.0.txt`；repo 嘅 `LICENSE` 係 code 嘅 MIT） | 書面語詞頻、英文詞頻 |
| `opencc/TSCharacters.txt`、`TSPhrases.txt` | [BYVoid/OpenCC](https://github.com/BYVoid/OpenCC) `data/dictionary` | Apache-2.0 | 繁 → 簡 |
| `opencc/HKPhrases.txt`、`HKVariantsPhrases.txt` | 同上 | Apache-2.0 | 香港詞語 |
| `cldr/zh_Hant_HK*.xml`、`en*.xml` | [unicode-org/cldr](https://github.com/unicode-org/cldr) `common/annotations` 同 `annotationsDerived` | Unicode-3.0 | Emoji 關鍵字 |

## 重新下載

```sh
python3 - <<'EOF'
import os, urllib.request
UA = {"User-Agent": "quickplus-build/1.0"}
def dl(url, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=120) as r, open(path, "wb") as f:
        f.write(r.read())
R = "https://raw.githubusercontent.com/rime/rime-cantonese/main/"
for name in ("essay-cantonese.txt", "jyut6ping3.chars.dict.yaml", "predict-cantonese.db",
             "opencc/HKVariantsFull.txt", "LICENSE"):
    dl(R + name, "data/upstream/rime-cantonese/" + name)
F = "https://raw.githubusercontent.com/hermitdave/FrequencyWords/master/"
for lang in ("zh_tw", "en"):
    dl(f"{F}content/2018/{lang}/{lang}_50k.txt", f"data/upstream/frequency-words/{lang}_50k.txt")
O = "https://raw.githubusercontent.com/BYVoid/OpenCC/master/data/dictionary/"
for name in ("TSCharacters.txt", "TSPhrases.txt", "HKPhrases.txt", "HKVariantsPhrases.txt"):
    dl(O + name, "data/upstream/opencc/" + name)
C = "https://raw.githubusercontent.com/unicode-org/cldr/main/common/"
for name in ("annotations/zh_Hant_HK.xml", "annotations/en.xml",
             "annotationsDerived/zh_Hant_HK.xml", "annotationsDerived/en.xml"):
    base = os.path.basename(name)
    if "annotationsDerived" in name:
        base = base.replace(".xml", ".derived.xml")
    dl(C + name, "data/upstream/cldr/" + base)
EOF
# quick-classic.db：dpkg-deb -x ibus-table-quick-classic_1.8.14-1_all.deb 之後複製
#   usr/share/ibus-table/tables/quick-classic.db → data/upstream/ibus-table-chinese/
```

## 重新匯出 predict.tsv

`predict-cantonese.db` 嘅字串表係 MARISA trie image，要 Debian 套件 `python3-marisa` + `libmarisa0`
（唔使 root，解開 .deb 擺喺暫存目錄就得）：

```sh
PYTHONPATH=<python3-marisa>/usr/lib/python3/dist-packages \
LD_LIBRARY_PATH=<libmarisa0>/usr/lib/x86_64-linux-gnu \
python3 tools/import_rime_predict.py \
    data/upstream/rime-cantonese/predict-cantonese.db \
    data/upstream/rime-cantonese/derived/predict.tsv
```
