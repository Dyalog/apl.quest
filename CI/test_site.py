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

# A line of APL input, indented by six spaces as in a session; every other
# line of an example is output.
INPUT_LINE = re.compile(r"^ {6}\S")
# The class of code blocks that Pygments colours as APL.
APL_BLOCK = "language-APL"
# Lines that start at six spaces without being APL input.
NOT_INPUT = {
    "2015/10.md": ["      1 8 28 56 70 56 28 8 1"],  # a row of Pascal's triangle
    "2022/5.md": ["      ⎕⎕⎕⎕"],  # a row of the staircase
    "2023/6.md": ["      key1=value1;key2=value2"],  # the data format
}
# Colours of the APL lexer's token classes, light then dark, from the Nord
# scheme of Ride, Dyalog's IDE (src/prf_col.js in Dyalog/ride), by its token
# groups. Frost and Aurora are the same in both modes, as Nord prescribes;
# plain text and names use Polar Night in light mode, as in Nord's bright
# designs.
PLAIN = ("#2e3440", "#eceff4")
APL_TOKEN_COLOURS = {
    "o": ("#81a1c1", "#81a1c1"),  # primitive functions (Ride: fn)
    "na": ("#88c0d0", "#88c0d0"),  # primitive operators (op1)
    "kd": ("#88c0d0", "#88c0d0"),  # ← and → (asgn)
    "kt": ("#5e81ac", "#5e81ac"),  # { } (cubr)
    "sr": ("#81a1c1", "#81a1c1"),  # [ ] and ; (sqbr, semi)
    "m": ("#b48ead", "#b48ead"),  # numbers (num)
    "no": ("#b48ead", "#b48ead"),  # ⍬ (zld)
    "s1": ("#a3be8c", "#a3be8c"),  # 'text' (str)
    "s2": ("#a3be8c", "#a3be8c"),  # "text" (str)
    "nf": ("#ebcb8b", "#ebcb8b"),  # ⎕ names (quad)
    "vg": ("#ebcb8b", "#ebcb8b"),  # ⎕ and ⍞ (quad)
    "nv": ("#434c5e", "#d8dee9"),  # names (var)
    "c1": ("#616e88", "#616e88"),  # comments (com)
    "p": PLAIN,  # ( ) and ⋄ (par)
    "bp": PLAIN,  # ⍺ ⍵ ∇ and : (dfn)
}
# Page and answer field backgrounds, light then dark: white for the most
# contrast with Nord's colours in light mode, and Nord's base (nord0) and
# elevated (nord1) shades in dark mode.
PAGE_BACKGROUND = ("#ffffff", "#2e3440")
ANSWER_FIELD_BACKGROUND = ("#eceff4", "#3b4252")
# Nord's colours for highlighting text, light then dark: nord5 in bright
# designs and nord2 in dark ones.
MARK_COLOUR = ("#e5e9f0", "#434c5e")
# Classes that mark text as APL, which is shown in the code font.
APL_CLASSES = {"APL", "language-APL"}
CODE_FONT = "SAX2"
# Elements that the theme sets in the code font.
CODE_ELEMENTS = {"code", "kbd", "pre"}
# Selectors that set each colour scheme's custom properties in main.css.
SCHEME_SCOPES = {
    "light": [":root > *"],
    "dark": [":root > *", '[data-md-color-scheme="slate"]'],
}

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


def code_lines(root):
    """(coloured, line) for each line of each code block, coloured meaning
    inside a block that Pygments coloured as APL."""
    for pre in elements(root, "pre"):
        coloured = any(APL_BLOCK in ancestor.classes for ancestor in pre.ancestors())
        for line in pre.text().removesuffix("\n").split("\n"):
            yield coloured, line


def stylesheet_rules(path):
    """(selectors, declarations) for each rule of a stylesheet, in order."""
    css = re.sub(r"/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.DOTALL)
    for selectors, body in re.findall(r"([^{}]*)\{([^{}]*)\}", css):
        declarations = {}
        for declaration in body.split(";"):
            name, colon, value = declaration.partition(":")
            if colon:
                declarations[name.strip()] = value.strip()
        yield [selector.strip() for selector in selectors.split(",")], declarations


def site_value(selector, prop, scheme):
    """The value that docs/css/main.css gives a property of a selector in a
    colour scheme, following custom properties.

    Rules for the selector apply in both schemes, and rules for it within the
    slate scheme override them in dark mode. Custom properties are set on
    `:root > *` for every scheme and on the slate scheme for dark mode. Of
    equally specific rules, the last wins.
    """
    rules = list(stylesheet_rules(DOCS / "css" / "main.css"))
    targets = [selector]
    if scheme == "dark":
        targets.append(f'[data-md-color-scheme="slate"] {selector}')
    value = None
    for target in targets:
        for selectors, declarations in rules:
            if target in selectors and prop in declarations:
                value = declarations[prop]
    variable = re.fullmatch(r"var\((--[\w-]+)\)", value or "")
    if variable:
        value = scheme_property(variable.group(1), scheme)
    return value and value.lower()


def scheme_property(name, scheme):
    """The value docs/css/main.css gives a custom property in a scheme."""
    value = None
    for selectors, declarations in stylesheet_rules(DOCS / "css" / "main.css"):
        if set(selectors) & set(SCHEME_SCOPES[scheme]):
            value = declarations.get(name, value)
    return value and value.lower()


def code_font_classes():
    """The classes to which docs/css/main.css gives the code font."""
    classes = set()
    for selectors, declarations in stylesheet_rules(DOCS / "css" / "main.css"):
        family = declarations.get("font-family", "").split(",")[0].strip(" \"'")
        if family == CODE_FONT:
            classes |= {s[1:] for s in selectors if re.fullmatch(r"\.[\w-]+", s)}
    return classes


def in_code_element(element):
    """Whether an element is, contains or is inside a code element."""
    related = [element, *element.ancestors(), *element.iter()]
    return any(other.tag in CODE_ELEMENTS for other in related)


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

    def test_indents_every_call_of_your_function_by_six_spaces(self):
        for source in sources():
            with self.subTest(page=str(source)):
                misplaced = [
                    line
                    for _, line in code_lines(document(source))
                    if "your_function" in line and not INPUT_LINE.match(line)
                ]
                self.assertEqual(misplaced, [])

    def test_colours_every_line_of_apl_input(self):
        for source in sources():
            with self.subTest(page=str(source)):
                exempt = NOT_INPUT.get(source.as_posix(), [])
                plain = [
                    line
                    for coloured, line in code_lines(document(source))
                    if INPUT_LINE.match(line)
                    and line.rstrip() not in exempt
                    and not coloured
                ]
                self.assertEqual(plain, [])

    def test_leaves_every_other_line_of_code_uncoloured(self):
        for source in sources():
            with self.subTest(page=str(source)):
                exempt = NOT_INPUT.get(source.as_posix(), [])
                coloured = [
                    line
                    for coloured, line in code_lines(document(source))
                    if coloured
                    and line.strip()
                    and (not INPUT_LINE.match(line) or line.rstrip() in exempt)
                ]
                self.assertEqual(coloured, [])

    def test_recognises_every_token_of_apl_input(self):
        for source in sources():
            with self.subTest(page=str(source)):
                errors = [
                    element.text()
                    for element in elements(document(source), "span")
                    if "err" in element.classes
                    and any(APL_BLOCK in a.classes for a in element.ancestors())
                ]
                self.assertEqual(errors, [])

    def test_colours_each_kind_of_apl_token_in_nord_colours(self):
        for scheme, index in (("light", 0), ("dark", 1)):
            with self.subTest(scheme=scheme, token="plain text"):
                self.assertEqual(
                    scheme_property("--md-code-fg-color", scheme), PLAIN[index]
                )
            for token, colours in APL_TOKEN_COLOURS.items():
                with self.subTest(scheme=scheme, token=token):
                    self.assertEqual(
                        site_value(f".{APL_BLOCK} .{token}", "color", scheme),
                        colours[index],
                    )

    def test_shows_pages_on_white_in_light_mode_and_on_nord0_in_dark_mode(self):
        for scheme, index in (("light", 0), ("dark", 1)):
            with self.subTest(scheme=scheme):
                self.assertEqual(
                    scheme_property("--md-default-bg-color", scheme),
                    PAGE_BACKGROUND[index],
                )

    def test_shows_the_answer_field_on_nord_backgrounds(self):
        for scheme, index in (("light", 0), ("dark", 1)):
            with self.subTest(scheme=scheme):
                self.assertEqual(
                    site_value("#p_Input", "background", scheme),
                    ANSWER_FIELD_BACKGROUND[index],
                )

    def test_marks_text_in_nords_highlighting_colours(self):
        for scheme, index in (("light", 0), ("dark", 1)):
            with self.subTest(scheme=scheme):
                self.assertEqual(
                    scheme_property("--md-typeset-mark-color", scheme),
                    MARK_COLOUR[index],
                )

    def test_shows_every_apl_snippet_in_the_code_font(self):
        in_code_font = code_font_classes()
        for source in sources():
            with self.subTest(page=str(source)):
                plain = [
                    element.text()
                    for element in document(source).iter()
                    if APL_CLASSES & set(element.classes)
                    and not in_code_element(element)
                    and not in_code_font & set(element.classes)
                ]
                self.assertEqual(plain, [])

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
