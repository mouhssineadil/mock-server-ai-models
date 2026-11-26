"""
This software has been developed by Mediakind.

Copyright (c) 2026 Mediakind.

COPYRIGHT:
    This file is the property of Mediakind.
    It cannot be copied, used, or modified without obtaining
    an authorization from the authors or a mandated
    member of Mediakind.
    If such an authorization is provided, any modified version or
    copy of the software must contain this header.

 WARRANTIES:
    This software is made available by the authors in the hope
    that it will be useful, but without any warranty.
    Mediakind.com is not liable for any consequence related to the
    use of the provided software.

High-performance mock server for MK-Brain providers,
simulating Lingopal, Camb.AI and Azure dubbing APIs for testing and development.
"""

import logging
import logging.config
import os
from contextlib import asynccontextmanager

import uvicorn
import yaml
from fastapi import FastAPI
from starlette.exceptions import HTTPException as StarletteHTTPException

import admin
import azure_dubbing
import cambai
import lingopal
import scenarios
from auth import bootstrap_default_user, router as auth_router
from config import settings
from storage.blob_utils import blob_manager

logger = logging.getLogger(__name__)


class ColorFormatter(logging.Formatter):
    """Formatter that applies ANSI colors based on log level and logger name."""

    LEVEL_COLORS = {
        logging.DEBUG: "\033[36m",       # Cyan
        logging.INFO: "\033[32m",        # Green
        logging.WARNING: "\033[33m",     # Yellow
        logging.ERROR: "\033[31m",       # Red
        logging.CRITICAL: "\033[1;31m",  # Bold red
    }
    RESET = "\033[0m"
    DIM = "\033[2m"
    UVICORN_COLOR = "\033[35m"  # Magenta for uvicorn loggers
    APP_COLOR = "\033[34m"      # Blue for app loggers

    def format(self, record: logging.LogRecord) -> str:
        level_color = self.LEVEL_COLORS.get(record.levelno, "")
        name_color = self.UVICORN_COLOR if record.name.startswith("uvicorn") else self.APP_COLOR

        saved_levelname = record.levelname
        saved_name = record.name
        saved_msg = record.msg

        record.levelname = f"{level_color}{saved_levelname:<8}{self.RESET}"
        record.name = f"{name_color}{saved_name}{self.RESET}"

        # Dim the full line for DEBUG, color the full line for WARNING+
        if record.levelno <= logging.DEBUG:
            record.msg = f"{self.DIM}{saved_msg}{self.RESET}"
        elif record.levelno >= logging.WARNING:
            record.msg = f"{level_color}{saved_msg}{self.RESET}"

        result = super().format(record)

        record.levelname = saved_levelname
        record.name = saved_name
        record.msg = saved_msg
        return result


def _apply_color_formatter():
    """Replace the formatter on all console (non-file) handlers with ColorFormatter."""
    fmt = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
    color_fmt = ColorFormatter(fmt)

    def _patch_handlers(lg: logging.Logger):
        for h in lg.handlers:
            if isinstance(h, logging.StreamHandler) and not isinstance(h, logging.FileHandler):
                h.setFormatter(color_fmt)

    _patch_handlers(logging.root)
    for name in logging.root.manager.loggerDict:
        _patch_handlers(logging.getLogger(name))


def setup_logging():
    """Load logging configuration from YAML file and apply colored console output."""
    config_path = os.path.join(
        os.path.dirname(__file__), "logging.yaml"
    )
    if os.path.exists(config_path):
        with open(config_path, "r") as f:
            logging.config.dictConfig(yaml.safe_load(f))
    else:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        )
    _apply_color_formatter()


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    logger.info("Starting Mock Provider API Server on port %s", settings.port)
    logger.info("API docs: http://%s:%s/docs", settings.host, settings.port)
    if settings.auth_enabled:
        await bootstrap_default_user()
    else:
        logger.warning("API key authentication is DISABLED")
    yield
    logger.info("Shutting down Mock Provider API Server")
    await blob_manager.close()


app = FastAPI(title="Mock Provider API Server", version="2.0.0", lifespan=lifespan)
app.include_router(auth_router)
app.include_router(lingopal.router)
app.include_router(cambai.router)
app.include_router(azure_dubbing.router)
app.include_router(admin.router)
app.include_router(scenarios.router)
app.add_exception_handler(
    StarletteHTTPException, azure_dubbing.azure_http_exception_handler
)


if __name__ == "__main__":
    setup_logging()
    uvicorn.run(
        "main:app",
        host=settings.host,
        port=settings.port,
        reload=settings.reload,
        log_level=settings.log_level,
        log_config=None,
    )
