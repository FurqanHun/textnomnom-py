import argparse
import logging
import os
import sys
import inquirer
from tqdm import tqdm
from PyPDF2 import PdfReader
from pptx import Presentation

from app.logger_config import setup_logging, clear_log_file
from app.file_processor import process_file, save_text_to_file
from app.web_scraper import scrape_and_save
from app import __version__ as VERSION
from app.config_manager import LOGS
from app.file_handlers.conversions import convert_ppt_to_pptx, convert_pptx_to_pdf
from app.file_handlers.pdf_image_handler import (
    default_image_output_dir,
    extract_embedded_images,
    parse_page_selection,
    render_pdf_pages,
)


def get_output_path(input_path):
    """Generates the standard output path for a given input file."""
    output_dir = os.path.join(os.path.dirname(input_path), "extracted_texts")
    base_name = os.path.splitext(os.path.basename(input_path))[0]
    return os.path.join(output_dir, f"{base_name}.txt")


def get_total_steps(file_list):
    """Counts the total number of pages/slides in a list of files for the progress bar."""
    total = 0
    print("-> Analyzing files to determine total progress...")
    for file_path in tqdm(file_list, desc="Analyzing files", unit="file", leave=False):
        ext = os.path.splitext(file_path)[1].lower()
        try:
            if ext == '.pdf':
                with open(file_path, 'rb') as f:
                    # Allow extraction of malformed PDFs
                    reader = PdfReader(f, strict=False)
                    total += len(reader.pages)
            elif ext == '.pptx':
                prs = Presentation(file_path)
                total += len(prs.slides)
            else:
                total += 1
        except Exception:
            # Count unreadable files as a single step to avoid progress stalling
            total += 1
    return total


def get_pdf_page_count(file_path):
    """Return total page count for a PDF."""
    try:
        reader = PdfReader(file_path, strict=False)
        return len(reader.pages)
    except Exception:
        with open(file_path, "rb") as f:
            reader = PdfReader(f, strict=False)
            return len(reader.pages)


def _prompt_path(prompt_text):
    try:
        value = input(prompt_text).strip()
    except KeyboardInterrupt:
        print()
        return None
    if not value:
        return value
    # Accept one or more quoted paths: '/a b.pdf' '/c d.pdf'
    import re
    quoted = re.findall(r"""['"]([^'"]+)['"]""", value)
    if quoted:
        remainder = re.sub(r"""['"][^'"]+['"]""", '', value).strip()
        if not remainder:
            return quoted[0] if len(quoted) == 1 else quoted
    if (len(value) >= 2) and ((value[0] == value[-1] == "'") or (value[0] == value[-1] == '"')):
        return value[1:-1].strip()
    return value


def _prompt_page_selection(total_pages):
    """Prompt for a page selection and return a list of 1-based page numbers."""
    print("Page selection options: all | single page (e.g. 3) | range (e.g. 2-10) | list (e.g. 1,3,5)")
    selection = _prompt_path("[?] Which pages? [all]: ")
    if selection is None:
        return None
    if not selection:
        selection = "all"
    return parse_page_selection(selection, total_pages)


def _print_operation_summary(result, output_dir, action_label):
    print(f"\n✅ {action_label} complete.")
    print(f"   Output directory: {output_dir}")
    print(f"   Files created: {len(result.output_paths)}")
    if result.skipped:
        print(f"   Skipped: {len(result.skipped)}")
        for item in result.skipped[:10]:
            print(f"     - {item}")
        if len(result.skipped) > 10:
            print(f"     ... and {len(result.skipped) - 10} more")
    if result.failures:
        print(f"   Failures: {len(result.failures)}")
        for item in result.failures[:10]:
            print(f"     - {item}")
        if len(result.failures) > 10:
            print(f"     ... and {len(result.failures) - 10} more")
    if result.output_paths:
        print("   Generated files:")
        for path in result.output_paths[:10]:
            print(f"     - {path}")
        if len(result.output_paths) > 10:
            print(f"     ... and {len(result.output_paths) - 10} more")


def _collect_pdf_files(path):
    """Return a list of PDF file paths from a file or directory."""
    if os.path.isfile(path):
        return [path]
    pdfs = []
    for root, _, files in os.walk(path):
        for name in files:
            if name.lower().endswith(".pdf"):
                pdfs.append(os.path.join(root, name))
    return sorted(pdfs)


def run_pdf_image_extraction(path, page_selection=None, output_dir=None):
    """CLI/interactive entry point for embedded PDF image extraction."""
    if isinstance(path, (list, tuple)):
        overall_failures = 0
        for p in path:
            rc = run_pdf_image_extraction(p, page_selection=page_selection, output_dir=output_dir)
            if rc != 0:
                overall_failures += 1
        return 1 if overall_failures else 0

    if not os.path.exists(path):
        print(f"❌ Error: Path not found: {path}")
        return 1

    if os.path.isdir(path):
        pdf_files = _collect_pdf_files(path)
        if not pdf_files:
            print(f"❌ Error: No PDF files found in directory: {path}")
            return 1
        overall_failures = 0
        base_out = output_dir or os.path.join(path, "extracted_images")
        for pdf_path in pdf_files:
            print(f"\n-> Processing PDF: {pdf_path}")
            rc = run_pdf_image_extraction(pdf_path, page_selection=page_selection, output_dir=base_out)
            if rc != 0:
                overall_failures += 1
        if overall_failures:
            print(f"\n⚠️ Completed with failures in {overall_failures} PDF(s).")
            return 1
        return 0

    if os.path.splitext(path)[1].lower() != ".pdf":
        print("❌ Error: PDF image extraction only supports .pdf files.")
        return 1

    try:
        total_pages = get_pdf_page_count(path)
        pages = parse_page_selection(page_selection, total_pages)
    except Exception as e:
        print(f"❌ Error: {e}")
        return 1

    out_dir = output_dir or default_image_output_dir(path, "extract")
    try:
        with tqdm(total=len(pages), desc=f"Extracting images: {os.path.basename(path)}", unit="page") as pbar:
            result = extract_embedded_images(
                path,
                out_dir,
                pages=pages,
                callback=lambda n=1: pbar.update(n),
            )
    except Exception as e:
        print(f"❌ Error during image extraction: {e}")
        return 1

    _print_operation_summary(result, out_dir, "Embedded image extraction")
    if not result.output_paths and not result.failures:
        print("   No embedded images were found in the selected page(s).")
    return 1 if result.failures else 0


def run_pdf_page_render(path, page_selection=None, output_dir=None, dpi=150, image_format="png"):
    """CLI/interactive entry point for rendering PDF pages to images."""
    if isinstance(path, (list, tuple)):
        overall_failures = 0
        for p in path:
            rc = run_pdf_page_render(
                p,
                page_selection=page_selection,
                output_dir=output_dir,
                dpi=dpi,
                image_format=image_format,
            )
            if rc != 0:
                overall_failures += 1
        return 1 if overall_failures else 0

    if not os.path.exists(path):
        print(f"❌ Error: Path not found: {path}")
        return 1

    if os.path.isdir(path):
        pdf_files = _collect_pdf_files(path)
        if not pdf_files:
            print(f"❌ Error: No PDF files found in directory: {path}")
            return 1
        overall_failures = 0
        base_out = output_dir or os.path.join(path, "rendered_pages")
        for pdf_path in pdf_files:
            print(f"\n-> Processing PDF: {pdf_path}")
            rc = run_pdf_page_render(
                pdf_path,
                page_selection=page_selection,
                output_dir=base_out,
                dpi=dpi,
                image_format=image_format,
            )
            if rc != 0:
                overall_failures += 1
        if overall_failures:
            print(f"\n⚠️ Completed with failures in {overall_failures} PDF(s).")
            return 1
        return 0

    if os.path.splitext(path)[1].lower() != ".pdf":
        print("❌ Error: PDF page rendering only supports .pdf files.")
        return 1
    if not isinstance(dpi, int) or dpi < 1:
        print("❌ Error: DPI must be a positive integer.")
        return 1
    if str(image_format).lower() not in ("png", "jpg", "jpeg"):
        print("❌ Error: Unsupported image format. Use 'png' or 'jpg'.")
        return 1

    try:
        total_pages = get_pdf_page_count(path)
        pages = parse_page_selection(page_selection, total_pages)
    except Exception as e:
        print(f"❌ Error: {e}")
        return 1

    out_dir = output_dir or default_image_output_dir(path, "render")
    try:
        with tqdm(total=len(pages), desc=f"Rendering pages: {os.path.basename(path)}", unit="page") as pbar:
            result = render_pdf_pages(
                path,
                out_dir,
                pages=pages,
                dpi=dpi,
                image_format=image_format,
                callback=lambda n=1: pbar.update(n),
            )
    except Exception as e:
        print(f"❌ Error during page rendering: {e}")
        return 1

    _print_operation_summary(result, out_dir, "Page rendering")
    return 1 if result.failures else 0


def run_interactive_menu():
    """
    Displays an interactive menu for the user to choose an action.
    """
    print("Welcome to TextNomNom Interactive Mode!")

    while True:
        questions = [
            inquirer.List('action',
                          message="What would you like to do?",
                          choices=[
                              'Process a File or Directory',
                              'Extract Images from PDF',
                              'Render PDF Pages as Images',
                              'Scrape a Web URL',
                              'Convert PowerPoint to PDF',
                              'Clear Log File',
                              'Exit'
                          ])
        ]

        answers = inquirer.prompt(questions)
        if not answers:
            raise KeyboardInterrupt

        action = answers['action']

        if action == 'Process a File or Directory':
            try:
                path = input("[?] Enter the path to the file or directory: ").strip().strip("'\"")
                if not path:
                    continue
            except KeyboardInterrupt:
                print()
                continue

            if not os.path.exists(path):
                print(f"❌ Error: Path not found: {path}")
                continue

            ocr_q = [inquirer.Confirm('ocr', message="Enable mixed OCR (slower)?", default=False)]
            ocr_answers = inquirer.prompt(ocr_q)
            if not ocr_answers:
                print("\nOperation cancelled.")
                continue
            ocr_mix = ocr_answers['ocr']

            if os.path.isdir(path):
                save_all_q = [inquirer.Confirm('save_all', message="Combine all text into a single file?", default=False)]
                save_all_answers = inquirer.prompt(save_all_q)
                if not save_all_answers:
                    print("\nOperation cancelled.")
                    continue
                save_all = save_all_answers['save_all']

                file_list = [os.path.join(r, f) for r, _, fs in os.walk(path) for f in fs]
                total_steps = get_total_steps(file_list)
                all_texts = []

                with tqdm(total=total_steps, desc="Processing Pages/Slides", unit="step") as pbar:
                    for file_path in file_list:
                        pbar.set_description(f"-> Analyzing {os.path.basename(file_path)}")
                        text = process_file(file_path, ocr_mix=ocr_mix, callback=pbar.update)
                        if text:
                            if save_all:
                                all_texts.append(f"### {file_path} ###\n{text}\n\n")
                            else:
                                output_path = get_output_path(file_path)
                                save_text_to_file(output_path, text)

                if save_all and all_texts:
                    output_file = os.path.join(path, "all_extracted_text.txt")
                    save_text_to_file(output_file, "\n".join(all_texts))
                    print(f"\n✅ All text combined and saved to: {output_file}")

            else:
                file_ext = os.path.splitext(path)[1].lower()
                if file_ext in ['.pdf', '.pptx']:
                    total_steps = get_total_steps([path])
                    with tqdm(total=total_steps, desc=f"-> Analyzing {os.path.basename(path)}", unit="step") as pbar:
                        text = process_file(path, ocr_mix=ocr_mix, callback=pbar.update)
                        if text:
                            output_path = get_output_path(path)
                            save_text_to_file(output_path, text)
                else:
                    print(f"Processing file: {path}")
                    text = process_file(path, ocr_mix=ocr_mix)
                    if text:
                        output_path = get_output_path(path)
                        save_text_to_file(output_path, text)

        elif action == 'Extract Images from PDF':
            path = _prompt_path("[?] Enter the path to a PDF file or directory: ")
            if not path:
                continue

            if isinstance(path, (list, tuple)):
                paths = list(path)
                missing = [p for p in paths if not os.path.exists(p)]
                if missing:
                    print(f"❌ Error: Path not found: {missing[0]}")
                    continue
                non_pdfs = [p for p in paths if not (os.path.isfile(p) and p.lower().endswith('.pdf'))]
                if non_pdfs:
                    print(f"❌ Error: Not a PDF file: {non_pdfs[0]}")
                    continue
                page_selection_input = _prompt_path("[?] Pages to extract for each PDF (all/single/range/list) [all]: ")
                if page_selection_input is None:
                    continue
                page_selection = page_selection_input.strip() or "all"
                output_dir = _prompt_path("[?] Output directory (leave blank for default): ")
                if output_dir is None:
                    continue
                output_dir = output_dir or None
                run_pdf_image_extraction(paths, page_selection=page_selection, output_dir=output_dir)
                continue

            if not os.path.exists(path):
                print(f"❌ Error: Path not found: {path}")
                continue
            if os.path.isfile(path) and os.path.splitext(path)[1].lower() != '.pdf':
                print("❌ Error: Please provide a .pdf file or a directory containing PDFs.")
                continue

            page_selection = "all"
            if os.path.isfile(path):
                try:
                    total_pages = get_pdf_page_count(path)
                    pages = _prompt_page_selection(total_pages)
                    if pages is None:
                        continue
                    page_selection = ",".join(str(p) for p in pages)
                except Exception as e:
                    print(f"❌ Error: {e}")
                    continue
            else:
                page_selection_input = _prompt_path("[?] Pages to extract for each PDF (all/single/range/list) [all]: ")
                if page_selection_input is None:
                    continue
                page_selection = page_selection_input.strip() or "all"

            output_dir = _prompt_path("[?] Output directory (leave blank for default): ")
            if output_dir is None:
                continue
            if not output_dir:
                output_dir = None

            run_pdf_image_extraction(path, page_selection=page_selection, output_dir=output_dir)

        elif action == 'Render PDF Pages as Images':
            path = _prompt_path("[?] Enter the path to a PDF file or directory: ")
            if not path:
                continue

            if isinstance(path, (list, tuple)):
                paths = list(path)
                missing = [p for p in paths if not os.path.exists(p)]
                if missing:
                    print(f"❌ Error: Path not found: {missing[0]}")
                    continue
                non_pdfs = [p for p in paths if not (os.path.isfile(p) and p.lower().endswith('.pdf'))]
                if non_pdfs:
                    print(f"❌ Error: Not a PDF file: {non_pdfs[0]}")
                    continue
                page_selection_input = _prompt_path("[?] Pages to render for each PDF (all/single/range/list) [all]: ")
                if page_selection_input is None:
                    continue
                page_selection = page_selection_input.strip() or "all"

                format_answers = inquirer.prompt([
                    inquirer.List('format', message="Output image format?", choices=['png', 'jpg'], default='png')
                ])
                if not format_answers:
                    print("\nOperation cancelled.")
                    continue
                image_format = format_answers['format']

                dpi_raw = _prompt_path("[?] DPI (leave blank for 150): ")
                if dpi_raw is None:
                    continue
                dpi_raw = dpi_raw.strip() or "150"
                try:
                    dpi = int(dpi_raw)
                    if dpi < 1:
                        raise ValueError()
                except ValueError:
                    print("❌ Error: DPI must be a positive integer.")
                    continue

                output_dir = _prompt_path("[?] Output directory (leave blank for default): ")
                if output_dir is None:
                    continue
                output_dir = output_dir or None

                run_pdf_page_render(
                    paths,
                    page_selection=page_selection,
                    output_dir=output_dir,
                    dpi=dpi,
                    image_format=image_format,
                )
                continue

            if not os.path.exists(path):
                print(f"❌ Error: Path not found: {path}")
                continue
            if os.path.isfile(path) and os.path.splitext(path)[1].lower() != '.pdf':
                print("❌ Error: Please provide a .pdf file or a directory containing PDFs.")
                continue

            page_selection = "all"
            if os.path.isfile(path):
                try:
                    total_pages = get_pdf_page_count(path)
                    pages = _prompt_page_selection(total_pages)
                    if pages is None:
                        continue
                    page_selection = ",".join(str(p) for p in pages)
                except Exception as e:
                    print(f"❌ Error: {e}")
                    continue
            else:
                page_selection_input = _prompt_path("[?] Pages to render for each PDF (all/single/range/list) [all]: ")
                if page_selection_input is None:
                    continue
                page_selection = page_selection_input.strip() or "all"

            format_answers = inquirer.prompt([
                inquirer.List('format', message="Output image format?", choices=['png', 'jpg'], default='png')
            ])
            if not format_answers:
                print("\nOperation cancelled.")
                continue
            image_format = format_answers['format']

            dpi_raw = _prompt_path("[?] DPI (leave blank for 150): ")
            if dpi_raw is None:
                continue
            dpi_raw = dpi_raw.strip() or "150"
            try:
                dpi = int(dpi_raw)
                if dpi < 1:
                    raise ValueError()
            except ValueError:
                print("❌ Error: DPI must be a positive integer.")
                continue

            output_dir = _prompt_path("[?] Output directory (leave blank for default): ")
            if output_dir is None:
                continue
            if not output_dir:
                output_dir = None

            run_pdf_page_render(
                path,
                page_selection=page_selection,
                output_dir=output_dir,
                dpi=dpi,
                image_format=image_format,
            )

        elif action == 'Scrape a Web URL':
            try:
                url = input("[?] Enter the URL to scrape: ").strip().strip("'\"")
                if url:
                    scrape_and_save(url)
            except KeyboardInterrupt:
                print()
                continue

        elif action == 'Convert PowerPoint to PDF':
            try:
                path = input("[?] Enter the path to the PowerPoint file: ").strip().strip("'\"")
                if path:
                    handle_pdf_conversion(path)
            except KeyboardInterrupt:
                print()
                continue

        elif action == 'Clear Log File':
            clear_log_file()

        elif action == 'Exit':
            raise KeyboardInterrupt

        print("\n" + "="*20 + "\n")


def _convert_single_file_to_pdf(file_path):
    """Internal helper to convert a single PowerPoint file."""
    filename = os.path.basename(file_path)

    if not filename.lower().endswith(('.ppt', '.pptx')):
        return

    logging.info(f"-> Converting {filename}...")
    try:
        if filename.lower().endswith('.ppt'):
            path_for_conversion = convert_ppt_to_pptx(file_path)
            if not path_for_conversion:
                logging.info(f"❌ Aborting PDF conversion for {filename} due to .ppt to .pptx failure.")
                return
        else:
            path_for_conversion = file_path

        pdf_path = convert_pptx_to_pdf(path_for_conversion)
        if pdf_path:
            logging.info(f"✔ Successfully converted to PDF: {pdf_path}")
        else:
            logging.info(f"❌ PDF conversion failed for {filename}.")

    except FileNotFoundError as e:
        print(f"❌ Dependency Error for {filename}: {e}", file=sys.stderr)
    except Exception as e:
        print(f"❌ An unexpected error occurred with {filename}: {e}", file=sys.stderr)


def handle_pdf_conversion(path):
    """Orchestrates conversion for a file or all valid files in a directory."""
    if not os.path.exists(path):
        print(f"❌ Error: Path not found: {path}")
        return

    if os.path.isdir(path):
        print(f"-> Searching for PowerPoint files in directory: {path}...")
        ppt_files = [
            os.path.join(root, file)
            for root, _, files in os.walk(path)
            for file in files
            if file.lower().endswith(('.ppt', '.pptx'))
        ]

        if not ppt_files:
            print("   -> No PowerPoint files found to convert.")
            return

        print(f"   -> Found {len(ppt_files)} file(s). Starting conversion...")
        for file_path in tqdm(ppt_files, desc="Converting", unit="file"):
            _convert_single_file_to_pdf(file_path)

    else:
        _convert_single_file_to_pdf(path)


def main():
    """
    Main function to parse arguments or run the interactive menu.
    Returns the mode it ran in ('cli' or 'interactive').
    """
    parser = argparse.ArgumentParser(description="TextNomNom - Text extraction, OCR, PDF images, and web scraping.")
    parser.add_argument('-v', '--version', action='version', version=f'%(prog)s {VERSION}')
    parser.add_argument("path", nargs="?", default=None, help="Path to a file, directory, or a URL.")
    parser.add_argument("--clear-log", action="store_true", help="Clear the log file.")
    parser.add_argument("--debug", action="store_true", help="Enable detailed logging.")
    parser.add_argument("-a", "--save-all", action="store_true", help="Save all output to a single file.")
    parser.add_argument("--ocr", action="store_true", help="Enable OCR for image files.")
    parser.add_argument("--ocr-mix", action="store_true", help="Enable mixed-mode OCR.")
    parser.add_argument("--convert", type=str, metavar="FORMAT", help="Convert a file to the specified format (e.g., 'pdf').")

    pdf_ops = parser.add_argument_group("PDF image operations")
    pdf_ops.add_argument("--extract-images", action="store_true", help="Extract embedded images from a PDF (no page rendering).")
    pdf_ops.add_argument("--render-pages", action="store_true", help="Render PDF pages as images.")
    pdf_ops.add_argument("--pages", type=str, metavar="PAGES", help="Pages to process (e.g. 1,3,5-7 or 'all'). Default: all.")
    pdf_ops.add_argument("--dpi", type=int, default=150, help="DPI for --render-pages (default: 150).")
    pdf_ops.add_argument("--format", dest="image_format", type=str, default="png", choices=["png", "jpg", "jpeg"], help="Output image format for --render-pages (default: png).")
    pdf_ops.add_argument("--output", type=str, metavar="DIR", help="Output directory for extracted/rendered images (default: alongside the PDF).")
    args = parser.parse_args()

    if args.debug or LOGS:
        setup_logging(debug_mode=args.debug)

    if args.extract_images and args.render_pages:
        print("❌ Error: --extract-images and --render-pages cannot be used together.")
        return "cli"

    if (args.pages or args.output or (args.image_format and args.image_format.lower() != "png") or args.dpi != 150) and not (args.extract_images or args.render_pages):
        # argparse fills in defaults, so non-default values mean the user passed the flag.
        print("❌ Error: --pages, --output, --dpi, and --format are used with --extract-images or --render-pages.")
        return "cli"

    if args.extract_images or args.render_pages:
        if not args.path:
            op = "--extract-images" if args.extract_images else "--render-pages"
            print(f"❌ Error: {op} requires a PDF file path.")
            return "cli"
        if args.path.startswith("http"):
            print("❌ Error: PDF image operations require a local PDF file path, not a URL.")
            return "cli"
        if not os.path.exists(args.path):
            print(f"Error: Path not found: {args.path}")
            return "cli"

        if args.extract_images:
            if args.dpi != 150:
                print("❌ Error: --dpi is only valid with --render-pages.")
                return "cli"
            if args.image_format and args.image_format.lower() not in ("png",):
                # png is the argparse default, so reject only other formats here.
                print("❌ Error: --format is only valid with --render-pages.")
                return "cli"
            run_pdf_image_extraction(args.path, page_selection=args.pages, output_dir=args.output)
            return "cli"

        if args.render_pages:
            run_pdf_page_render(
                args.path,
                page_selection=args.pages,
                output_dir=args.output,
                dpi=args.dpi,
                image_format=args.image_format,
            )
            return "cli"

    if args.convert:
        if not args.path:
            print("❌ Error: The --convert flag requires a file path.")
            return "cli"
        if args.convert.lower() == 'pdf':
            handle_pdf_conversion(args.path)
        else:
            print(f"❌ Error: Unsupported conversion format '{args.convert}'. Only 'pdf' is supported.")
        return "cli"

    if args.path or args.clear_log:
        if args.clear_log:
            clear_log_file()
            return "cli"

        if args.path.startswith("http"):
            scrape_and_save(args.path)
            return "cli"

        if not os.path.exists(args.path):
            print(f"Error: Path not found: {args.path}")
            return "cli"

        if os.path.isdir(args.path):
            file_list = [os.path.join(r, f) for r, _, fs in os.walk(args.path) for f in fs]
            total_steps = get_total_steps(file_list)
            all_texts = []

            with tqdm(total=total_steps, desc="Processing Pages/Slides", unit="step") as pbar:
                for file_path in file_list:
                    pbar.set_description(f"-> Analyzing {os.path.basename(file_path)}")
                    text = process_file(file_path, args.ocr, args.ocr_mix, callback=pbar.update)
                    if text:
                        if args.save_all:
                            all_texts.append(f"### {file_path} ###\n{text}\n\n")
                        else:
                            output_path = get_output_path(file_path)
                            save_text_to_file(output_path, text)

            if args.save_all and all_texts:
                output_file = os.path.join(args.path, "all_extracted_text.txt")
                save_text_to_file(output_file, "\n".join(all_texts))
                print(f"\n✅ All text combined and saved to: {output_file}")

        else:
            file_ext = os.path.splitext(args.path)[1].lower()

            if file_ext in ['.pdf', '.pptx']:
                total_steps = get_total_steps([args.path])
                with tqdm(total=total_steps, desc=f"-> Analyzing {os.path.basename(args.path)}", unit="step") as pbar:
                    text = process_file(args.path, args.ocr, args.ocr_mix, callback=pbar.update)
                    if text:
                        output_path = get_output_path(args.path)
                        save_text_to_file(output_path, text)
            else:
                print(f"Processing file: {args.path}")
                text = process_file(args.path, args.ocr, args.ocr_mix)
                if text:
                    output_path = get_output_path(args.path)
                    save_text_to_file(output_path, text)

        return "cli"
    else:
        run_interactive_menu()
        return "interactive"


if __name__ == "__main__":
    print(f"\nTextNomNom v{VERSION} - 0xQan\n")
    try:
        run_mode = main()
        if run_mode == "cli":
            print("\nExiting...\n")
    except KeyboardInterrupt:
        print("\nOperation cancelled by user. Exiting.")
        sys.exit(0)
