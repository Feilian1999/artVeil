# ArtVeil

為我的創作加上一層「面紗」：發佈前跑一次，作品就帶著禁止 AI 訓練的聲明與可驗證的簽章，並可選擇用 Glaze 干擾 AI 模仿畫風。

> ⚠️ 沒有任何技術能保證作品不被 AI 訓練。ArtVeil 的目標是**表明立場、留下證據、提高盜用成本**。詳見 [docs/research.md](docs/research.md)。

## 做了什麼

| 步驟 | 工具 | 作用 |
|---|---|---|
| 1. 清除 metadata | Pillow | 移除 EXIF（相機、GPS 等），套用方向後只保留像素、色彩描述檔、DPI；可設定保留繪圖軟體標記與 Photoshop 解析度資訊 |
| 2. Glaze 干擾（選用） | [Glaze](https://glaze.cs.uchicago.edu) | 干擾 AI 模仿畫風；ArtVeil 自動開啟 Glaze App 並自動匯入結果 |
| 3. 版權聲明 | EXIF + XMP/IPTC | 作者、版權、PLUS `DataMining` 禁止、`noai, noimageai` |
| 4. C2PA 簽章 | [c2pa-python](https://github.com/contentauth/c2pa-python) | CAWG 禁止 AI 訓練／推論／資料探勘聲明，簽章後任何修改都會被偵測；附 DigiCert 可信時間戳 |

預設輸出 **PNG**（無損）。JPEG / WebP 一定要重新壓縮，需要時再到設定改格式與品質（預設 95）。

每張作品的雜湊與處理時間都記在 `~/.artveil/ledger.jsonl`。

## 安裝

需要 [uv](https://docs.astral.sh/uv/)。

```bash
uv sync
uv run artveil init --name "你的名字"
```

也可以跳過 `init`，直接執行 `uv run artveil ui` 在設定頁完成。`init` 會建立：
- `~/.artveil/config.toml`：設定檔（版權文字、輸出格式、Glaze 資料夾等）
- `~/.artveil/keys/`：C2PA 簽章用的本機 CA 與私鑰——**請備份，且不要外流**

## 使用

### 網頁介面

```bash
uv run artveil ui
```

會自動開啟瀏覽器（只在本機 127.0.0.1 執行）：
- **設定**：作者、版權、作品集網址、輸出資料夾（可用 macOS 選擇視窗挑選）、格式與品質、時間戳服務、Glaze、各項保留選項。第一次儲存時會自動建立簽章憑證。
- **上傳處理**：拖曳或選擇圖片，顯示上傳與處理進度；完成後可直接在 Finder 中顯示結果。同名檔案會自動改名（`-1`、`-2`），不會覆蓋。

### 命令列

```bash
# 保護單張或整個資料夾，輸出到設定的資料夾（或用 -o 指定）
uv run artveil protect ~/Art/2026
uv run artveil protect ~/Art/2026 -o ~/Art/published

# 本次改用其他格式（預設 PNG；same 為維持原格式）
uv run artveil protect new.png --format jpeg

# 檢查任何一張圖：C2PA 聲明與簽章是否有效、簽署時間是否有時間戳證明、對應的作品紀錄
uv run artveil verify suspicious.jpg
```

原檔不會被修改。已經處理過的輸出檔會被自動略過，避免重複處理。

## Glaze

Glaze 是芝加哥大學的免費 App（非開源），沒有命令列，授權條款也禁止與其他軟體結合，所以 ArtVeil 只會「開啟」你安裝的 Glaze，由你在 Glaze 裡按下執行。其餘步驟全自動：

1. 上傳作品 → ArtVeil 清除 metadata，存成 PNG 到 **待處理資料夾**，並自動開啟 Glaze
2. 在 Glaze 中選取待處理資料夾的圖，輸出位置設為 **Glaze 完成資料夾**，按 Run
3. ArtVeil（網頁介面開著時）偵測到完成的檔案，自動寫入聲明、C2PA 簽章，放到輸出資料夾，並清掉中間檔。匯入失敗的檔案不會一直自動重試，可按「立即匯入」手動重試

順序依照 Glaze 官方建議：縮圖、轉檔都在 Glaze 之前；Glaze 之後只做格式轉換與壓縮，不再改動像素。

命令列：
```bash
uv run artveil protect new.png        # 準備（Glaze 開啟時）
uv run artveil glaze-status           # 查看等待 Glaze 的作品
uv run artveil glaze-import           # 匯入 Glaze 結果
uv run artveil protect new.png --no-glaze   # 本次不用 Glaze，一次完成
```

## 限制

- 簽章憑證是本機自簽 CA，公開驗證工具（如 contentcredentials.org）會顯示「簽署者不受信任」，但簽章本身有效。想被公開信任需向 C2PA 認可的 CA 購買憑證，替換 `~/.artveil/keys/signer.*` 即可。
- 社群平台多半會清掉 metadata 與 C2PA。要證明作品是你畫的，請保留 CSP 原始檔（圖層、繪製過程）與簽章後的原檔；簽章附有 DigiCert 時間戳，簽署時間由第三方證明。
- 不加隱形浮水印：它只能追蹤、不能證明作者（ID 可被任何人移除或改寫），且會在 Glaze 之後改動像素，與 Glaze 官方建議衝突。
- C2PA／XMP 聲明全靠 AI 公司自願遵守，主要價值在於法律證據。
- 預設使用 DigiCert 時間戳（`tsa_url`），證明作品在簽署時已存在；只會送出簽章的雜湊值，不含圖片。清空 `tsa_url` 即可關閉。離線或服務中斷時會改用不含時間戳的簽章並顯示警告，不會讓處理失敗。
- 作品集網址寫在 XMP（`xmpRights:WebStatement`）與 C2PA 作者資料中，跟其他 metadata 一樣會被社群平台清掉。

## 開發

```bash
uv run pytest                    # 含一個需要連網的時間戳測試
uv run pytest -m "not network"   # 離線執行
```
