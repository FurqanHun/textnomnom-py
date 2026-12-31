import os
import shutil
import tempfile
import unittest
from pathlib import Path

from PIL import Image, ImageDraw
from PyPDF2 import PdfReader, PdfWriter

from app.file_handlers.pdf_image_handler import (
    extract_embedded_images,
    parse_page_selection,
    render_pdf_pages,
)


def _make_image(path: Path, size, color, text):
    img = Image.new("RGB", size, color)
    d = ImageDraw.Draw(img)
    d.text((10, 10), text, fill=(255, 255, 255))
    img.save(path)
    return path


def _make_pdf_with_images(pdf_path: Path, image_paths):
    imgs = [Image.open(p).convert("RGB") for p in image_paths]
    if len(imgs) == 1:
        imgs[0].save(pdf_path)
    else:
        imgs[0].save(pdf_path, save_all=True, append_images=imgs[1:])
    for im in imgs:
        im.close()


def _make_montage_pdf(pdf_path: Path, image_paths):
    imgs = [Image.open(p).convert("RGB") for p in image_paths]
    widths = sum(im.width for im in imgs)
    height = max(im.height for im in imgs)
    canvas = Image.new("RGB", (widths, height), (255, 255, 255))
    x = 0
    for im in imgs:
        canvas.paste(im, (x, 0))
        x += im.width
    canvas.save(pdf_path)
    for im in imgs:
        im.close()


def _make_text_only_pdf(pdf_path: Path):
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with open(pdf_path, "wb") as f:
        writer.write(f)


def _make_encrypted_pdf(src_pdf: Path, dst_pdf: Path, password="secret"):
    reader = PdfReader(str(src_pdf))
    writer = PdfWriter()
    for page in reader.pages:
        writer.add_page(page)
    writer.encrypt(password)
    with open(dst_pdf, "wb") as f:
        writer.write(f)


class PdfImageHandlerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="tnn_test_"))
        self.img1 = _make_image(self.tmp / "img1.png", (200, 100), (255, 0, 0), "IMG1")
        self.img2 = _make_image(self.tmp / "img2.jpg", (150, 120), (0, 0, 255), "IMG2")
        self.img3 = _make_image(self.tmp / "img3.png", (120, 80), (0, 128, 0), "IMG3")

        self.single_pdf = self.tmp / "single.pdf"
        _make_pdf_with_images(self.single_pdf, [self.img1])

        self.two_page_pdf = self.tmp / "two_pages.pdf"
        _make_pdf_with_images(self.two_page_pdf, [self.img1, self.img2])

        self.montage_pdf = self.tmp / "montage.pdf"
        _make_montage_pdf(self.montage_pdf, [self.img1, self.img3])

        self.no_images_pdf = self.tmp / "no_images.pdf"
        _make_text_only_pdf(self.no_images_pdf)

        self.encrypted_pdf = self.tmp / "encrypted.pdf"
        _make_encrypted_pdf(self.single_pdf, self.encrypted_pdf, password="secret")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_parse_page_selection(self):
        self.assertEqual(parse_page_selection(None, 5), [1, 2, 3, 4, 5])
        self.assertEqual(parse_page_selection("all", 5), [1, 2, 3, 4, 5])
        self.assertEqual(parse_page_selection("1,3,5", 5), [1, 3, 5])
        self.assertEqual(parse_page_selection("2-4", 5), [2, 3, 4])
        self.assertEqual(parse_page_selection("1,3-5,2", 5), [1, 2, 3, 4, 5])

    def test_parse_page_selection_invalid(self):
        for bad in ["0", "6", "1-6", "a", "1,,2", "1-", "-1", "3-2"]:
            with self.assertRaises(Exception, msg=bad):
                parse_page_selection(bad, 5)

    def test_extract_embedded_images_single(self):
        out = self.tmp / "out_single"
        res = extract_embedded_images(str(self.single_pdf), str(out))
        self.assertFalse(res.failures, res.failures)
        self.assertEqual(len(res.output_paths), 1)
        self.assertTrue(Path(res.output_paths[0]).exists())
        name = Path(res.output_paths[0]).name
        self.assertIn("single_page1_img1", name)

    def test_extract_embedded_images_multiple_pages_and_selection(self):
        out = self.tmp / "out_multi"
        res = extract_embedded_images(str(self.two_page_pdf), str(out), page_selection="2")
        self.assertFalse(res.failures, res.failures)
        self.assertEqual(len(res.output_paths), 1)
        self.assertIn("page2_img1", Path(res.output_paths[0]).name)

    def test_extract_embedded_images_montage_multiple_images_per_page(self):
        out = self.tmp / "out_montage"
        res = extract_embedded_images(str(self.montage_pdf), str(out))
        self.assertFalse(res.failures, res.failures)
        self.assertGreaterEqual(len(res.output_paths), 1)

    def test_extract_no_images(self):
        out = self.tmp / "out_none"
        res = extract_embedded_images(str(self.no_images_pdf), str(out))
        self.assertFalse(res.failures, res.failures)
        self.assertEqual(len(res.output_paths), 0)

    def test_extract_encrypted_pdf(self):
        out = self.tmp / "out_enc"
        with self.assertRaises(Exception):
            extract_embedded_images(str(self.encrypted_pdf), str(out))

    def test_filename_collision(self):
        out = self.tmp / "out_collision"
        res1 = extract_embedded_images(str(self.single_pdf), str(out))
        res2 = extract_embedded_images(str(self.single_pdf), str(out))
        self.assertEqual(len(res1.output_paths), 1)
        self.assertEqual(len(res2.output_paths), 1)
        self.assertNotEqual(res1.output_paths[0], res2.output_paths[0])
        self.assertTrue(Path(res2.output_paths[0]).exists())

    def test_render_pages_png_and_jpg(self):
        out_png = self.tmp / "render_png"
        res = render_pdf_pages(str(self.two_page_pdf), str(out_png), dpi=72, image_format="png")
        self.assertFalse(res.failures, res.failures)
        self.assertEqual(len(res.output_paths), 2)
        self.assertTrue(all(p.endswith(".png") for p in res.output_paths))

        out_jpg = self.tmp / "render_jpg"
        res2 = render_pdf_pages(str(self.two_page_pdf), str(out_jpg), dpi=72, image_format="jpg")
        self.assertFalse(res2.failures, res2.failures)
        self.assertEqual(len(res2.output_paths), 2)
        self.assertTrue(all(p.endswith(".jpg") for p in res2.output_paths))

    def test_render_page_selection_and_range(self):
        out = self.tmp / "render_sel"
        res = render_pdf_pages(str(self.two_page_pdf), str(out), page_selection="2-2", dpi=72, image_format="png")
        self.assertFalse(res.failures, res.failures)
        self.assertEqual(len(res.output_paths), 1)
        self.assertIn("page2", Path(res.output_paths[0]).name)

    def test_render_invalid_page(self):
        out = self.tmp / "render_bad"
        with self.assertRaises(Exception):
            render_pdf_pages(str(self.two_page_pdf), str(out), page_selection="9", dpi=72)

    def test_render_invalid_dpi(self):
        out = self.tmp / "render_bad_dpi"
        with self.assertRaises(Exception):
            render_pdf_pages(str(self.two_page_pdf), str(out), dpi=0)

    def test_render_invalid_format(self):
        out = self.tmp / "render_bad_fmt"
        with self.assertRaises(Exception):
            render_pdf_pages(str(self.two_page_pdf), str(out), image_format="gif")


if __name__ == "__main__":
    unittest.main()
