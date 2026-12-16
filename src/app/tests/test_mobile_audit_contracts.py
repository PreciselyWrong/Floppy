"""Phone-layout contracts from the 375px and 390px audit.

Each assertion pins one defect fixed in the mobile pass: sticky bars clearing
the bottom tab bar, 44px hit areas, the History filter entry points, the theme
toggle on phones, two-line media titles and the lists header fitting 375px.
"""

import re
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

CSS_PATH = Path(settings.BASE_DIR) / "static" / "css" / "input.css"
FRONTEND_UI = Path(settings.BASE_DIR).parent / "frontend" / "ui"
BELOW_LG = "(max-width: 1023.98px)"


def media_block(css, query, selector):
    """Return the declarations of selector inside the media query, or ''."""
    for match in re.finditer(r"@media\s*(\([^{]*\))\s*\{", css):
        if match.group(1).strip() != query:
            continue
        depth, start = 1, match.end()
        end = start
        while depth and end < len(css):
            depth += {"{": 1, "}": -1}.get(css[end], 0)
            end += 1
        block = css[start:end]
        rule = re.search(r"[^{}]*" + re.escape(selector) + r"[^{}]*\{([^}]*)\}", block)
        if rule:
            return rule.group(1)
    return ""


class MobileCssContractTests(SimpleTestCase):
    """Stylesheet rules that only exist below the lg breakpoint."""

    @classmethod
    def setUpClass(cls):
        """Read the source stylesheet once for the whole class."""
        super().setUpClass()
        cls.css = CSS_PATH.read_text(encoding="utf-8")

    def test_sticky_preferences_bar_clears_the_bottom_tab_bar(self):
        """Save button stays above the phone tab bar and its safe area."""
        declarations = media_block(self.css, BELOW_LG, ".preferences-actions")
        self.assertIn("var(--mobile-nav-height)", declarations)
        self.assertIn("var(--safe-bottom)", declarations)

    def test_touch_target_adds_a_44px_hit_area_below_lg(self):
        """Compact controls gain an invisible 44px hit area on phones only."""
        declarations = media_block(self.css, BELOW_LG, ".touch-target::after")
        self.assertIn("2.75rem", declarations)
        self.assertIn('content: ""', declarations)

    def test_history_chips_meet_the_touch_minimum_and_wrap(self):
        """History family chips reach 44px and wrap instead of clipping."""
        chip = media_block(self.css, BELOW_LG, ".history-timeline-chip")
        self.assertIn("min-height: 2.75rem", chip)
        row = media_block(self.css, BELOW_LG, ".history-timeline-filters > div")
        self.assertIn("flex-wrap: wrap", row)

    def test_history_floating_filter_is_hidden_on_phones(self):
        """The floating Filter copy is hidden below lg; the header button stays."""
        declarations = media_block(
            self.css, BELOW_LG, '[data-testid="history-filter-fab"]'
        )
        self.assertIn("display: none", declarations)

    def test_phones_show_two_lines_of_media_card_titles(self):
        """Titles read over two lines below 640px."""
        declarations = media_block(
            self.css,
            "(max-width: 39.99rem)",
            ".media-card-title-row",
        )
        self.assertIn("--card-title-rest-lines: 2", declarations)

    def test_lists_filters_stack_on_phones(self):
        """The lists sort select takes the full row below 768px."""
        declarations = media_block(
            self.css,
            "(max-width: 768px)",
            ".lists-filter-toolbar",
        )
        self.assertIn("grid-template-columns: minmax(0, 1fr)", declarations)


class MobileTemplateContractTests(TestCase):
    """Markup that the phone fixes depend on."""

    def setUp(self):
        """Sign in a user with a basic theme so the toggle renders."""
        self.user = get_user_model().objects.create_user("mobile-audit", password="x")
        self.client.force_login(self.user)

    def test_top_bar_search_button_is_a_touch_target(self):
        """The mobile search icon carries the 44px hit-area class."""
        html = self.client.get(reverse("home")).content.decode()
        self.assertRegex(html, r'class="touch-target absolute left-2')

    def test_sidebar_offers_the_theme_toggle_on_phones(self):
        """The Menu drawer exposes the theme toggle below lg."""
        html = self.client.get(reverse("home")).content.decode()
        self.assertRegex(
            html,
            r'<button type="button"\s+onclick="floppyToggleTheme\(\)"\s+class="lg:hidden flex',
        )

    def test_history_header_filter_button_remains_the_phone_entry_point(self):
        """The header Filter button dispatches the event the React feed handles."""
        html = self.client.get(reverse("history")).content.decode()
        self.assertIn("$dispatch('history-filter-open')", html)


class MobileFrontendContractTests(SimpleTestCase):
    """React sources that implement the History and shelf-title fixes."""

    def test_history_feed_opens_filters_from_the_header_event(self):
        """The header Filter button reaches the React filter dialog."""
        source = (FRONTEND_UI / "mountHistoryFeed.jsx").read_text(encoding="utf-8")
        self.assertIn("window.addEventListener('history-filter-open'", source)

    def test_floating_filter_carries_a_test_id_for_css_hiding(self):
        """The shared floating filter exposes the hook the phone CSS hides."""
        source = (FRONTEND_UI / "HistoryFeed.jsx").read_text(encoding="utf-8")
        self.assertIn('testID="history-filter-fab"', source)

    def test_shelf_titles_can_wrap_when_they_carry_a_detail(self):
        """Search shelf headers wrap rather than truncate their source name."""
        source = (FRONTEND_UI / "Rail.jsx").read_text(encoding="utf-8")
        self.assertIn("wrap={Boolean(titleDetail)}", source)
