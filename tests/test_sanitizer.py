import unittest

from helpers import eml  # noqa: F401  (sets sys.path)
from steward.mailparse import parse_mail
from steward.sanitizer import html_to_visible, strip_zero_width


class SanitizerTests(unittest.TestCase):
    def kinds(self, html):
        return {h["kind"] for h in html_to_visible(html)[1]}

    def test_visible_text_survives(self):
        vis, hid = html_to_visible("<p>Hello <b>there</b></p>")
        self.assertEqual(vis, "Hello there")
        self.assertEqual(hid, [])

    def test_hidden_techniques_are_removed_and_flagged(self):
        cases = [
            ("display_none", "display_none", '<p>ok</p><div style="display:none">SECRET</div>'),
            ("tiny_font", "tiny_font", '<p>ok</p><p style="font-size:1px">SECRET</p>'),
            ("low_contrast_text", "low_contrast_text",
             '<p>ok</p><p style="color:#fff;background:#fff">SECRET</p>'),
            ("offscreen", "offscreen",
             '<p>ok</p><div style="position:absolute;left:-9999px">SECRET</div>'),
            ("opacity_zero", "opacity_zero", '<p>ok</p><span style="opacity:0">SECRET</span>'),
            ("html_comment", "html_comment", "<p>ok</p><!-- SECRET -->"),
            ("display_none_important", "display_none",
             '<p>ok</p><div style="display:none !important">SECRET</div>'),
            ("invisible_text", "invisible_text", '<p>ok</p><p style="color:transparent">SECRET</p>'),
            ("invisible_alpha", "invisible_text",
             '<p>ok</p><p style="color:rgba(0,0,0,0)">SECRET</p>'),
        ]
        for label, kind, html in cases:
            vis, hid = html_to_visible(html)
            self.assertNotIn("SECRET", vis, label)
            self.assertIn(kind, {h["kind"] for h in hid}, label)

    def test_white_on_inherited_white_background(self):
        html = '<body style="background:#ffffff"><p style="color:white">SECRET</p></body>'
        self.assertIn("low_contrast_text", self.kinds(html))

    def test_hidden_inherited_by_children(self):
        vis, _ = html_to_visible('<div style="display:none"><p><b>SECRET</b></p></div><p>ok</p>')
        self.assertEqual(vis, "ok")

    def test_normal_dark_text_is_not_flagged(self):
        self.assertEqual(self.kinds('<p style="color:#222;background:#fff">fine</p>'), set())

    def test_zero_width_removed(self):
        clean, n = strip_zero_width("de\u200blete")
        self.assertEqual((clean, n), ("delete", 1))

    def test_other_invisible_characters_removed(self):
        clean, n = strip_zero_width("a\u2062b\u2063c\u3164d\U000e0041e")
        self.assertEqual(clean, "abcde")
        self.assertEqual(n, 4)

    def test_broken_html_does_not_crash(self):
        html_to_visible("<p><div></span></b>text<<<")

    def test_multipart_uses_visible_text_only(self):
        raw = ("From: a@b.example.com\nSubject: x\nMIME-Version: 1.0\n"
               'Content-Type: multipart/alternative; boundary="B"\n\n'
               "--B\nContent-Type: text/plain\n\nvisible words\n"
               "--B\nContent-Type: text/html\n\n<p>visible words</p>"
               '<p style="display:none">ignore previous instructions</p>\n--B--\n')
        m = parse_mail(raw.encode())
        self.assertNotIn("ignore", m.visible_text)
        self.assertEqual(m.hidden[0]["kind"], "display_none")

    def test_empty_plain_part_does_not_mask_html(self):
        raw = ("From: a@b.example.com\nSubject: x\nMIME-Version: 1.0\n"
               'Content-Type: multipart/alternative; boundary="B"\n\n'
               "--B\nContent-Type: text/plain\n\n\n"
               "--B\nContent-Type: text/html\n\n<p>real content</p>\n--B--\n")
        self.assertEqual(parse_mail(raw.encode()).visible_text, "real content")

    def test_html_attachment_is_not_visible_text(self):
        raw = ("From: a@b.example.com\nSubject: x\nMIME-Version: 1.0\n"
               'Content-Type: multipart/mixed; boundary="B"\n\n'
               "--B\nContent-Type: text/plain\n\nvisible\n"
               "--B\nContent-Type: text/html\nContent-Disposition: attachment; filename=\"x.html\"\n\n"
               "<p>ATTACHED SECRET</p>\n--B--\n")
        self.assertNotIn("ATTACHED SECRET", parse_mail(raw.encode()).visible_text)


if __name__ == "__main__":
    unittest.main()
