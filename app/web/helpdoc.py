"""Help: the user guide, shown by the app itself so it can be read without internet.

The guide is one Markdown file in the app package (``app/web/help/user-guide.md``), the same file people read
in the repository. This module turns the part of Markdown the guide uses into HTML: headings, paragraphs,
lists (one level of nesting), tables, code blocks, quotes, bold, italic, code and links. Everything is escaped
first, so the file can never put markup of its own on the page.

A link to another document in the repository cannot be followed from inside the app. It is shown as plain
text, and the page says where those documents are.
"""
from __future__ import annotations

import html
import re
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Tuple

GUIDE = Path(__file__).resolve().parent / "help" / "user-guide.md"

# The section of the guide that explains a page, by the start of the page's address. Longest match wins.
PAGE_SECTIONS: Dict[str, str] = {
    "/attention": "when-something-needs-a-person",
    "/files": "print-a-file",
    "/operations": "print-a-file",
    "/jobs": "follow-the-jobs",
    "/stock": "stock",
    "/admin/printers": "add-the-printers",
    "/admin/racks": "racks",
    "/admin/users": "who-can-do-what",
    "/settings/slicer-link": "print-a-file",
    "/log": "keeping-printfarm-running",
    "/firmware": "keeping-printfarm-running",
    "/admin/": "keeping-printfarm-running",
    "/feedback": "reporting-a-problem",
    "/settings": "language-and-theme",
    "/": "the-status-page",
}


def slug(title: str) -> str:
    """"3. The Status page" -> "the-status-page": stable when the sections are renumbered."""
    s = re.sub(r"^\d+\.\s*", "", title.strip().lower())
    return re.sub(r"[^a-z0-9]+", "-", s).strip("-") or "section"


def _inline(text: str) -> str:
    out = html.escape(text, quote=True)
    codes: List[str] = []

    def keep(m: "re.Match[str]") -> str:
        codes.append(f"<code>{m.group(1)}</code>")
        return f"\x00{len(codes) - 1}\x00"

    out = re.sub(r"`([^`]+)`", keep, out)

    def link(m: "re.Match[str]") -> str:
        label, target = m.group(1), html.unescape(m.group(2))
        if target.startswith("#"):
            return f'<a href="#{html.escape(slug(target[1:].replace("-", " ")), quote=True)}">{label}</a>'
        if re.match(r"^https://[A-Za-z0-9./_?=&%#-]+$", target):
            return f'<a href="{html.escape(target, quote=True)}" rel="noopener noreferrer">{label}</a>'
        return f'<span class="doc-ref">{label}</span>'  # another document: not reachable from the app

    out = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", link, out)
    out = re.sub(r"&lt;(https://[A-Za-z0-9./_?=&amp;%#-]+)&gt;", r'<a href="\1" rel="noopener noreferrer">\1</a>', out)
    out = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", out)
    out = re.sub(r"(?<![*\w])\*([^*\s][^*]*)\*(?!\w)", r"<em>\1</em>", out)
    return re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], out)


def _cells(line: str) -> List[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def render(markdown: str) -> Tuple[str, List[Tuple[str, str]]]:
    """HTML for the guide, and its contents list as (anchor, title) for every second-level heading."""
    lines = markdown.splitlines()
    out: List[str] = []
    toc: List[Tuple[str, str]] = []
    open_section = False
    i = 0
    item = re.compile(r"^(\s*)(-|\d+\.)\s+(.*)$")

    def take_list(indent: int) -> None:
        nonlocal i
        ordered = bool(re.match(r"^\s*\d+\.", lines[i]))
        out.append("<ol>" if ordered else "<ul>")
        while i < len(lines):
            m = item.match(lines[i])
            if not m or len(m.group(1)) != indent:
                break
            out.append(f"<li>{_inline(m.group(3))}")
            i += 1
            nxt = item.match(lines[i]) if i < len(lines) else None
            if nxt and len(nxt.group(1)) > indent:
                take_list(len(nxt.group(1)))
            out.append("</li>")
        out.append("</ol>" if ordered else "</ul>")

    while i < len(lines):
        line = lines[i]
        if not line.strip():
            i += 1
        elif line.startswith("```"):
            i += 1
            code: List[str] = []
            while i < len(lines) and not lines[i].startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            out.append(f"<pre><code>{html.escape(chr(10).join(code))}</code></pre>")
        elif line.startswith("#"):
            level = len(line) - len(line.lstrip("#"))
            title = line[level:].strip()
            anchor = slug(title)
            if level == 2:
                if open_section:
                    out.append("</section>")
                out.append(f'<section class="help-section" id="{anchor}">')
                open_section = True
                toc.append((anchor, title))
                out.append(f"<h3>{_inline(title)}</h3>")
            elif level == 1:
                pass  # the page has its own heading
            else:
                out.append(f'<h4 id="{anchor}">{_inline(title)}</h4>')
            i += 1
        elif line.startswith("|") and i + 1 < len(lines) and re.match(r"^\|[\s:|-]+\|$", lines[i + 1].strip()):
            head = _cells(line)
            i += 2
            out.append('<div class="table-wrap"><table class="table"><thead><tr>'
                       + "".join(f'<th scope="col">{_inline(c)}</th>' for c in head) + "</tr></thead><tbody>")
            while i < len(lines) and lines[i].startswith("|"):
                out.append("<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in _cells(lines[i])) + "</tr>")
                i += 1
            out.append("</tbody></table></div>")
        elif line.startswith(">"):
            quote: List[str] = []
            while i < len(lines) and lines[i].startswith(">"):
                quote.append(lines[i][1:].strip())
                i += 1
            out.append(f'<p class="note warn-note">{_inline(" ".join(quote))}</p>')
        elif item.match(line):
            take_list(len(item.match(line).group(1)))  # type: ignore[union-attr]
        else:
            para: List[str] = []
            while i < len(lines) and lines[i].strip() and not re.match(r"^(#|```|\||>)", lines[i]) \
                    and not item.match(lines[i]):
                para.append(lines[i].strip())
                i += 1
            out.append(f"<p>{_inline(' '.join(para))}</p>")
    if open_section:
        out.append("</section>")
    return "\n".join(out), toc


@lru_cache(maxsize=1)
def guide() -> Tuple[str, List[Tuple[str, str]]]:
    return render(GUIDE.read_text(encoding="utf-8"))


def section_for(path: str) -> str:
    """The anchor of the section about the page at ``path``, or ""."""
    for prefix in sorted(PAGE_SECTIONS, key=len, reverse=True):
        if path == prefix or (prefix != "/" and path.startswith(prefix)):
            return PAGE_SECTIONS[prefix]
    return ""
