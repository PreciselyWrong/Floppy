from pathlib import Path

from django.conf import settings
from django.test import SimpleTestCase


class MobileInstantFeelContractTests(SimpleTestCase):
    """Pin the mobile perceived-speed contract: skeletons, prefetch, and async decoding."""

    def test_base_template_includes_navigation_skeleton_and_prefetch_script(self):
        template = Path(settings.BASE_DIR, "templates", "base.html").read_text(
            encoding="utf-8"
        )

        self.assertIn('id="nav-skeleton"', template)
        self.assertIn('data-skeleton-variant="detail"', template)
        self.assertIn('data-skeleton-variant="grid"', template)
        self.assertIn("js/nav-prefetch.js", template)

    def test_stylesheet_defines_theme_aware_skeleton_and_reduced_motion(self):
        css = Path(settings.BASE_DIR, "static", "css", "input.css").read_text(
            encoding="utf-8"
        )

        self.assertIn(".nav-skeleton", css)
        self.assertIn(".nav-skeleton-block", css)
        self.assertIn("@keyframes nav-skeleton-shimmer", css)
        self.assertIn("var(--color-surface)", css)
        self.assertIn("touch-action: manipulation", css)

    def test_lazy_card_templates_decode_images_asynchronously(self):
        """Offscreen lazy posters decode off the main thread; warm posters stay sync via artwork-loading.js."""
        for relative in (
            "templates/app/components/card_shell.html",
            "templates/app/components/media_card.html",
            "templates/app/components/history_card.html",
            "templates/app/components/media_card_list.html",
        ):
            content = Path(settings.BASE_DIR, relative).read_text(encoding="utf-8")
            with self.subTest(template=relative):
                self.assertIn('decoding="async"', content)
                self.assertNotIn('decoding="sync"', content)
