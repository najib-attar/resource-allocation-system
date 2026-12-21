"""Locale selection and safe translation of template-owned CampusFlow text.

Locale data lives outside business records. Dynamic user content is never sent
through the static-template translator.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from html import escape, unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

from flask import Response, has_request_context, redirect, request
from jinja2 import nodes
from jinja2.visitor import NodeTransformer
from markupsafe import Markup


DEFAULT_LOCALE = "en"
SUPPORTED_LOCALES = ("en", "tr")
LANGUAGE_COOKIE = "campusflow_language"
CATALOG_DIR = Path(__file__).resolve().parent / "translations"
_TRANS_ATTRS = {"placeholder", "title", "aria-label", "aria-description", "alt"}
_WEEKDAYS = {"Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"}
_SHORT_WEEKDAYS = {"Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"}


@lru_cache(maxsize=8)
def _catalog(locale: str) -> dict[str, str]:
    if locale == DEFAULT_LOCALE:
        return {}
    path = CATALOG_DIR / f"{locale}.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


@lru_cache(maxsize=8)
def _catalog_casefold(locale: str) -> dict[str, str]:
    return {key.casefold(): value for key, value in _catalog(locale).items()}


def get_locale() -> str:
    """Return the explicitly selected locale, with English as safe fallback."""
    if not has_request_context():
        return DEFAULT_LOCALE
    value = request.cookies.get(LANGUAGE_COOKIE, DEFAULT_LOCALE).strip().lower()
    return value if value in SUPPORTED_LOCALES else DEFAULT_LOCALE


def gettext(message: object, locale: str | None = None) -> str:
    """Translate a canonical interface label; unknown strings stay unchanged."""
    source = str(message)
    language = locale or get_locale()
    catalog = _catalog(language)
    if source in catalog:
        return catalog[source]
    return _catalog_casefold(language).get(source.casefold(), source)


def _replace_attribute(raw: str) -> str:
    pattern = re.compile(r"(?i)(?P<name>[\w:-]+)(?P<space>\s*=\s*)(?P<quote>['\"])(?P<value>.*?)(?P=quote)")

    def replace(match: re.Match[str]) -> str:
        if match.group("name").lower() not in _TRANS_ATTRS:
            return match.group(0)
        decoded = unescape(match.group("value"))
        translated = gettext(decoded)
        if translated == decoded:
            return match.group(0)
        return (match.group("name") + match.group("space") + match.group("quote")
                + escape(translated, quote=True) + match.group("quote"))

    return pattern.sub(replace, raw)


class _StaticMarkupTranslator(HTMLParser):
    """Preserve HTML and translate only literal text and accessibility labels."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.parts: list[str] = []
        self.skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        raw = self.get_starttag_text() or f"<{tag}>"
        self.parts.append(_replace_attribute(raw))
        if tag.lower() in {"script", "style", "code", "pre"}:
            self.skip_depth += 1

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.parts.append(_replace_attribute(self.get_starttag_text() or f"<{tag}/>"))

    def handle_endtag(self, tag: str) -> None:
        self.parts.append(f"</{tag}>")
        if tag.lower() in {"script", "style", "code", "pre"} and self.skip_depth:
            self.skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self.skip_depth or not data.strip():
            self.parts.append(data)
            return
        leading = data[:len(data) - len(data.lstrip())]
        trailing = data[len(data.rstrip()):]
        source = unescape(data.strip())
        translated = gettext(source)
        self.parts.append(data if translated == source else
                          leading + escape(translated, quote=False) + trailing)

    def handle_entityref(self, name: str) -> None:
        self.parts.append(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self.parts.append(f"&#{name};")

    def handle_comment(self, data: str) -> None:
        self.parts.append(f"<!--{data}-->")

    def handle_decl(self, decl: str) -> None:
        self.parts.append(f"<!{decl}>")

    def unknown_decl(self, data: str) -> None:
        self.parts.append(f"<![{data}]>")


def translate_static_markup(value: str) -> Markup:
    """Called only for literal Jinja template data, never rendered variables."""
    if get_locale() == DEFAULT_LOCALE or not value:
        return Markup(value)
    parser = _StaticMarkupTranslator()
    try:
        parser.feed(value)
        parser.close()
        return Markup("".join(parser.parts))
    except Exception:
        # A malformed template fragment must never prevent page rendering.
        return Markup(value)


class _TranslateTemplateData(NodeTransformer):
    def visit_TemplateData(self, node: nodes.TemplateData) -> nodes.Node:
        translated = nodes.Filter(nodes.Const(node.data), "cf_static", [], [], None, None)
        return translated.set_lineno(node.lineno)

    def visit_Call(self, node: nodes.Call) -> nodes.Node:
        node = self.generic_visit(node)
        if (isinstance(node.node, nodes.Getattr) and node.node.attr == "strftime" and len(node.args) == 1
                and isinstance(node.args[0], nodes.Const) and isinstance(node.args[0].value, str)):
            return nodes.Call(nodes.Name("cf_strftime", "load"), [node.node.node, *node.args], node.kwargs,
                              node.dyn_args, node.dyn_kwargs).set_lineno(node.lineno)
        return node

    def visit_List(self, node: nodes.List) -> nodes.Node:
        node = self.generic_visit(node)
        values = [child.value for child in node.items if isinstance(child, nodes.Const)]
        day_names = _WEEKDAYS | _SHORT_WEEKDAYS
        if (values and len(values) == len(node.items) and any(value in day_names for value in values)
                and all(value == "" or value in day_names for value in values)):
            node.items = [nodes.Call(nodes.Name("gettext", "load"), [child], [], None, None).set_lineno(child.lineno)
                          if isinstance(child, nodes.Const) and child.value in day_names else child
                          for child in node.items]
        return node


def localized_strftime(value, format_string: str) -> str:
    """Format a date without changing its timezone, translating only names."""
    if get_locale() != "tr" or not isinstance(format_string, str):
        return value.strftime(format_string)
    long_days = ("Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar")
    short_days = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")
    long_months = ("Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos",
                   "Eylül", "Ekim", "Kasım", "Aralık")
    short_months = ("Oca", "Şub", "Mar", "Nis", "May", "Haz", "Tem", "Ağu", "Eyl", "Eki", "Kas", "Ara")
    replacements = {
        "A": long_days[value.weekday()], "a": short_days[value.weekday()],
        "B": long_months[value.month - 1], "b": short_months[value.month - 1],
    }
    markers = {key: f"\x01CFI18N{key}\x02" for key in replacements}
    protected = re.sub(r"%([aAbB])", lambda match: markers[match.group(1)], format_string)
    result = value.strftime(protected)
    for key, marker in markers.items():
        result = result.replace(marker, replacements[key])
    return result


def install_template_translation(environment) -> None:
    """Wrap template literal nodes while leaving every dynamic expression intact."""
    environment.filters["cf_static"] = translate_static_markup
    environment.globals["cf_strftime"] = localized_strftime
    environment.globals["_" ] = gettext
    environment.globals["gettext"] = gettext
    environment.filters["translate_label"] = gettext
    if getattr(environment, "_campusflow_i18n_installed", False):
        return
    original_parse = environment._parse

    def parse(source, name=None, filename=None):
        tree = original_parse(source, name=name, filename=filename)
        return _TranslateTemplateData().visit(tree)

    environment._parse = parse
    environment._campusflow_i18n_installed = True


def _safe_next(value: str | None) -> str:
    if not value:
        return request.referrer if request.referrer and urlsplit(request.referrer).netloc == request.host else "/"
    parsed = urlsplit(value)
    if parsed.scheme or parsed.netloc or not value.startswith("/") or value.startswith("//") or "\\" in value:
        return "/"
    return value


def _selector(next_url: str, locale: str, *, login: bool) -> str:
    label = gettext("Language", locale)
    apply = gettext("Apply language", locale)
    english = gettext("English", locale)
    turkish = gettext("Türkçe", locale)
    target = escape(next_url, quote=True)
    css_class = "cf-language-switcher cf-language-switcher-login" if login else "cf-language-switcher"
    return (
        f'<form class="{css_class}" action="/language" method="get" aria-label="{escape(label, quote=True)}">'
        f'<label for="cf-language">{escape(label)}</label>'
        '<select id="cf-language" name="language">'
        f'<option value="en"{" selected" if locale == "en" else ""}>{escape(english)}</option>'
        f'<option value="tr"{" selected" if locale == "tr" else ""}>{escape(turkish)}</option>'
        '</select>'
        f'<input type="hidden" name="next" value="{target}">'
        f'<button type="submit">{escape(apply)}</button>'
        '</form>'
    )


def init_i18n(app) -> None:
    install_template_translation(app.jinja_env)

    @app.get("/language", endpoint="select_language")
    def select_language():
        language = request.args.get("language", DEFAULT_LOCALE).strip().lower()
        if language not in SUPPORTED_LOCALES:
            language = DEFAULT_LOCALE
        response = redirect(_safe_next(request.args.get("next")), code=303)
        response.set_cookie(LANGUAGE_COOKIE, language, max_age=60 * 60 * 24 * 365,
                            secure=request.is_secure, httponly=True, samesite="Lax", path="/")
        return response

    @app.get("/language/catalog/<locale>.js", endpoint="translation_catalog")
    def translation_catalog(locale):
        if locale not in SUPPORTED_LOCALES:
            return "Not found", 404
        messages = json.dumps(_catalog(locale), ensure_ascii=True, separators=(",", ":")).replace("<", "\\u003c")
        response = Response("window.CampusFlowI18n=window.CampusFlowI18n||{};window.CampusFlowI18n.messages="
                            + messages + ";", mimetype="application/javascript")
        response.headers["Cache-Control"] = "public, max-age=3600"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.after_request
    def add_language_controls(response):
        if response.mimetype != "text/html" or response.is_streamed:
            return response
        try:
            body = response.get_data(as_text=True)
            locale = get_locale()
            next_url = request.full_path.removesuffix("?")
            selector = _selector(next_url, locale, login=request.path == "/login")
            if request.path == "/login" and 'class="login-footer"' in body:
                body = body.replace('<footer class="login-footer">', selector + '<footer class="login-footer">', 1)
            elif 'class="account-menu-panel"' in body:
                body = body.replace('<div class="account-menu-panel">',
                                    '<div class="account-menu-panel">' + selector, 1)
            css = '<link rel="stylesheet" href="/static/i18n.css">'
            js = '<script src="/static/i18n.js" defer></script>'
            if "</head>" in body and "/static/i18n.css" not in body:
                catalog_script = (f'<script src="/language/catalog/{locale}.js"></script>' if locale == "tr" else "")
                body = body.replace("</head>", css + catalog_script + "</head>", 1)
            if "</body>" in body and "/static/i18n.js" not in body:
                bootstrap = ("<script>window.CampusFlowI18n=window.CampusFlowI18n||{};window.CampusFlowI18n.locale="
                             + json.dumps(locale) + ";window.CampusFlowI18n.messages=window.CampusFlowI18n.messages||{};"
                             + "window.CampusFlowI18n.t=function(k){var v=this.messages[k];if(v===undefined){var q=String(k).toLocaleLowerCase('en-US');for(var n in this.messages){if(n.toLocaleLowerCase('en-US')===q){v=this.messages[n];break;}}}return v===undefined?k:v;};"
                             + "window.CampusFlowI18n.format=function(k,v){return this.t(k).replace(/\\{(\\w+)\\}/g,function(m,n){return Object.prototype.hasOwnProperty.call(v||{},n)?v[n]:m;});};"
                             + "window.CampusFlowI18n.formatDate=function(v,o){var s=String(v),d=/^\\d{4}-\\d{2}-\\d{2}$/.test(s)?new Date(s+'T12:00:00Z'):new Date(v);return new Intl.DateTimeFormat(this.locale==='tr'?'tr-TR':'en-US',o||{dateStyle:'medium'}).format(d);};"
                             + "window.CampusFlowI18n.formatNumber=function(v,o){return new Intl.NumberFormat(this.locale==='tr'?'tr-TR':'en-US',o||{}).format(v);};"
                             + "window.CampusFlowI18n.normalizeSearch=function(v){var s=String(v);if(this.locale==='tr')s=s.replace(/I/g,'ı').replace(/İ/g,'i');return s.toLocaleLowerCase(this.locale==='tr'?'tr-TR':'en-US').normalize('NFD').replace(/\\p{M}/gu,'');};</script>")
                body = body.replace("</body>", bootstrap + js + "</body>", 1)
            response.set_data(body)
            response.headers["Content-Language"] = locale
            response.vary.add("Cookie")
        except (RuntimeError, UnicodeError, ValueError):
            return response
        return response

