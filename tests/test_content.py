from scanner.content import extract_article_text

HTML = """
<html><head><style>p { color: red }</style>
<script>var p = "<p>not this</p>";</script></head>
<body>
<nav><p>Menu item</p></nav>
<article>
<p>First real paragraph about a   new product line.</p>
<p>Second paragraph with demand details.</p>
</article>
<script>trackPageview("<p>ignored</p>");</script>
</body></html>
"""


def test_extracts_paragraph_text():
    text = extract_article_text(HTML, max_chars=500)
    assert "First real paragraph about a new product line." in text
    assert "Second paragraph with demand details." in text


def test_ignores_script_and_style():
    text = extract_article_text(HTML, max_chars=500)
    assert "not this" not in text
    assert "ignored" not in text
    assert "color" not in text


def test_respects_max_chars():
    assert len(extract_article_text(HTML, max_chars=40)) <= 40


def test_garbage_input_returns_string():
    assert isinstance(extract_article_text("<<<%%% not html", 100), str)
