"""Unit tests for the BeautifulSoup4 DOMPruner and token reduction telemetry engine."""

from __future__ import annotations

from playwright_heal.pruner import DOMPruner, prune_dom


def _build_bloated_html() -> str:
    """Create a realistic bloated SPA DOM payload with scripts, styles, SVGs, and classes."""
    repeated_css = "\n".join(
        f".tailwind-utility-class-{i} {{ display: flex; padding: {i}px; margin: {i * 2}px; color: #123456; }}"
        for i in range(400)
    )
    repeated_js = "\n".join(
        f"window.__ANALYTICS_BUNDLE_{i}__ = function() {{ console.log('tracking {i}'); }};"
        for i in range(300)
    )
    svg_Paths = "".join(
        f'<path d="M{i} 0 L{i + 10} 20 Z" fill="#ff0000" stroke="#000000"></path>'
        for i in range(150)
    )
    base64_blob = "data:image/png;base64," + ("iVBORw0KGgoAAAANSUhEUgAAAAUA" * 120)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1.0" />
    <link rel="stylesheet" href="/static/css/main.chunk.css" />
    <style>{repeated_css}</style>
    <script>{repeated_js}</script>
</head>
<body class="bg-slate-900 font-sans antialiased selection:bg-indigo-500">
    <!-- Application Header & Decorative SVG Logo -->
    <div class="wrapper-outer">
        <div class="wrapper-inner">
            <svg viewBox="0 0 100 100" class="w-12 h-12">{svg_Paths}</svg>
            <img src="{base64_blob}" class="decorative-hero-banner" />
        </div>
    </div>
    <div class="empty-container-1">
        <span class="empty-span-2">   </span>
    </div>
    <main class="container mx-auto px-4">
        <div class="inventory_item" data-test="inventory-item">
            <div class="inventory_item_name" data-test="inventory-item-name">Sauce Labs Backpack</div>
            <button
                class="btn btn_primary btn_small btn_inventory"
                data-test="add-to-cart-sauce-labs-backpack"
                id="add-to-cart-sauce-labs-backpack"
                name="add-to-cart-sauce-labs-backpack"
                aria-label="Add Sauce Labs Backpack to cart"
                onclick="window.trackClick()"
                style="background-color: red; border: 1px solid black;"
            >
                Add to cart
            </button>
            <input
                type="text"
                id="first-name"
                name="firstName"
                data-test="firstName"
                placeholder="First Name"
                class="input_error form_input"
            />
        </div>
    </main>
</body>
</html>"""


def test_pruner_achieves_over_90_percent_token_reduction() -> None:
    raw_html = _build_bloated_html()
    pruned_html, stats = prune_dom(raw_html)

    assert stats.raw_chars == len(raw_html)
    assert stats.pruned_chars == len(pruned_html)
    assert stats.token_savings_pct >= 90.0
    assert stats.tokens_saved_est > 5000
    assert "token reduction)" in stats.format_log()


def test_pruner_strips_scripts_styles_svgs_comments_and_classes() -> None:
    raw_html = _build_bloated_html()
    pruned_html, _ = prune_dom(raw_html)

    assert "<script" not in pruned_html
    assert "<style" not in pruned_html
    assert "<svg" not in pruned_html
    assert "<path" not in pruned_html
    assert "<meta" not in pruned_html
    assert "<!--" not in pruned_html
    assert "data:image/png;base64" not in pruned_html
    assert "class=" not in pruned_html
    assert "style=" not in pruned_html
    assert "onclick=" not in pruned_html


def test_pruner_preserves_semantic_locators_and_interactive_labels() -> None:
    raw_html = _build_bloated_html()
    pruned_html, _ = prune_dom(raw_html)

    assert 'data-test="add-to-cart-sauce-labs-backpack"' in pruned_html
    assert 'id="add-to-cart-sauce-labs-backpack"' in pruned_html
    assert 'name="add-to-cart-sauce-labs-backpack"' in pruned_html
    assert 'aria-label="Add Sauce Labs Backpack to cart"' in pruned_html
    assert "Add to cart" in pruned_html
    assert 'data-test="firstName"' in pruned_html
    assert 'placeholder="First Name"' in pruned_html
    assert 'type="text"' in pruned_html


def test_pruner_collapses_empty_containers_and_handles_empty_input() -> None:
    pruner = DOMPruner()
    empty_html, empty_stats = pruner.prune("   ")
    assert empty_html == ""
    assert empty_stats.raw_chars == 0
    assert empty_stats.pruned_chars == 0
    assert empty_stats.token_savings_pct == 0.0

    nested_empty = "<div><div><span>   </span></div><button id='ok'>OK</button></div>"
    pruned, _ = pruner.prune(nested_empty)
    assert pruned == '<button id="ok">OK</button>'


def test_pruner_preserves_footer_links_and_semantic_images_while_stripping_decorative_imgs() -> None:
    base64_blob = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAUA"
    html = f"""
    <html>
      <body>
        <main>
          <img src="{base64_blob}" class="hero-bg" />
          <img alt="Product Preview" data-test="prod-img" src="{base64_blob}" class="thumb" />
        </main>
        <footer data-test="site-footer">
          <a href="/terms" data-test="terms-link">Terms of Service</a>
        </footer>
      </body>
    </html>
    """
    pruned, _ = prune_dom(html)

    assert "data:image/png;base64" not in pruned
    assert 'alt="Product Preview"' in pruned
    assert 'data-test="prod-img"' in pruned
    assert 'data-test="site-footer"' in pruned
    assert 'data-test="terms-link"' in pruned
    assert "Terms of Service" in pruned
    assert pruned.count("<img") == 1


def test_pruner_handles_nested_elements_inside_aria_hidden_tree() -> None:
    html = """
    <html>
      <body>
        <div class="bm-menu-wrap" aria-hidden="true">
          <nav>
            <button id="hidden-btn">Hidden</button>
            <span aria-hidden="true"><i>Nested Icon</i></span>
          </nav>
        </div>
        <svg viewBox="0 0 10 10"><svg><path d="M0 0"/></svg></svg>
        <button data-test="visible-cta">Continue</button>
      </body>
    </html>
    """
    pruned, _ = prune_dom(html)

    assert "hidden-btn" not in pruned
    assert "Nested Icon" not in pruned
    assert "<svg" not in pruned
    assert 'data-test="visible-cta"' in pruned
    assert "Continue" in pruned
