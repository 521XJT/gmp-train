# -*- coding: utf-8 -*-
"""项目全局配置：路径、端口、阈值常量。"""
import os
from pathlib import Path

BASE_DIR = Path(os.environ.get("GMP_HOME", Path(__file__).resolve().parent.parent))
DATA_DIR = BASE_DIR / "data"
UPLOAD_DIR = DATA_DIR / "uploads"
EXPORT_DIR = DATA_DIR / "exports"
REPORT_DIR = DATA_DIR / "report"
SAMPLE_DIR = BASE_DIR / "samples"
DB_PATH = Path(os.environ.get("GMP_DB_PATH", DATA_DIR / "gmp.db"))

HOST = os.environ.get("GMP_HOST", "127.0.0.1")
PORT = int(os.environ.get("GMP_PORT", "8020"))
APP_VERSION = "1.0.0"

BANK_PASS_SCORE = 85.0
QA_MIN_SCORE = 0.35
MAX_FILE_MB = 20
MAX_FILE_BYTES = MAX_FILE_MB * 1024 * 1024

EXAM_DEFAULT_PASS = 80
EXAM_DEFAULT_DURATION = 20

for _d in (DATA_DIR, UPLOAD_DIR, EXPORT_DIR, REPORT_DIR):
    _d.mkdir(parents=True, exist_ok=True)