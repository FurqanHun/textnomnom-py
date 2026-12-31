import os

# Virtual environment used by the launcher subprocess.
VENV_PATH = None

# Geckodriver path for Firefox scraping, or None to use PATH.
GECKO_DRIVER_PATH = None

# Chromedriver path for Chrome/Chromium scraping, or None to use PATH.
CHROME_DRIVER_PATH = None

# Chromium-based browser binary, or None for system defaults.
CHROMIUM_BASED_BROWSER_PATH = None

# Firefox-based browser binary, or None for system defaults.
FIREFOX_BASED_BROWSER_PATH = None

# Directory for log files.
LOG_DIRECTORY = "logs"

# File-based logging; stdout is skipped unless --debug is set.
LOGS = False

# Output directory for scraped files, or None for Downloads.
SCRAPED_FILES_DIR = None

# OCR worker threads; leave one core free to keep the system responsive.
MAX_OCR_WORKERS = max(1, (os.cpu_count() or 4) - 1)
