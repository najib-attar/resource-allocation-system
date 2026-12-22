"""Focused regression checks for shared CampusFlow English/Turkish localization."""

from datetime import date
import unittest
from unittest import mock
import sys
from pathlib import Path

from flask import Flask, render_template, render_template_string
from jinja2 import DictLoader, FileSystemLoader

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from web.i18n import (
    LANGUAGE_COOKIE,
    _safe_next,
    gettext,
    init_i18n,
    install_template_translation,
    localized_strftime,
)


class InternationalizationTests(unittest.TestCase):
    def test_language_endpoints_do_not_load_allocation_results(self):
        from web import app as web_app
        with mock.patch.object(web_app, 'current_results', side_effect=AssertionError('unnecessary allocation load')):
            client = web_app.app.test_client()
            response = client.get('/language?language=tr&next=/login')
            self.assertEqual(response.status_code, 303)
            self.assertEqual(response.headers['Location'], '/login')
            self.assertEqual(client.get('/language/catalog/tr.js').status_code, 200)

    def test_login_and_account_menu_render_switchers_and_selected_locale(self):
        app = Flask(__name__)
        app.secret_key = "test-only-secret-that-is-long-enough"
        app.jinja_loader = FileSystemLoader(Path(__file__).resolve().parents[1] / "web" / "templates")
        init_i18n(app)

        @app.get("/login")
        def login():
            return render_template_string("<html><head><title>Sign in | CampusFlow</title></head><body>"
                "{% set login = true %}{% include 'components/_language_selector.html' %}"
                "<h1>Sign in</h1><footer class=\"login-footer\">© CampusFlow</footer></body></html>")

        @app.get("/portal")
        def portal():
            return render_template_string("<html><head><title>Home | CampusFlow</title></head><body>"
                "<div class=\"account-controls\">{% set login = false %}"
                "{% include 'components/_language_selector.html' %}"
                "<div class=\"notification-control\"></div><div class=\"account-menu-panel\"></div>"
                "</div></body></html>")

        client = app.test_client()
        english = client.get("/login?next=%2Fstudent")
        self.assertIn(b"cf-language-switcher-login", english.data)
        self.assertIn(b"next=", english.data)
        self.assertIn(b'name="language" value="en"', english.data)
        self.assertIn(b'name="language" value="tr"', english.data)
        self.assertIn(b'class="cf-language-globe"', english.data)
        self.assertIn(b'name="next" value="/login?next=%2Fstudent"', english.data)
        self.assertEqual(english.data.count(b'class="cf-language-switcher cf-language-switcher-login"'), 1)
        self.assertNotIn(b"Apply language", english.data)
        client.get("/language?language=tr&next=%2Flogin")
        turkish = client.get("/login")
        self.assertIn("Giriş yap".encode(), turkish.data)
        self.assertIn("Content-Language", turkish.headers)
        self.assertEqual(turkish.headers["Content-Language"], "tr")
        self.assertIn(b"/language/catalog/tr.js", turkish.data)
        catalog = client.get("/language/catalog/tr.js")
        self.assertEqual(catalog.status_code, 200)
        self.assertIn(b"Giri\\u015f yap", catalog.data)
        self.assertIn("public" , catalog.headers["Cache-Control"])
        authenticated_shell = client.get("/portal")
        self.assertIn(b"class=\"cf-language-switcher\"", authenticated_shell.data)
        self.assertLess(authenticated_shell.data.index(b'class="cf-language-switcher"'),
                        authenticated_shell.data.index(b'class="notification-control"'))
        self.assertEqual(authenticated_shell.data.count(b'class="cf-language-switcher"'), 1)

    def test_cached_template_literals_follow_locale_per_request(self):
        app = Flask(__name__)
        app.secret_key = "test-only-secret-that-is-long-enough"
        app.jinja_loader = DictLoader({"cached.html": "<h1>Sign in</h1>"})
        init_i18n(app)
        with app.test_request_context("/", headers={"Cookie": f"{LANGUAGE_COOKIE}=en"}):
            english = render_template("cached.html")
        with app.test_request_context("/", headers={"Cookie": f"{LANGUAGE_COOKIE}=tr"}):
            turkish = render_template("cached.html")
        self.assertIn("Sign in", english)
        self.assertIn("Giriş yap", turkish)

    def test_translation_preserves_tags_split_by_dynamic_attributes(self):
        app = Flask(__name__)
        install_template_translation(app.jinja_env)
        template = '<a class="back" href="{{ target }}">Back to appointments</a>'
        with app.test_request_context("/", headers={"Cookie": f"{LANGUAGE_COOKIE}=tr"}):
            output = render_template_string(template, target="/appointments")
        self.assertIn('<a class="back" href="/appointments">', output)
        self.assertIn("Randevulara dön</a>", output)
        self.assertNotIn("&gt;", output)

    def test_language_selector_persists_and_rejects_external_redirects(self):
        app = Flask(__name__)
        app.secret_key = "test-only-secret-that-is-long-enough"
        init_i18n(app)
        client = app.test_client()
        response = client.get("/language?language=tr&next=%2Flogin%3Fnext%3D%252Fstudent")
        self.assertEqual(response.status_code, 303)
        self.assertEqual(response.headers["Location"], "/login?next=%2Fstudent")
        self.assertEqual(client.get_cookie(LANGUAGE_COOKIE).value, "tr")
        with app.test_request_context("/", headers={"Host": "campusflow.test"}):
            self.assertEqual(_safe_next("https://evil.example/steal"), "/")
            self.assertEqual(_safe_next("//evil.example/steal"), "/")


    def test_template_translation_changes_literals_but_not_dynamic_user_content(self):
        app = Flask(__name__)
        install_template_translation(app.jinja_env)
        with app.test_request_context("/", headers={"Cookie": f"{LANGUAGE_COOKIE}=tr"}):
            output = render_template_string("<h1>Sign in</h1><p>{{ title }}</p>", title="Sign in")
        self.assertIn("Giriş yap", output)
        # Even when user content matches a catalog key, it stays user content.
        self.assertEqual(output.count("Sign in"), 1)


    def test_turkish_dates_and_catalog_fallback_are_stable(self):
        self.assertEqual(localized_strftime(date(2026, 12, 21), "%A, %d %B %Y"), "Monday, 21 December 2026")
        app = Flask(__name__)
        with app.test_request_context("/", headers={"Cookie": f"{LANGUAGE_COOKIE}=tr"}):
            self.assertEqual(localized_strftime(date(2026, 12, 21), "%A, %d %B %Y"), "Pazartesi, 21 Aralık 2026")
            self.assertEqual(gettext("not in catalog"), "not in catalog")
            self.assertEqual(gettext("sign in"), "Giriş yap")


    def test_every_registered_template_compiles(self):
        from web.app import app

        names = sorted(app.jinja_env.list_templates())
        self.assertTrue(names)
        for name in names:
            app.jinja_env.get_template(name)

    def test_turkish_seating_pdf_uses_a_font_with_required_glyphs(self):
        from reportlab.pdfbase import pdfmetrics
        from web.exam_seating_pdf import seating_pdf

        room = {
            "name": "K01 Derslik 102",
            "rows": [{"label": "A", "blocks": [[
                {"number": "A1", "student": {"number": "150260001"}, "unavailable": False, "reserved": False},
                {"number": "A2", "student": None, "unavailable": True, "reserved": False},
            ]]}],
        }
        output = seating_pdf("İTÜ — Sınav", [room], crns=["12476"],
                             exam_time="15.01.2027 · 10:00–11:30", locale="tr").getvalue()
        self.assertTrue(output.startswith(b"%PDF-"))
        face = pdfmetrics.getFont("ExamSeating").face
        self.assertTrue(all(ord(char) in face.charToGlyph for char in "ıİşŞğĞüÜöÖçÇ"))


if __name__ == "__main__":
    unittest.main()

