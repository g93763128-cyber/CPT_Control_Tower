"""Rotating structured-enough application logging without logging credentials."""
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
from app.core.config import settings


def configure_logging() -> logging.Logger:
    settings.log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger("jsw_prpo")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(threadName)s %(message)s")
        file_handler = RotatingFileHandler(settings.log_dir / "dashboard.log", maxBytes=8_000_000, backupCount=8, encoding="utf-8")
        file_handler.setFormatter(formatter)
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
        logger.addHandler(stream_handler)
    return logger

logger = configure_logging()
