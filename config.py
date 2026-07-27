"""
config.py
─────────
從 .env 讀取所有設定，集中管理。
其他模組只需 from config import cfg 即可取用。
"""
import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

class Config:
    # 專案路徑
    BASE_DIR = Path(__file__).resolve().parent
    DATA_DIR = BASE_DIR / "data"
    RAW_DIR = DATA_DIR / "raw"
    INTERIM_DIR = DATA_DIR / "interim"
    OUTPUT_DIR = DATA_DIR / "output"
    KNOWLEDGE_DIR = DATA_DIR / "knowledge"
    
    # WNC Orion API 設定
    ORION_API_KEY = os.getenv("ORION_API_KEY")
    ORION_BASE_URL = "https://orion-model.wneweb.com.tw/v1"

    # Jira 設定（Phase 7 選用；未設定則 jira_client 僅產生 dry-run export）
    JIRA_BASE_URL = os.getenv("JIRA_BASE_URL")
    JIRA_USER_EMAIL = os.getenv("JIRA_USER_EMAIL")
    JIRA_API_TOKEN = os.getenv("JIRA_API_TOKEN")

    # 請確認此模型是否支援「視覺(Vision)」。
    VISION_MODEL = "claude-sonnet-5" 
    TEXT_MODEL = "claude-sonnet-5" 

    
    # 確保資料夾存在
    @classmethod
    def setup_dirs(cls):
        cls.RAW_DIR.mkdir(parents=True, exist_ok=True)
        cls.INTERIM_DIR.mkdir(parents=True, exist_ok=True)
        cls.OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        cls.KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)

Config.setup_dirs()