"""Checks a built apl.quest site against its sources in docs/.

Build the site, then run from the repository root:

    zensical build --clean
    python -m unittest CI/test_site.py

SITE_DIR selects a different build directory (default: site/). Run the
tests with the Python that has Zensical installed: the colour-mode toggles
are compared with the icons of its theme.
"""

import importlib.util
import json
import os
import re
import unittest
from functools import cache
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent.parent
DOCS = ROOT / "docs"
# The site's public origin, as recorded in docs/CNAME.
ORIGIN = "https://" + (DOCS / "CNAME").read_text(encoding="utf-8").strip() + "/"
SITE = Path(os.environ.get("SITE_DIR", ROOT / "site")).resolve()
CONFIG = (ROOT / "mkdocs.yml").read_text(encoding="utf-8")
SITE_NAME = re.search(r"^site_name:\s*(.+?)\s*$", CONFIG, re.MULTILINE).group(1)
# The class of the year prefix in problem titles, hidden in the sidebar.
YEAR_CLASS = "yr"
NAV_SPANS = CONFIG.count(f"<span class={YEAR_CLASS}>")

SCRIPTS = ["dyalog-run.js", "lb.js", "matomo.js", "track-test-buttons.js"]

# Zensical's default colour modes, as `zensical new` writes them, in toggle
# order: each mode's media query, its toggle's name (naming the mode that a
# click switches to) and the theme icon the toggle shows.
COLOUR_MODES = [
    ("(prefers-color-scheme)", "Switch to light mode", "lucide/sun-moon"),
    ("(prefers-color-scheme: light)", "Switch to dark mode", "lucide/sun"),
    ("(prefers-color-scheme: dark)", "Switch to system preference", "lucide/moon"),
]
# The scheme of each mode that sets one; the system mode follows the reader's.
COLOUR_SCHEMES = {
    "(prefers-color-scheme: light)": "default",
    "(prefers-color-scheme: dark)": "slate",
}

FRONT_MATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n", re.DOTALL)
FIELD = re.compile(r'^(\w+):\s*"(.*)"\s*$', re.MULTILINE)
FENCE = re.compile(r"^\s*(```|~~~)", re.MULTILINE)
MARKUP_CLASS = re.compile(r"""\bclass=(?:"([^"]*)"|'([^']*)'|([^\s"'>]+))""")
# A class name in selector position: followed by "{" before any ";", "{" or
# "}". The character before the dot rules out property access, spread and
# optional chaining in scripts; it also skips the second class of a compound
# such as ".s.x", which is covered while the first class is found.
SELECTOR_CLASS = re.compile(r"(?<![\w$)\].?-])\.(-?[_a-zA-Z][\w-]*)(?=[^{};]*\{)")

# Search index locations differ between generators: MkDocs writes
# search/search_index.json with "docs", Zensical writes search.json with "items".
SEARCH_INDEXES = [("search.json", "items"), ("search/search_index.json", "docs")]

URL_ATTRIBUTES = {"a": "href", "img": "src", "link": "href", "script": "src"}
# Attributes that name an element for assistive technology.
LABEL_ATTRIBUTES = ("alt", "aria-label", "title")
# The start of an HTML tag, as opposed to a "<" in text such as "x < y".
TAG = re.compile(r"</?[A-Za-z!]")
# A video frame written as HTML inside a script, for click-to-load embeds.
SCRIPTED_FRAME_TITLE = re.compile(r'<iframe\b[^>]*\btitle="([^"]*)"')

VOID = {
    "area",
    "base",
    "br",
    "col",
    "embed",
    "hr",
    "img",
    "input",
    "link",
    "meta",
    "source",
    "track",
    "wbr",
}


class Element:
    def __init__(self, tag, attrs, parent):
        self.tag = tag
        self.attrs = {name: value or "" for name, value in attrs}
        self.parent = parent
        self.children = []

    @property
    def classes(self):
        return self.attrs.get("class", "").split()

    def iter(self):
        yield self
        for child in self.children:
            if isinstance(child, Element):
                yield from child.iter()

    def ancestors(self):
        node = self.parent
        while node is not None:
            yield node
            node = node.parent

    def own_text(self):
        return "".join(child for child in self.children if isinstance(child, str))

    def text(self):
        return "".join(
            child if isinstance(child, str) else child.text() for child in self.children
        )


class TreeBuilder(HTMLParser):
    """Builds an Element tree; an end tag closes the nearest open match."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Element("#document", [], None)
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        element = Element(tag, attrs, self.stack[-1])
        self.stack[-1].children.append(element)
        if tag not in VOID:
            self.stack.append(element)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(Element(tag, attrs, self.stack[-1]))

    def handle_endtag(self, tag):
        for depth in range(len(self.stack) - 1, 0, -1):
            if self.stack[depth].tag == tag:
                del self.stack[depth:]
                return

    def handle_data(self, data):
        self.stack[-1].children.append(data)


def visible(path):
    """MkDocs and Zensical skip files inside dot-directories."""
    return not any(part.startswith(".") for part in path.parts)


def sources():
    return sorted(
        path.relative_to(DOCS)
        for path in DOCS.rglob("*.md")
        if visible(path.relative_to(DOCS))
    )


def static_files():
    return sorted(
        path.relative_to(DOCS)
        for path in DOCS.rglob("*")
        if path.is_file() and path.suffix != ".md" and visible(path.relative_to(DOCS))
    )


def page_path(source):
    """docs/index.md is site/index.html; docs/2023/1.md is site/2023/1/index.html."""
    stem = source.with_suffix("")
    if stem.name == "index":
        return SITE / stem.parent / "index.html"
    return SITE / stem / "index.html"


def page_location(source):
    """The page's URL relative to the site root: '' or '2023/1/'."""
    directory = page_path(source).parent.relative_to(SITE).as_posix()
    return "" if directory == "." else directory + "/"


@cache
def markdown(source):
    return (DOCS / source).read_text(encoding="utf-8")


@cache
def front_matter(source):
    match = FRONT_MATTER.match(markdown(source))
    return dict(FIELD.findall(match.group(1))) if match else {}


def problem_sources():
    return [source for source in sources() if "submitSolution" in markdown(source)]


@cache
def parse(path):
    builder = TreeBuilder()
    builder.feed(path.read_text(encoding="utf-8"))
    builder.close()
    return builder.root


def document(source):
    return parse(page_path(source))


def elements(root, tag, **attrs):
    return [
        element
        for element in root.iter()
        if element.tag == tag
        and all(element.attrs.get(name) == value for name, value in attrs.items())
    ]


def resolve(page, url):
    """The built file a same-site URL in a page refers to, or None for other sites.

    Root-absolute URLs resolve from the site root, relative URLs from the
    page's directory; a directory resolves to its index.html.
    """
    parts = urlsplit(url)
    if parts.scheme or parts.netloc or not parts.path:
        return None
    path = unquote(parts.path)
    if path.startswith("/"):
        target = SITE / path.lstrip("/")
    else:
        target = page.parent / path
    target = target.resolve()
    if target.is_dir():
        target = target / "index.html"
    return target


def built(target):
    return target is not None and target.is_relative_to(SITE) and target.is_file()


HOME = Path("index.md")


def markup_classes(html):
    return {
        name
        for groups in MARKUP_CLASS.findall(html)
        for name in "".join(groups).split()
    }


def search_indexes():
    return [
        (SITE / name, key) for name, key in SEARCH_INDEXES if (SITE / name).is_file()
    ]


def theme_stylesheets():
    return [
        resolve(page_path(HOME), element.attrs["href"])
        for element in elements(document(HOME), "link", rel="stylesheet")
        if "/stylesheets/" in element.attrs.get("href", "")
    ]


def theme_bundles():
    return [
        resolve(page_path(HOME), element.attrs["src"])
        for element in elements(document(HOME), "script")
        if re.search(r"/javascripts/bundle\b[^/]*\.js$", element.attrs.get("src", ""))
    ]


def colour_toggles(root):
    return [
        element
        for element in elements(root, "input")
        if "data-md-color-media" in element.attrs
    ]


def drawing(root):
    """An SVG's drawing: its descendants' tags and attributes, in order."""
    svgs = elements(root, "svg")
    if len(svgs) != 1:
        return None
    return [
        (element.tag, sorted(element.attrs.items()))
        for element in svgs[0].iter()
        if element is not svgs[0]
    ]


@cache
def theme_icon(name):
    """The drawing of an icon shipped with the installed Zensical theme."""
    theme = importlib.util.find_spec("zensical_ui")
    if theme is None:
        raise RuntimeError("the Zensical theme (zensical_ui) is not installed")
    icons = Path(theme.submodule_search_locations[0]) / "templates" / ".icons"
    return drawing(parse(icons / f"{name}.svg"))


def theme_scripts():
    """Every script in the theme bundle's directory tree, workers included."""
    return sorted(
        path for bundle in theme_bundles() for path in bundle.parent.rglob("*.js")
    )


class BuiltSite(unittest.TestCase):
    def test_builds_exactly_one_page_per_markdown_source(self):
        expected = sorted(
            str(page_path(source).relative_to(SITE)) for source in sources()
        )
        pages = sorted(str(path.relative_to(SITE)) for path in SITE.rglob("index.html"))
        self.assertEqual(pages, expected)

    def test_sets_the_html_title_from_front_matter(self):
        for source in sources():
            with self.subTest(page=str(source)):
                titles = [
                    element.text() for element in elements(document(source), "title")
                ]
                expected = f"{front_matter(source)['title']} - {SITE_NAME}"
                self.assertEqual(titles, [expected])

    def test_emits_open_graph_tags_from_front_matter(self):
        for source in sources():
            meta = front_matter(source)
            for key in ("title", "description", "image"):
                with self.subTest(page=str(source), tag=f"og:{key}"):
                    contents = [
                        element.attrs.get("content")
                        for element in elements(
                            document(source), "meta", property=f"og:{key}"
                        )
                    ]
                    self.assertEqual(contents, [meta[key]])

    def test_emits_the_page_url_as_the_open_graph_url(self):
        for source in sources():
            with self.subTest(page=str(source)):
                contents = [
                    element.attrs.get("content")
                    for element in elements(document(source), "meta", property="og:url")
                ]
                self.assertEqual(contents, [ORIGIN + page_location(source)])

    def test_emits_one_canonical_link_to_the_page_url(self):
        # The address to index is the directory URL each page is served at.
        # Front matter url values lack its trailing slash, which the host
        # redirects, or name addresses that do not exist.
        for source in sources():
            with self.subTest(page=str(source)):
                hrefs = [
                    element.attrs.get("href")
                    for element in elements(document(source), "link", rel="canonical")
                ]
                self.assertEqual(hrefs, [ORIGIN + page_location(source)])

    def test_renders_html_in_navigation_titles_as_markup(self):
        # Navigation titles appear in the sidebar and in the previous/next
        # footer. Escaped markup inside attributes such as aria-label is not
        # displayed, so only text nodes are checked.
        for source in sources():
            with self.subTest(page=str(source)):
                in_navigation = [
                    element
                    for element in document(source).iter()
                    if any(
                        {"md-nav", "md-footer"} & set(ancestor.classes)
                        for ancestor in element.ancestors()
                    )
                ]
                spans = [
                    element
                    for element in in_navigation
                    if element.tag == "span" and YEAR_CLASS in element.classes
                ]
                escaped = [
                    element
                    for element in in_navigation
                    if "<span" in element.own_text()
                ]
                self.assertGreaterEqual(len(spans), NAV_SPANS)
                self.assertEqual(escaped, [])

    def test_renders_the_copyright_notice_as_markup(self):
        for source in sources():
            with self.subTest(page=str(source)):
                links = [
                    element
                    for element in elements(
                        document(source), "a", href="https://dyalog.com"
                    )
                    if any(
                        "md-copyright" in ancestor.classes
                        for ancestor in element.ancestors()
                    )
                ]
                self.assertEqual(len(links), 1)

    def test_labels_elements_with_text_only(self):
        # An accessible name is read out as text, so markup in it, such as
        # the year span of a navigation title, is announced tag by tag.
        for source in sources():
            with self.subTest(page=str(source)):
                root = document(source)
                labels = [
                    element.attrs[name]
                    for element in root.iter()
                    for name in LABEL_ATTRIBUTES
                    if name in element.attrs
                ]
                labels += [
                    title
                    for script in elements(root, "script")
                    for title in SCRIPTED_FRAME_TITLE.findall(script.own_text())
                ]
                self.assertEqual([label for label in labels if TAG.search(label)], [])

    def test_uses_the_classic_theme_stylesheet(self):
        for source in sources():
            with self.subTest(page=str(source)):
                classic = [
                    resolve(page_path(source), element.attrs.get("href"))
                    for element in elements(document(source), "link", rel="stylesheet")
                    if re.search(
                        r"assets/stylesheets/classic/main\b", element.attrs.get("href")
                    )
                ]
                self.assertEqual(len(classic), 1)
                self.assertTrue(built(classic[0]), classic[0])

    def test_links_the_site_stylesheet_on_every_page(self):
        for source in sources():
            with self.subTest(page=str(source)):
                linked = {
                    resolve(page_path(source), element.attrs.get("href"))
                    for element in elements(document(source), "link", rel="stylesheet")
                }
                self.assertIn(SITE / "css" / "main.css", linked)

    def test_loads_the_site_scripts_on_every_page(self):
        for source in sources():
            loaded = {
                resolve(page_path(source), element.attrs["src"])
                for element in elements(document(source), "script")
                if "src" in element.attrs
            }
            for script in SCRIPTS:
                with self.subTest(page=str(source), script=script):
                    self.assertIn(SITE / "scripts" / script, loaded)

    def test_requests_no_google_fonts(self):
        for source in sources():
            with self.subTest(page=str(source)):
                self.assertNotRegex(
                    page_path(source).read_text(encoding="utf-8"),
                    r"fonts\.(googleapis|gstatic)\.com",
                )

    def test_offers_the_system_light_and_dark_colour_modes(self):
        for source in sources():
            with self.subTest(page=str(source)):
                toggles = colour_toggles(document(source))
                self.assertEqual(
                    [
                        (
                            toggle.attrs["data-md-color-media"],
                            toggle.attrs.get("aria-label"),
                        )
                        for toggle in toggles
                    ],
                    [(media, name) for media, name, _ in COLOUR_MODES],
                )
                self.assertEqual(
                    {
                        toggle.attrs["data-md-color-media"]: toggle.attrs.get(
                            "data-md-color-scheme"
                        )
                        for toggle in toggles
                        if toggle.attrs["data-md-color-media"] in COLOUR_SCHEMES
                    },
                    COLOUR_SCHEMES,
                )

    def test_shows_the_theme_icon_of_each_colour_mode_on_its_toggle(self):
        for source in sources():
            with self.subTest(page=str(source)):
                labels = {
                    element.attrs.get("title"): drawing(element)
                    for element in elements(document(source), "label")
                    if element.attrs.get("for", "").startswith("__palette_")
                }
                self.assertEqual(
                    labels, {name: theme_icon(icon) for _, name, icon in COLOUR_MODES}
                )

    def test_applies_the_custom_colours_in_every_colour_mode(self):
        for source in sources():
            with self.subTest(page=str(source)):
                root = document(source)
                bodies = elements(root, "body")
                self.assertEqual(len(bodies), 1)
                for element in [*bodies, *colour_toggles(root)]:
                    self.assertEqual(
                        (
                            element.attrs.get("data-md-color-primary"),
                            element.attrs.get("data-md-color-accent"),
                        ),
                        ("custom", "custom"),
                    )

    def test_enables_instant_navigation(self):
        for source in sources():
            with self.subTest(page=str(source)):
                configs = elements(document(source), "script", id="__config")
                self.assertEqual(len(configs), 1)
                self.assertIn(
                    "navigation.instant", json.loads(configs[0].text())["features"]
                )

    def test_keeps_the_test_harness_on_every_problem_page(self):
        problems = problem_sources()
        self.assertGreater(len(problems), 0)
        for source in problems:
            with self.subTest(page=str(source)):
                root = document(source)
                inputs = elements(root, "input", id="p_Input")
                outputs = [
                    element
                    for element in root.iter()
                    if element.attrs.get("id") == "p_Output"
                ]
                buttons = [
                    element
                    for element in elements(root, "button")
                    if "submitSolution" in element.attrs.get("onclick", "")
                ]
                # Instant navigation re-runs only the scripts inside the
                # container component, so testCases must be defined there to
                # follow the reader from problem to problem.
                scripts = [
                    element
                    for element in elements(root, "script")
                    if "src" not in element.attrs
                    and re.search(r"\btestCases\s*=", element.text())
                    and any(
                        ancestor.attrs.get("data-md-component") == "container"
                        for ancestor in element.ancestors()
                    )
                ]
                self.assertEqual(len(inputs), 1)
                self.assertEqual(len(outputs), 1)
                self.assertEqual(len(buttons), 1)
                self.assertEqual(len(scripts), 1)

    def test_resolves_every_same_site_url_to_a_built_file(self):
        for source in sources():
            page = page_path(source)
            urls = [
                element.attrs[URL_ATTRIBUTES[element.tag]]
                for element in document(source).iter()
                if URL_ATTRIBUTES.get(element.tag) in element.attrs
            ]
            for url in urls:
                target = resolve(page, url)
                if target is None:
                    continue
                with self.subTest(page=str(source), url=url):
                    self.assertTrue(built(target), target)

    def test_renders_fenced_code_blocks_without_syntax_highlighting(self):
        fenced = [source for source in sources() if FENCE.search(markdown(source))]
        self.assertGreater(len(fenced), 0)
        for source in fenced:
            with self.subTest(page=str(source)):
                blocks = [
                    element
                    for element in elements(document(source), "code")
                    if element.parent.tag == "pre"
                ]
                highlighted = [
                    block
                    for block in blocks
                    if any(isinstance(child, Element) for child in block.children)
                ]
                self.assertGreater(len(blocks), 0)
                self.assertEqual(highlighted, [])

    def test_never_nests_a_code_block_inside_a_paragraph(self):
        # <pre> cannot appear inside <p>: browsers end the paragraph at the
        # block and turn its closing tag into an empty paragraph.
        for source in sources():
            with self.subTest(page=str(source)):
                nested = [
                    element
                    for element in elements(document(source), "pre")
                    if any(ancestor.tag == "p" for ancestor in element.ancestors())
                ]
                self.assertEqual(nested, [])

    def test_ships_a_theme_bundle_that_exposes_the_alert_subject(self):
        bundles = theme_bundles()
        self.assertEqual(len(bundles), 1)
        self.assertTrue(built(bundles[0]), bundles[0])
        self.assertRegex(
            bundles[0].read_text(encoding="utf-8"), r"\bwindow\.alert\$\s*="
        )

    def test_indexes_no_markup_with_a_class_the_theme_styles(self):
        # Search results show indexed titles, breadcrumb paths and excerpts as
        # HTML, including the markup in navigation titles. Zensical renders
        # them inside the search dialog's shadow root, where only the
        # stylesheet embedded in its scripts applies and its class names are
        # minified to single letters; page styles cannot reach in to undo a
        # shared class. Every theme script is scanned, wherever the dialog's
        # stylesheet is bundled.
        indexes = search_indexes()
        self.assertEqual(len(indexes), 1)
        path, key = indexes[0]
        indexed = set()
        for entry in json.loads(path.read_text(encoding="utf-8"))[key]:
            for value in entry.values():
                for text in value if isinstance(value, list) else [value]:
                    if isinstance(text, str):
                        indexed |= markup_classes(text)
        stylesheets = theme_stylesheets()
        scripts = theme_scripts()
        self.assertGreater(len(stylesheets), 0)
        self.assertEqual(len(theme_bundles()), 1)
        theme = set()
        for asset in stylesheets + scripts:
            self.assertTrue(built(asset), asset)
            theme |= set(SELECTOR_CLASS.findall(asset.read_text(encoding="utf-8")))
        self.assertIn("md-nav", theme)
        self.assertEqual(sorted(indexed & theme), [])

    def test_indexes_every_page_for_search(self):
        indexes = search_indexes()
        self.assertEqual(len(indexes), 1)
        path, key = indexes[0]
        entries = json.loads(path.read_text(encoding="utf-8"))[key]
        locations = {entry["location"].split("#")[0] for entry in entries}
        self.assertEqual(locations, {page_location(source) for source in sources()})

    def test_copies_every_static_file_unchanged(self):
        for path in static_files():
            with self.subTest(file=str(path)):
                target = SITE / path
                self.assertTrue(target.is_file())
                self.assertEqual(target.read_bytes(), (DOCS / path).read_bytes())

    def test_serves_a_404_page_whose_urls_resolve_at_any_depth(self):
        # The host serves 404.html in place of any missing URL, so its
        # same-site URLs must not depend on the requested path.
        page = SITE / "404.html"
        self.assertTrue(page.is_file())
        urls = [
            element.attrs[URL_ATTRIBUTES[element.tag]]
            for element in parse(page).iter()
            if URL_ATTRIBUTES.get(element.tag) in element.attrs
        ]
        local = [url for url in urls if resolve(page, url) is not None]
        self.assertGreater(len(local), 0)
        for url in local:
            with self.subTest(url=url):
                self.assertTrue(url.startswith("/"))
                self.assertTrue(built(resolve(page, url)), url)

    def test_lists_every_page_in_the_sitemap_by_its_url(self):
        sitemap = SITE / "sitemap.xml"
        self.assertTrue(sitemap.is_file())
        namespace = "{http://www.sitemaps.org/schemas/sitemap/0.9}"
        locations = [
            (element.text or "").strip()
            for element in ElementTree.parse(sitemap).iter(namespace + "loc")
        ]
        self.assertEqual(
            sorted(locations),
            sorted(ORIGIN + page_location(source) for source in sources()),
        )


if __name__ == "__main__":
    unittest.main()
