# XClient Architecture Standard

本文件定義 xclient 的模組規則：每個模組負責什麼、可以 import 什麼、新行為
放在哪裡。它描述 `src/xclient/` 目前的樣子，適用於所有開發人員與 AI agent，
並搭配 xclient Python 規範 [`python-style.md`](python-style.md) 使用。

xclient 是單一命令的測試用 CLI：以官方 OpenAI Python SDK 對 xFarms API
Gateway 送出一次 chat completion。程式碼刻意維持三個模組，不預先分出
domain、application、adapters 層；當第二個子命令或第二種傳輸方式出現時，
再依本文的依賴方向抽出新模組，並把它登記到下方的表格。

## 核心目標

- stdout 只放 assistant 內容；log、debug 行與錯誤訊息一律寫到 stderr。
- exit code 穩定且可測試（見「CLI 契約」）。
- 憑證（`XF_API_KEY`、`XF_OBS_TRACING_AUTH_TOKEN`）不出現在 stdout、stderr、
  log、span attribute 或 `--debug` 輸出。
- 不自行組 HTTP request、不解析 raw response body、不重做 OpenAI protocol。
  SDK 是相容性邊界，provider 的 API contract 是行為依據（`AGENTS.md` 的
  API Consumption）。
- 測試不需要網路、collector、真實 token 或 `os.environ`。

## 模組與責任

| 模組 | 負責 | 不負責 |
| --- | --- | --- |
| `xclient/cli.py` | argparse parser；`resolve_chat_options` 把旗標與 `XF_BASE_URL`、`XF_API_KEY`、`XF_MODEL` 合成 `ChatOptions`；`run_chat` 串起 observability、client span、SDK 呼叫與輸出；`_classify_sdk_error` 與 exit code 對應。 | 直接 import `openai`；解讀 response body 或 HTTP status。 |
| `xclient/openai_client.py` | 唯一 import `openai` 的模組（函式內延遲 import）：建 client、送 chat completion、判斷例外是否來自 SDK。 | 讀環境變數、寫 stdout/stderr、知道 CLI 旗標或 observability。 |
| `xclient/observability/config.py` | 把 `XF_OBS_*` 環境變數驗證成 `EffectiveObservabilityConfig`；只用標準函式庫。 | 建 logger 或 tracer。 |
| `xclient/observability/logging.py` | structlog JSON/text logger，寫到呼叫者指定的 stream，附 resource 欄位與 trace id。 | 知道 CLI、SDK 或 Gateway。 |
| `xclient/observability/tracing.py` | OpenTelemetry provider、sampler、OTLP exporter（延遲 import）與 `TracerHandle.shutdown`。 | 建 span；span 由 `cli.run_chat` 在 SDK 呼叫外圍建立。 |
| `xclient/__main__.py`、`xclient/__init__.py` | `python -m xclient` 入口與版本字串。 | 任何邏輯。 |

## Dependency Rule

Source code dependencies 只能沿下圖方向流動：

```mermaid
flowchart TB
    cli["xclient.cli"]
    client["xclient.openai_client"]
    obs["xclient.observability"]
    log["observability.logging"]
    tracing["observability.tracing"]
    config["observability.config"]

    cli --> client
    cli --> obs
    obs --> log
    obs --> tracing
    obs --> config
    log --> config
    tracing --> config
```

- `cli` 可 import `openai_client`、`observability` 與 OpenTelemetry API
  （`SpanKind`、`Status`、`inject`）。
- `openai_client` 的 module 層級只 import 標準函式庫；`openai` 在函式內延遲
  import，所以 `--help`、參數錯誤與單元測試不需要載入 SDK。
- `observability.config` 只 import 標準函式庫；`logging` 與 `tracing` 只
  import `config` 與各自的第三方套件；OTLP exporter 在 `_build_exporter`
  內延遲 import，tracing 關閉時不會載入。
- 除了入口 `__main__.py`，沒有模組 import `cli`；`openai_client` 與
  `observability` 互不 import。
- 跨模組只傳 `ChatOptions`、`EffectiveObservabilityConfig`、`TracerHandle`
  這類 dataclass、primitive value，或 SDK 回傳的 completion 物件。SDK 物件只
  在 `cli` 以 `getattr` 讀 `choices`、`message`、`delta`、`content`，不再往
  其他模組傳。

## 新行為放哪裡

- 新的 `chat` 旗標或環境變數：`cli.build_parser` 加旗標，
  `resolve_chat_options` 與 `ChatOptions` 加欄位，README 的 Configure 表與
  `tests/test_cli.py` 的解析測試同步更新。環境變數沿用 `XF_` 前綴。
- 對 Gateway 的新請求行為（參數、streaming、header）：`openai_client.py`，
  透過 SDK 的參數完成；`cli.run_chat` 只傳值。
- 新的錯誤處理：先在 `cli._classify_sdk_error` 對應到既有 `error_type`
  詞彙，再更新「CLI 契約」與測試。SDK 例外以 class 名稱分類，不解析 HTTP
  status 或 response body。
- 新的 log 欄位或 tracing 選項：`observability/config.py` 加 `XF_OBS_*`
  變數與驗證，`logging.py` 或 `tracing.py` 消費它，README 的 Tracing 表與
  `tests/test_observability_*.py` 同步更新。
- 第二個子命令：在 `cli.py` 新增 `_handle_<command>` 與 `run_<command>`。
  當 `cli.py` 出現不需要 argparse 或輸出串流就能測試的流程，把它抽成獨立
  模組，並在「模組與責任」與「Dependency Rule」登記。

## CLI 契約

| exit code | 來源 | 輸出 |
| --- | --- | --- |
| `0` | SDK 呼叫完成 | assistant 內容在 stdout，結尾換行。 |
| `1` | SDK 例外，或 `openai` 未安裝 | stderr：`OpenAI SDK error (<Type>): <message>`；`--debug` 時改印 `debug: sdk_exception_type=` 與 `debug: sdk_exception_message=`。 |
| `2` | 缺少 `--base-url`、`--api-key`、`--model`（含環境變數 fallback），或 `XF_OBS_*` 值無效 | argparse usage 錯誤，或 `observability config error: ...`。 |
| `130` | 請求期間收到 Ctrl-C | log `error_type=client.request_cancelled`。 |
| traceback | 非 SDK 例外 | 重新 raise，讓程式錯誤浮現，不偽裝成 SDK 錯誤。 |

每次請求帶 `X-Request-ID`（UUID4）與 W3C `traceparent` header。log 以 JSON
寫到 stderr，`error_type` 使用固定詞彙：`auth.invalid_token`、
`routing.endpoint_not_found`、`worker.llm_server_unreachable`、
`routing.worker_not_available`、`internal.unexpected`、
`client.request_cancelled`。改動這些值會影響 dashboard 的查詢，必須同步
更新測試與本表。

## 測試要求

- `tests/test_cli.py`：參數解析、環境變數 fallback、`run_chat` 的
  stdout/stderr/exit code 與錯誤分類。以 `mock.patch.object(cli.openai_client, ...)`
  取代 SDK 呼叫，`env` 傳 dict，不碰 `os.environ`、網路或 collector。
- `tests/test_openai_client.py`：SDK client 的建構參數，patch
  `_load_openai_client_class`。
- `tests/test_observability_*.py`：環境變數驗證、log 欄位、tracer handle。
- 若某段邏輯必須連網或讀真實憑證才能測，先調整模組邊界，不跳過測試。

## 禁止事項

- 在 `cli.py` 或 `observability/` 直接 import `openai`；在
  `openai_client.py` 讀環境變數或寫 stdout/stderr。
- 用 httpx 或 requests 自行送請求、解析 raw response dict，或依 HTTP status
  分類錯誤。
- 把憑證寫進 log、span attribute、debug 行或錯誤訊息。
- 把 log 或 debug 輸出寫到 stdout。
- 新增 `common.py`、`utils/` 之類沒有責任邊界的模組。

## Agent 執行規則

- 修改前先在「模組與責任」找到目標模組；找不到時，先在本文新增一列再寫
  程式。
- 新增 import 時對照「Dependency Rule」；第三方 SDK 與 exporter 維持延遲
  import。
- 改到旗標、環境變數、exit code、輸出格式或 `error_type` 詞彙時，同步更新
  README、「CLI 契約」與測試。
- 遵守 [`python-style.md`](python-style.md) 的 docstring、typing、exception
  與 CLI 規範。
