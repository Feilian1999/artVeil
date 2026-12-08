# 現有方案調查（2026-12-08）

結論先講：**沒有任何技術能保證作品不被 AI 拿去訓練。** 干擾類工具（Glaze / Nightshade / Mist）都已被學術界證明可以洗掉；聲明＋浮水印類工具擋不住訓練，但成熟穩定，能證明作品歸屬、留下法律證據。

ArtVeil 的定位：**不自己研發演算法，只把成熟工具串成可批次執行的流程**，個別環節有更好的工具時直接替換。

---

## 1. 干擾類（防畫風模仿 / 下毒）

| 工具 | 開源 | 狀態 | 效果與問題 |
|---|---|---|---|
| Glaze（UChicago） | 否，免費軟體 | 2.2（2026-04） | 防畫風模仿。被 robust-style-mimicry、LightShed、DIRP 等研究繞過；官方 2.1 起宣稱補強 |
| Nightshade（UChicago） | 研究碼 [nightshade-release](https://github.com/Shawn-Shan/nightshade-release)（GPL-3.0，2024 後未更新） | 1.1（2026-04，僅修 bug） | 下毒。研究碼需 500+ 同概念圖文對，不適合保護單張作品。LightShed 偵測率 99.98% |
| [Mist v2](https://github.com/psyker-team/mist-v2) | ✅ Apache-2.0，⭐676 | 2025-05 後未更新 | 唯一可程式化批次的成熟開源選項。ETH 研究指出擾動肉眼可見，且可被 Noisy Upscaling 去除 |
| [Anti-DreamBooth](https://github.com/VinAIResearch/Anti-DreamBooth) | ✅ AGPL-3.0，⭐330 | 研究碼 | 偏人像；被 CAT、StyleGuard 等打穿 |
| [MetaCloak](https://github.com/liuyixin-louis/MetaCloak) / [CAAT](https://github.com/CO2-cityao/CAAT) | ✅ 研究碼 | 停更 | 被 CAT、DiffShortcut、DIRP 破解 |
| [PhotoGuard](https://github.com/MadryLab/photoguard) | ✅ MIT | 2023 停更 | 防 AI 改圖而非防訓練，易被淨化 |
| 2026 新小專案（mistcoat、PhotoShield、Shroud、Hope-AD 等） | 多為 MIT | ⭐0–28 | 多為 Mist 包裝或基礎 FGSM/PGD，無效果驗證；Hope-AD 只提供來路不明的安裝檔，不建議 |

### 破解／評估工具（可用來實測保護是否有效）
- [ethz-spylab/robust-style-mimicry](https://github.com/ethz-spylab/robust-style-mimicry)（ICLR 2025）：Noisy Upscaling 等低成本方法讓保護失效
- [senp98/CAT](https://github.com/senp98/CAT)（ICML 2025）、[DiffShortcut](https://github.com/liuyixin-louis/DiffShortcut)、[GrIDPure](https://github.com/ZhengyueZhao/GrIDPure)（CVPR 2024）、[De-AntiFake](https://github.com/cyberrrange/De-AntiFake)
- LightShed（USENIX Security 2025）、DIRP（ICML 2026）
- [vkeilo/DiffAdvPerturbationBench](https://github.com/vkeilo/DiffAdvPerturbationBench)：統一基準，選干擾方案時可用它實測

## 2. 聲明類（禁止訓練的機器可讀標記）

- **C2PA + CAWG Training and Data Mining assertion**：IPTC 建議的標準做法，簽章後可驗證。工具：[c2pa-rs / c2patool](https://github.com/contentauth/c2pa-rs)、c2pa-python（持續維護）
- **IPTC / XMP 版權欄位**：`plus:DataMining` 可設為 prohibited
- **noai / noimageai**：非正式但被部分平台採用（Cara 會自動加）
- **TDMRep**：網站層級聲明（若日後有自己的作品網站）
- **Spawning Do Not Train Registry**：登記作品

限制：全靠對方自願遵守，metadata 可被清除。價值在於法律證據與明確表態。

## 3. 隱形浮水印（追溯來源）

| 工具 | ⭐ | 備註 |
|---|---|---|
| [adobe/trustmark](https://github.com/adobe/trustmark) | 200 | 2026-11 仍更新，設計上與 C2PA 搭配（metadata 被清掉時可找回 manifest） |
| [facebookresearch/watermark-anything](https://github.com/facebookresearch/watermark-anything) | 1133 | 耐裁切、局部修改 |
| [ShieldMnt/invisible-watermark](https://github.com/ShieldMnt/invisible-watermark) | 1994 | 輕量，抗攻擊弱 |

注意：[noai-watermark](https://github.com/mertizci/noai-watermark) 等工具可移除隱形浮水印，因此浮水印需搭配 C2PA 簽章，不可單獨依賴。

## 4. 採用方案

1. 清除原始 metadata（保留 DPI、色彩描述檔、繪圖軟體標記等非隱私資訊）
2. （選用）Glaze —— 必須是最後一個改動像素的步驟（Glaze 官方建議）
3. 寫入 XMP/IPTC 版權與禁止訓練聲明
4. C2PA 簽章（含 CAWG 禁止訓練 assertion）——必須最後做，因為簽章綁定檔案內容

### 為什麼不加隱形浮水印（2026-12-08）

曾經實作 TrustMark，實測可撐過 JPEG 壓縮與縮圖，但最後移除：
- 不能證明作者：ID 沒有密碼學綁定，任何人都能用 TrustMark 官方附的移除模型洗掉，或寫入自己的 ID；對照紀錄也只是本機自己寫的檔案
- 與 Glaze 衝突：Glaze 官方要求它是最後一個改動像素的步驟；浮水印若被 Glaze 破壞，補回就得在 Glaze 之後改像素
- 成本：PNG 變大（實測 929 KB → 1.6 MB）、需要 PyTorch（環境多約 700 MB）
- 證明作者更好的方式：CSP 原始檔與繪製過程、平台上最早的發佈時間、C2PA 簽章原檔＋可信時間戳

### 為什麼從 Mist 改成 Glaze（2026-12-08）

實測 Mist v2 在 Apple Silicon Mac 上不可行：
- 程式寫死「非 CUDA 即 CPU」，無法用 Mac GPU；上游 CPU 模式還有判斷寫反的 bug（會呼叫 `.cuda()`）
- 關閉 prior preservation 仍需參考圖，第一次要用 SD 1.5 在 CPU 產生 50 張；測試 10 分鐘連第一張都沒完成
- 專案自 2024-11 後未更新

Glaze 2.1 有原生 Apple Silicon 版本（使用 Mac GPU），仍在維護。限制：
- 免費但非開源，沒有命令列或 API
- 授權（EULA）禁止「permit the whole or any part of the Software to be combined with or become incorporated in any other software」，因此 ArtVeil 只開啟 Glaze App、監看其輸出資料夾，不包裝、不修改 Glaze
- 官方建議輸入 PNG；縮圖、轉檔、浮水印要在 Glaze 之前；Glaze 之後可任意轉檔壓縮；不要重複 Glaze 同一張圖

### 2025–2026 新研究（尚無可用工具）
- StyleGuard、StyleProtect（2025）宣稱較能抵抗淨化，未見程式碼
- [Off-The-Shelf Image-to-Image Models Are All You Need To Defeat Image Protection Schemes（arXiv 2602.22197）](https://arxiv.org/abs/2602.22197)：現成 img2img 模型（FLUX 效果最好）即可洗掉保護
- [How Well Is My Artwork Protected?（arXiv 2611.22486）](https://arxiv.org/abs/2611.22486)：針對 FLUX 等 DiT 架構的保護是否有效仍不明

## 參考資料
- [LightShed — USENIX Security 2025](https://www.usenix.org/conference/usenixsecurity25/presentation/foerster)
- [Adversarial Perturbations Cannot Reliably Protect Artists (arXiv 2406.12027)](https://arxiv.org/abs/2406.12027)
- [CAT (arXiv 2502.07225)](https://arxiv.org/abs/2502.07225)
- [Glaze 2.1 update](https://glaze.cs.uchicago.edu/update21.html)
- [IPTC Generative AI Opt-Out Best Practices](https://iptc.org/wp-content/uploads/2025/05/IPTC-Generative-AI-Opt-Out-Best-Practices.pdf)
- [Evaluating Adversarial Protections for Diffusion Personalization (arXiv 2507.03953)](https://arxiv.org/abs/2507.03953)
