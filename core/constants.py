# --- OPEN KITBASH PRODUCT INFO ---
VERSION = "0.0.3"
PRODUCT_NAME = "OPEN KITBASH"
PACKAGE_NAME = "OPEN KITBASH"
AUTHOR = "Iman Shirani"
DEVELOPER_TAG = "Developed by IMAN SHIRANI"

# --- LINKS ---
GITHUB_URL = "https://github.com/imanshirani/OPEN_KITBASH"
DONATION_LINK = "https://www.paypal.com/donate/?hosted_button_id=LAMNRY6DDWDC4"

# --- FILE PATHS ---

import os
from pathlib import Path

_CONTENTS = Path(__file__).resolve().parents[1]
BUNDLED_CONFIG_PATH = str(_CONTENTS / "config.json")
_local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
CUT_LOG_PATH = _local / "MYARTSBOX" / "Open Kitbash" / "cut.log"
if _CONTENTS.name.casefold() == "contents" and _CONTENTS.parent.suffix.casefold() == ".bundle":
    CONFIG_PATH = str(_local / "MYARTSBOX" / "Open Kitbash" / "config.json")
else:
    CONFIG_PATH = BUNDLED_CONFIG_PATH

# --- UI STYLES ---
LOGGER_INFO_COLOR = "#00FF00"  
LOGGER_WARN_COLOR = "#FFA500"  
LOGGER_ERROR_COLOR = "#FF0000" 
