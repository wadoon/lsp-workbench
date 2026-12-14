import re
import unittest
from lsp_workbench.markdown import escape_html, render_markdown

class MarkdownTest(unittest.TestCase):
    def test_blocks_and_inline(self):
        html = render_markdown("# Title\n\nSome **bold** and `code <x>` and *em*.\n\n```java\nint x = 1;\n```")
        self.assertIn("<h1>Title</h1>", html)
        self.assertIn("<strong>bold</strong>", html)
        self.assertIn("<code>code &lt;x&gt;</code>", html)
        self.assertIn("<em>em</em>", html)
        self.assertIn('<pre><code class="language-java">int x = 1;</code></pre>', html)

    def test_raw_html_and_scripts_are_escaped(self):
        html = render_markdown("<script>alert(1)</script>\n\n<img src=x onerror=alert(1)>")
        self.assertNotIn("<script", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertNotIn("<img", html)

    def test_links_only_http_and_https(self):
        html = render_markdown("[ok](https://example.org) [bad](javascript:alert(1)) ![img](x.png)")
        self.assertIn('<a href="https://example.org" rel="noopener">ok</a>', html)
        self.assertNotIn("javascript:", html.replace("javascript:alert(1)", ""))
        self.assertIn("bad", html)
        self.assertNotIn("<img", html)

    def test_lists_and_none(self):
        self.assertEqual(render_markdown(None), "")
        html = render_markdown("- a\n- b")
        self.assertIn("<ul><li>a</li><li>b</li></ul>", html)
        self.assertIn("&quot;", escape_html('"'))


class MarkdownRobustnessTest(unittest.TestCase):
    ALLOWED_TAGS = {
        "p", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "code",
        "strong", "em", "ul", "ol", "li", "a", "br", "blockquote",
    }

    def test_link_url_attribute_injection_is_not_an_attribute(self):
        html = render_markdown('[x](https://example.org" onclick="alert(1))')
        self.assertNotIn("<a", html)
        self.assertNotIn("onclick", html)
        self.assertIn("x", html)

        html = render_markdown('[x](https://example.org/ "onmouseover="alert(1))')
        self.assertNotIn("<a", html)
        self.assertNotIn("onmouseover", html)
        self.assertIn("x", html)

    def test_only_http_and_https_schemes_are_linked(self):
        for url in ("/etc/passwd", "ftp://example.org/x", "JaVaScRiPt:alert(1)", "data:text/html,x"):
            with self.subTest(url=url):
                html = render_markdown(f"[label]({url}) [up](http://example.org/a?b=1&c=2)")
                self.assertIn('href="http://example.org/a?b=1&amp;c=2"', html)
                self.assertEqual(html.count("<a "), 1)
                self.assertIn("label", html)
                self.assertNotIn("]( ", html)
                self.assertNotIn("<a href=\"" + url, html)

    def test_code_fence_language_is_sanitized(self):
        html = render_markdown('```java" onload="alert(1)\nint x;\n```')
        self.assertNotIn("onload", html)
        self.assertNotIn("class=\"language-", html)
        self.assertIn("<pre><code>int x;", html)

        html = render_markdown("```c++\nint x;\n```")
        self.assertIn('<pre><code class="language-c++">int x;</code></pre>', html)

        html = render_markdown('```python title="onload=x"\nprint(1)\n```')
        self.assertIn('<pre><code class="language-python">print(1)</code></pre>', html)
        self.assertNotIn("onload", html)

    def test_ordered_and_nested_lists(self):
        html = render_markdown("1. one\n2. two")
        self.assertEqual(html, "<ol><li>one</li><li>two</li></ol>")

        html = render_markdown("- a\n  - b\n  - c\n- d")
        self.assertIn("<ul><li>a<ul><li>b</li><li>c</li></ul></li><li>d</li></ul>", html)

        html = render_markdown("- a\n  1. b\n  2. c")
        self.assertIn("<ul><li>a<ol><li>b</li><li>c</li></ol></li></ul>", html)

    def test_blockquotes_and_nesting(self):
        html = render_markdown("> quoted **bold**\n> > nested")
        self.assertIn("<blockquote>", html)
        self.assertEqual(html.count("<blockquote>"), 2)
        self.assertIn("<p>quoted <strong>bold</strong></p>", html)
        self.assertIn("<p>nested</p>", html)

        html = render_markdown("> - a\n> - b")
        self.assertIn("<blockquote><ul><li>a</li><li>b</li></ul></blockquote>", html)

    def test_unclosed_code_fence_renders_all_remaining_lines_as_code(self):
        html = render_markdown("```\n**not bold**\n<a>")
        self.assertIn("<pre><code>**not bold**\n&lt;a&gt;</code></pre>", html)
        self.assertNotIn("<strong>", html)
        self.assertNotIn("<a>", html)

    def test_code_spans_do_not_process_markdown(self):
        html = render_markdown("`**not bold** [x](https://e.org)`")
        self.assertIn("<code>**not bold** [x](https://e.org)</code>", html)
        self.assertNotIn("<strong>", html)
        self.assertNotIn("<a ", html)

    def test_images_render_no_tag_and_no_link(self):
        html = render_markdown("![alt text](https://example.org/x.png)")
        self.assertNotIn("<img", html)
        self.assertNotIn("<a ", html)
        self.assertIn("alt text", html)

    def test_headings_escape_inline_html(self):
        html = render_markdown("### <b>head</b>")
        self.assertIn("<h3>&lt;b&gt;head&lt;/b&gt;</h3>", html)

    def test_output_only_contains_whitelisted_tags(self):
        html = render_markdown(
            "<iframe src=x></iframe><style>x{}</style>\n\n"
            "# <script>h</script>\n\n> <svg onload=x>\n\n- <img src=x>"
        )
        tags = {tag.lower() for tag in re.findall(r"</?([A-Za-z][A-Za-z0-9]*)", html)}
        self.assertTrue(tags <= self.ALLOWED_TAGS, tags)

    def test_empty_inputs(self):
        self.assertEqual(render_markdown(""), "")
        self.assertEqual(render_markdown("   \n\n"), "")

    def test_url_with_trailing_newline_is_not_linked(self):
        html = render_markdown("[x](https://example.org/path\n)")
        self.assertNotIn("<a", html)
        self.assertIn("x", html)
        from lsp_workbench.markdown import _is_allowed_url

        self.assertTrue(_is_allowed_url("https://example.org/path"))
        self.assertFalse(_is_allowed_url("https://example.org/path\n"))

    def test_image_alt_text_is_plain_escaped_no_nested_markup(self):
        html = render_markdown(
            "![<b>**bold** [label](https://example.org)</b>](https://example.org/x.png)"
        )
        self.assertNotIn("<img", html)
        self.assertNotIn("<a", html)
        self.assertNotIn("<b>", html)
        self.assertNotIn("<strong>", html)
        self.assertIn(
            "&lt;b&gt;**bold** [label](https://example.org)&lt;/b&gt;",
            html,
        )

    def test_nesting_depth_guard(self):
        html = render_markdown("> " * 60 + "deep")
        self.assertIn("deep", html)
        self.assertLessEqual(html.count("<blockquote>"), 21)
