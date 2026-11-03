"""HTML/DOM sanitizer and token optimization engine using BeautifulSoup4."""

from __future__ import annotations

import logging
import re
from typing import Final

from bs4 import (
    BeautifulSoup,
    Comment,
    Declaration,
    Doctype,
    NavigableString,
    ProcessingInstruction,
    Tag,
)

from playwright_heal.models import TokenReductionStats

logger = logging.getLogger(__name__)

# Tags that never carry actionable Playwright UI selector context
STRIP_TAGS: Final[frozenset[str]] = frozenset(
    {
        "script",
        "style",
        "svg",
        "path",
        "noscript",
        "meta",
        "link",
        "head",
        "iframe",
        "canvas",
        "video",
        "audio",
        "source",
        "track",
        "picture",
        "object",
        "embed",
        "map",
        "area",
        "template",
        "img",
        "footer",
    }
)

# Exact attribute names preserved for resilient Playwright selector synthesis
PRESERVED_ATTRIBUTES: Final[frozenset[str]] = frozenset(
    {
        "id",
        "name",
        "data-test",
        "data-testid",
        "data-qa",
        "data-cy",
        "role",
        "type",
        "placeholder",
        "value",
        "href",
        "for",
        "alt",
        "title",
        "disabled",
        "checked",
        "readonly",
        "required",
        "selected",
        "action",
        "method",
    }
)

# Structural wrapper tags that can be collapsed or unwrapped when empty/anonymous
COLLAPSIBLE_CONTAINERS: Final[frozenset[str]] = frozenset(
    {
        "div",
        "span",
        "section",
        "article",
        "main",
        "aside",
        "header",
        "footer",
        "nav",
        "p",
        "ul",
        "ol",
        "li",
    }
)

# Interactive or form-related tags that must always be retained in the pruned DOM
INTERACTIVE_TAGS: Final[frozenset[str]] = frozenset(
    {
        "button",
        "input",
        "select",
        "textarea",
        "option",
        "a",
        "label",
        "form",
        "h1",
        "h2",
        "h3",
    }
)

WHITESPACE_RE: Final[re.Pattern[str]] = re.compile(r"\s+")
INTER_TAG_WHITESPACE_RE: Final[re.Pattern[str]] = re.compile(r">\s+<")


class DOMPruner:
    """Aggressively sanitizes raw HTML DOM snapshots to reduce LLM token overhead by >90%."""

    def __init__(
        self,
        max_text_length: int = 80,
        unwrap_anonymous_containers: bool = True,
    ) -> None:
        self.max_text_length = max_text_length
        self.unwrap_anonymous_containers = unwrap_anonymous_containers

    @staticmethod
    def _should_keep_attribute(attr_name: str, attr_val: object) -> bool:
        """Return True if an HTML attribute provides semantic/locator value."""
        lower_name = attr_name.lower()
        if lower_name.startswith("aria-"):
            return True
        if lower_name not in PRESERVED_ATTRIBUTES:
            return False

        str_val = " ".join(attr_val) if isinstance(attr_val, list) else str(attr_val or "").strip()

        if lower_name in {"href", "src"} and str_val.startswith(("data:", "javascript:", "blob:")):
            return False

        return bool(str_val) or lower_name in {
            "disabled",
            "checked",
            "readonly",
            "required",
            "selected",
        }

    def _sanitize_attributes(self, tag: Tag) -> None:
        """Strip non-semantic attributes (classes, inline styles, base64 data, event hooks)."""
        if not tag.attrs:
            return

        cleaned_attrs: dict[str, str] = {}
        for attr_name, attr_val in list(tag.attrs.items()):
            if self._should_keep_attribute(attr_name, attr_val):
                str_val = (
                    " ".join(attr_val)
                    if isinstance(attr_val, list)
                    else str(attr_val or "").strip()
                )
                cleaned_attrs[attr_name.lower()] = str_val

        tag.attrs = cleaned_attrs

    def _has_semantic_identity(self, tag: Tag) -> bool:
        """Check whether a tag carries any preserved locator attributes or interactive role."""
        if tag.name in INTERACTIVE_TAGS:
            return True
        return bool(tag.attrs)

    def _prune_decorative_elements(self, soup: BeautifulSoup) -> None:
        """Remove decorative images, comments, scripts, styles, SVGs, and metadata."""
        for node in list(
            soup.find_all(
                string=lambda text: isinstance(
                    text, (Comment, Doctype, Declaration, ProcessingInstruction)
                )
            )
        ):
            node.extract()

        for tag_name in STRIP_TAGS:
            for tag in list(soup.find_all(tag_name)):
                tag.decompose()

        for hidden_tag in list(soup.find_all(attrs={"aria-hidden": "true"})):
            if isinstance(hidden_tag, Tag):
                hidden_tag.decompose()

    def _normalize_text_nodes(self, soup: BeautifulSoup) -> None:
        """Compact whitespace and trim overly verbose non-interactive text blocks."""
        for text_node in list(soup.find_all(string=True)):
            if not isinstance(text_node, NavigableString):
                continue
            cleaned = WHITESPACE_RE.sub(" ", str(text_node)).strip()
            if not cleaned:
                text_node.extract()
                continue

            parent = text_node.parent
            is_description_block = (
                isinstance(parent, Tag)
                and parent.get("data-test", "").endswith("-desc")
                and len(cleaned) > 40
            )
            if is_description_block:
                text_node.extract()
                continue

            if len(cleaned) > self.max_text_length:
                cleaned = cleaned[: self.max_text_length].rstrip() + "..."
            text_node.replace_with(cleaned)

    def _collapse_containers(self, soup: BeautifulSoup) -> None:
        """Iteratively remove empty containers and unwrap anonymous wrapper divs/spans."""
        changed = True
        passes = 0
        while changed and passes < 6:
            changed = False
            passes += 1
            for tag in list(soup.find_all(True)):
                if not isinstance(tag, Tag) or tag.name in {"html", "body"}:
                    continue

                if tag.name in COLLAPSIBLE_CONTAINERS:
                    has_children = any(
                        isinstance(child, Tag)
                        or (isinstance(child, NavigableString) and str(child).strip())
                        for child in tag.contents
                    )
                    if not has_children and not tag.attrs:
                        tag.decompose()
                        changed = True
                        continue

                    if (
                        self.unwrap_anonymous_containers
                        and tag.name in {"div", "span", "section", "article", "li", "ul"}
                        and not tag.attrs
                    ):
                        tag.unwrap()
                        changed = True

    def prune(self, raw_html: str) -> tuple[str, TokenReductionStats]:
        """Prune raw HTML DOM and return (pruned_html, TokenReductionStats)."""
        if not raw_html or not raw_html.strip():
            empty_stats = TokenReductionStats(
                raw_chars=0,
                pruned_chars=0,
                token_savings_pct=0.0,
            )
            return "", empty_stats

        raw_chars = len(raw_html)
        soup = BeautifulSoup(raw_html, "html.parser")

        self._prune_decorative_elements(soup)

        for tag in list(soup.find_all(True)):
            if isinstance(tag, Tag):
                self._sanitize_attributes(tag)

        self._normalize_text_nodes(soup)
        self._collapse_containers(soup)

        target_root = soup.body if soup.body is not None else soup
        pruned_html = target_root.decode_contents() if target_root.name == "body" else str(target_root)
        pruned_html = INTER_TAG_WHITESPACE_RE.sub("><", pruned_html)
        pruned_html = WHITESPACE_RE.sub(" ", pruned_html).strip()

        pruned_chars = len(pruned_html)
        savings_pct = (
            round(max(0.0, (1.0 - (pruned_chars / raw_chars)) * 100.0), 2)
            if raw_chars > 0
            else 0.0
        )

        stats = TokenReductionStats(
            raw_chars=raw_chars,
            pruned_chars=pruned_chars,
            token_savings_pct=savings_pct,
        )
        logger.info(stats.format_log())
        return pruned_html, stats


def prune_dom(raw_html: str, max_text_length: int = 80) -> tuple[str, TokenReductionStats]:
    """Convenience function to prune an HTML DOM string and compute token reduction stats."""
    pruner = DOMPruner(max_text_length=max_text_length)
    return pruner.prune(raw_html)
