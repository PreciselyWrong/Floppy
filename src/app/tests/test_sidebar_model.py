"""The signed-in sidebar is mounted as the shared React component."""

import json
import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from app.sidebar_model import ICON_DIR, file_icon


class SidebarModelTest(TestCase):
    """The page carries the sidebar's props, and every icon it uses parses."""

    def setUp(self):
        """Sign in a user."""
        self.user = get_user_model().objects.create_user("sidebar-user", password="x")
        self.client.force_login(self.user)

    def props(self, path):
        """Return the sidebar props embedded in the page at ``path``."""
        html = self.client.get(path).content.decode()
        self.assertIn("data-sidebar-root", html)
        match = re.search(
            r'<script id="(sidebar-[0-9a-f]+)" type="application/json">(.*?)</script>',
            html,
            re.DOTALL,
        )
        return json.loads(match.group(2))

    def test_links_and_active_page(self):
        """The movie list is active on its own page, and settings stays inactive."""
        props = self.props(reverse("medialist", kwargs={"media_type": "movie"}))
        movie_href = reverse("medialist", kwargs={"media_type": "movie"})
        movie = next(item for item in props["primary"] if item["href"].startswith(movie_href))
        # The parent links to the explicit unfiltered view (#2294).
        self.assertEqual(movie["href"], f"{movie_href}?status=All")
        self.assertTrue(movie["active"])
        self.assertFalse(props["bottom"]["settings"]["active"])
        self.assertEqual(props["userId"], str(self.user.pk))
        self.assertIn("calendar", props["pinKeys"])

    def test_every_icon_parses(self):
        """Each shipped SVG file reduces to shapes the React icon can draw."""
        for path in ICON_DIR.glob("*.svg"):
            with self.subTest(icon=path.name):
                spec = file_icon(path.stem)
                self.assertTrue(spec["children"])

    def test_lists_link_and_secondary_destinations(self):
        """The Lists entry points at the hub, is active there, and every peer resolves."""
        props = self.props(reverse("lists"))
        lists_item = next(item for item in props["secondary"] if item["type"] == "lists")
        self.assertEqual(lists_item["href"], reverse("lists"))
        self.assertTrue(lists_item["active"])

        for item in props["secondary"]:
            with self.subTest(label=item["label"]):
                self.assertEqual(self.client.get(item["href"]).status_code, 200)

    def test_sidebar_fallback_keeps_alpine_state(self):
        """A failed React mount still leaves an expandable server sidebar."""
        response = self.client.get(reverse("lists"))
        html = response.content.decode()
        self.assertIn("sidebarNavigation(", html)
        self.assertNotRegex(html, r"data-sidebar-root[^>]*x-ignore")
        self.assertIn(f'href="{reverse("lists")}"', html)
        self.assertIn(f'href="{reverse("account_logout")}"', html)

    def test_stock_logo_has_no_custom_brand(self):
        """Default and monochrome logos keep the stock image path."""
        self.assertIsNone(self.props(reverse("home"))["logo"]["brand"])
        self.user.logo_style = "monochrome"
        self.user.save(update_fields=["logo_style"])
        logo = self.props(reverse("home"))["logo"]
        self.assertIsNone(logo["brand"])
        self.assertTrue(logo["mono"])

    def test_text_wordmark_reaches_the_react_sidebar(self):
        """The sidebar props carry the same wordmark the server include renders."""
        self.user.logo_style = "text"
        self.user.logo_text = "Media Shelf"
        self.user.logo_text_font = "serif"
        self.user.logo_text_size = 32
        self.user.logo_text_fill = "custom_gradient"
        self.user.save()
        brand = self.props(reverse("home"))["logo"]["brand"]
        self.assertEqual(brand["mode"], "text")
        self.assertEqual(brand["text"], "Media Shelf")
        self.assertEqual(brand["font"], "serif")
        self.assertEqual(brand["size"], 32)
        self.assertEqual(brand["fill"], "custom_gradient")
        self.assertEqual(brand["href"], reverse("home"))

    def test_custom_image_and_hidden_modes(self):
        """An uploaded image and a hidden mark both survive hydration."""
        self.user.logo_style = "custom"
        self.user.custom_logo_data = "data:image/webp;base64,AAAA"
        self.user.save()
        brand = self.props(reverse("home"))["logo"]["brand"]
        self.assertEqual(brand["mode"], "custom")
        self.assertEqual(brand["image"], "data:image/webp;base64,AAAA")

        self.user.logo_style = "hidden"
        self.user.save()
        brand = self.props(reverse("home"))["logo"]["brand"]
        self.assertEqual(brand["mode"], "hidden")
        self.assertEqual(brand["image"], "")

    def test_custom_style_without_an_image_keeps_the_stock_logo(self):
        """Matches the server include, which falls back to the stock image."""
        self.user.logo_style = "custom"
        self.user.custom_logo_data = ""
        self.user.save()
        self.assertIsNone(self.props(reverse("home"))["logo"]["brand"])

    def test_logout_get_requires_confirmation(self):
        response = self.client.get(reverse("account_logout"))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.client.get(reverse("account")).wsgi_request.user.is_authenticated)
