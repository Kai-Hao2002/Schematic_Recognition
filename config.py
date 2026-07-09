"""
config.py
─────────
從 .env 讀取所有設定，集中管理。
其他模組只需 from config import cfg 即可取用。
"""

import os
import sys
from dataclasses import dataclass
from pathlib import Path

# 自動載入 .env（不依賴 python-dotenv，純標準庫）
def _load_env(env_path: str = ".env"):
    env_file = Path(env_path)
    if not env_file.exists():
        print(f"[config] 找不到 {env_path}，請複製 .env.example 並填入 API Key")
        return
    with open(env_file, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                key, _, val = line.partition("=")
                os.environ.setdefault(key.strip(), val.strip())

_load_env()


@dataclass
class Config:
    # API Keys & URL
    openai_api_key:     str = os.getenv("OPENAI_API_KEY", "")
    openai_base_url:    str = os.getenv("OPENAI_BASE_URL", "https://orion-model.wneweb.com.tw/v1")
    anthropic_api_key:  str = os.getenv("ANTHROPIC_API_KEY", "")

    # 執行參數
    pdf_path:    str = os.getenv("PDF_PATH",    "I.MX_PMIC.pdf")
    pdf_page:    int = int(os.getenv("PDF_PAGE", "0"))
    pdf_dpi:     int = int(os.getenv("PDF_DPI",  "200"))
    output_path: str = os.getenv("OUTPUT_PATH", "output/netlist_output.json")

    # LLM 設定
    llm_provider:    str = os.getenv("LLM_PROVIDER",    "openai")
    # 將預設 model 改為你們內部可用的，例如 gpt-nano 或 gpt-4o（請確認可用模型名稱）
    llm_model:       str = os.getenv("LLM_MODEL",       "gpt-4o") 
    llm_max_tokens:  int = int(os.getenv("LLM_MAX_TOKENS", "4096"))
    llm_temperature: float = float(os.getenv("LLM_TEMPERATURE", "0"))

    def validate(self):
        """啟動時檢查必要設定是否齊全"""
        errors = []
        if self.llm_provider == "openai" and not self.openai_api_key:
            errors.append("OPENAI_API_KEY 未設定，請檢查 .env")
        if self.llm_provider == "anthropic" and not self.anthropic_api_key:
            errors.append("ANTHROPIC_API_KEY 未設定，請檢查 .env")
        if errors:
            for e in errors:
                print(f"[config] ✗ {e}")
            sys.exit(1)
        print(f"[config] ✓ 設定載入完成 | PDF: {self.pdf_path} | LLM: {self.llm_provider}/{self.llm_model}")

cfg = Config()