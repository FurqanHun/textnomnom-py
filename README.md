# TextNomNom v2.0

[![Version](https://img.shields.io/badge/version-2.2.0-blue.svg)](https://github.com/FurqanHun/textnomnom-py)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**TextNomNom** extracts text from PDFs, PowerPoint files, and images on Linux, macOS, and Windows. It runs from a CLI or an interactive menu, and the launcher creates a local virtual environment with the Python dependencies on first run.

---

## Table of Contents
* [Features](#features)
* [Installation & Setup](#installation--setup)
* [External Dependencies](#external-dependencies-manual-install)
* [Usage](#usage)
  * [Interactive Mode](#interactive-mode)
  * [Command-Line Mode](#command-line-cli-mode)
* [Configuration](#configuration)
* [CLI Options](#cli-options)
* [License](#license)
---

### Features

* **Launcher setup:** `./textnomnom` creates a virtual environment and installs the Python packages on first run.
* **Two modes:**
    * **Interactive menu:** run without arguments for a step-by-step menu.
    * **CLI:** pass arguments for scripting and automation.
* **File formats:** extracts text from PDFs, `.pptx`, `.ppt`, and common image formats (JPG, PNG, etc.).
* **PDF image extraction:** extracts embedded image objects without rendering pages, keeping original formats where possible.
* **PDF page rendering:** renders full PDF pages to PNG/JPEG at a configurable DPI (default: 150).
* **Progress bar:** `tqdm` progress during directory processing, updated per page or slide.
* **Web scraping:** saves a URL's text content as Markdown.
* **Conversion:** converts `.ppt` and `.pptx` to PDF, including whole directories.
* **OCR:** reads text from images in PDFs and PowerPoint slides with Tesseract.
* **Configuration:** `./textnomnom --config` opens the config file for driver paths and other settings.

---

### Installation & Setup

Getting started is designed to be as simple as possible.

1.  **Clone the Repository:**
    ```bash
    git clone https://github.com/FurqanHun/textnomnom-py.git
    cd textnomnom-py
    ```

2.  **(For Linux/macOS)** Make the launcher executable:
    ```bash
    chmod +x textnomnom
    ```

3.  **Run it!**
    ```bash
    ./textnomnom
    ```
    The first time you run the script, it will automatically create its virtual environment and install all necessary Python libraries. Subsequent runs will be instant. You can run it with `--config` to modify the PATHS. `--config` or `--version` both run in stage 1, before the launcher checks/sets up the virtual environment.

---

### External Dependencies (Manual Install)

For certain features, you still need to install system-level tools. The script may run without them, but the features might be limited.

* **For OCR (`--ocr`, `--ocr-mix`):** You need **Tesseract**.
    * **Fedora/CentOS:** `sudo dnf install tesseract`
    * **Debian/Ubuntu:** `sudo apt-get install tesseract-ocr`
    * **Windows/macOS:** Install from the [official Tesseract repository](https://github.com/tesseract-ocr/tesseract).

* **For PDF-to-Image Conversion (used by OCR and `--render-pages`):** You need **Poppler**.
    * **Fedora/CentOS:** `sudo dnf install poppler-utils`
    * **Debian/Ubuntu:** `sudo apt-get install poppler-utils`
    * **Windows:** Download and install from [this Poppler for Windows repo](https://github.com/oschwartz10612/poppler-windows/releases).
    * Note: `--extract-images` extracts embedded image objects directly from the PDF and does **not** require Poppler.

* **For `.ppt` to `.pptx` Conversion (Linux only):** You need **LibreOffice**.
    * This is included by default on many Linux distributions. If not, install it with your package manager (e.g., `sudo dnf install libreoffice`).

---

### Usage

You can run the application in two modes.

#### Interactive Mode
Simply run the command without any arguments to launch a guided menu.

```bash
./textnomnom
```

#### Command-Line (CLI) Mode
Provide a path or other arguments to run directly from the command line.

```bash
# Process a directory and save all text to one file with OCR
./textnomnom /path/to/my_docs -a --ocr-mix

# Scrape a website
./textnomnom https://example.com

# Extract all embedded images from a PDF (no page rendering)
./textnomnom document.pdf --extract-images

# Extract embedded images from selected pages
./textnomnom document.pdf --extract-images --pages 1,3,5

# Extract embedded images from a page range into a custom folder
./textnomnom document.pdf --extract-images --pages 2-10 --output ./images_out

# Render all PDF pages as PNG images (default 150 DPI)
./textnomnom document.pdf --render-pages

# Render selected pages as JPEG at 300 DPI
./textnomnom document.pdf --render-pages --pages 1,3,5 --format jpg --dpi 300

# Get the version number instantly
./textnomnom --version
```

#### PDF image operations

* `--extract-images` extracts **embedded image objects** from the PDF. It does **not** render the page.
* `--render-pages` renders the **entire page** as an image (text, layout, vectors, and images included).

These two operations are independent and cannot be used together.

Page selection (`--pages`) accepts 1-based values:
* `all` (default)
* a single page: `3`
* a range: `2-10`
* a list/ranges: `1,3,5-7`

Output naming:
* Extracted images: `<pdf-name>_page<page>_img<index>.<ext>` (original format preserved when possible)
* Rendered pages: `<pdf-name>_page<page>.<png|jpg>`

If an output filename already exists, TextNomNom adds a numeric suffix instead of overwriting it.

#### Interactive Menu
The interactive menu includes:
* **Extract Images from PDF**: choose a PDF, select pages (all/single/range/list), choose output directory, then extract embedded images.
* **Render PDF Pages as Images**: choose a PDF, select pages, choose PNG/JPEG, set DPI (default 150), choose output directory, then render pages.


---
### Configuration
To open the configuration file in your default editor, run:
``` bash
./textnomnom --config
```
OR
``` bash
./textnomnom --config=EDITOR
```
Where `EDITOR` is the name of your preferred editor.

Following is the Default Configuration File:
``` py
# app/config_manager.py
import os

# Virtual environment used by the launcher subprocess.
VENV_PATH = "venv"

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
```
---

### CLI Options

| Argument                  | Description                                                                 |
| ------------------------- | --------------------------------------------------------------------------- |
| `path`                    | Path to a file, directory, or a URL to process.                             |
| `-a`, `--save-all`        | Combine all extracted text from a directory into a single file.             |
| `--ocr`                   | Force OCR on image files.                                                   |
| `--ocr-mix`               | Extract both standard text and OCR text from PDFs and PPTX files.           |
| `--extract-images`        | Extract embedded images from a PDF (no page rendering). Requires a PDF path.|
| `--render-pages`          | Render PDF pages as images. Requires a PDF path.                            |
| `--pages PAGES`           | Page selection for PDF image ops: `all`, `3`, `2-10`, or `1,3,5-7` (1-based).|
| `--dpi N`                 | DPI for `--render-pages` (default: `150`).                                  |
| `--format {png,jpg}`      | Output format for `--render-pages` (default: `png`).                        |
| `--output DIR`            | Output directory for `--extract-images` / `--render-pages`.                 |
| `--convert PDF`           | Converts the PPT and PPTX into PDF (Supports directories)                   |
| `--clear-log`             | Clears the content of the log file.                                         |
| `--config[=editor]`       | Opens the config file in the default editor (or a specified one).           |
| `-v`, `--version`         | Shows the application's version number.                                     |
| `--debug`                 | Enables detailed logging to the console and `logs/textnomnom.log`.          |
| `--verbose`               | Shows detailed setup steps when the launcher runs.                          |
| `-h`, `--help`            | Shows the help message for command-line options.                            |

---

### License

This project is now licensed under the **MIT License**. See the [LICENSE](LICENSE) file for details.
