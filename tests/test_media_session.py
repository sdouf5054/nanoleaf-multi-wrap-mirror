"""Album art from the system's media session. The session itself is replaced by a fake one."""

import asyncio
import io
import unittest
from unittest import mock

import numpy as np
from PIL import Image

from core import media_session

BAR = (12, 55, 89)


def cover(size=720):
    """Square cover: orange on the left, green on the right, light blue in the middle."""
    img = Image.new("RGB", (size, size), (230, 120, 20))
    img.paste((40, 160, 60), (size // 2, 0, size, size))
    img.paste((120, 200, 250), (size // 4, size // 4, size * 3 // 4, size * 3 // 4))
    return img


def topic_thumbnail():
    """16:9 picture that YouTube makes of a square cover."""
    img = Image.new("RGB", (1280, 720), BAR)
    img.paste(cover(), (280, 0))
    return img


def letterboxed(img):
    """4:3 picture that YouTube makes of a 16:9 picture."""
    result = Image.new("RGB", (1280, 960))
    result.paste(img, (0, 120))
    return result


def encode(img, width=None, quality=75):
    if width:
        img = img.resize((width, round(width * img.height / img.width)), Image.LANCZOS)
    data = io.BytesIO()
    img.save(data, "JPEG", quality=quality)
    return data.getvalue()


def frame(data, **options):
    return media_session._thumbnail_bytes_to_frame(data, 64, 32, **options).astype(int)


class TestSideBars(unittest.TestCase):
    def test_only_the_cover_is_left(self):
        expected = frame(encode(cover()))
        for shape, picture in (("16:9", topic_thumbnail()), ("4:3", letterboxed(topic_thumbnail()))):
            for width in (1280, 480, 320, 150):
                with self.subTest(shape, width=width):
                    cropped = frame(encode(picture, width, 60), side_bars=False)
                    self.assertLess(np.abs(cropped - expected)[1:-1, 1:-1].mean(), 6)
                    self.assertGreater(np.abs(cropped - BAR).max(axis=2).min(), 40)

    def test_height_may_be_rounded(self):
        for height in (83, 84, 85):
            with self.subTest(height=height):
                data = encode(topic_thumbnail().resize((150, height), Image.LANCZOS))
                self.assertGreater(np.abs(frame(data, side_bars=False) - BAR).max(axis=2).min(), 40)

    def test_other_pictures_are_not_cropped(self):
        full = cover().resize((1280, 720))
        one_side = topic_thumbnail()
        one_side.paste((200, 60, 60), (1000, 0, 1280, 720))
        on_plain_background = Image.new("RGB", (720, 720), BAR)
        on_plain_background.paste(cover(300), (210, 210))
        for name, picture in (("full width", full), ("4:3", letterboxed(full)), ("two colours", one_side),
                              ("square", on_plain_background)):
            with self.subTest(name):
                data = encode(picture)
                np.testing.assert_array_equal(frame(data, side_bars=False), frame(data))


class TestProvider(unittest.TestCase):
    def setUp(self):
        self.provider = media_session.MediaFrameProvider(grid_cols=64, grid_rows=32)

    def poll(self, title, picture, paused=False):
        session = mock.Mock()
        session.get_playback_info.return_value.playback_status.value = 4
        with mock.patch.multiple(
                media_session,
                _get_current_session=mock.AsyncMock(return_value=session),
                _is_paused=mock.Mock(return_value=paused),
                _get_app=mock.Mock(return_value="whale.exe"),
                _get_media_properties=mock.AsyncMock(return_value=(title, "artist", None)),
                _read_thumbnail_bytes=mock.AsyncMock(return_value=encode(picture))):
            asyncio.run(self.provider._poll_once())

    def edge_colors(self):
        return [None if picture is None else tuple(picture[16, 1].tolist())
                for picture in (self.provider.get_frame(), self.provider.get_cover())]

    def assert_colors(self, *expected):
        for color, wanted in zip(self.edge_colors(), expected):
            np.testing.assert_allclose(color, wanted, atol=4)

    def test_frame_keeps_the_bars_and_the_cover_has_none(self):
        self.poll("song", topic_thumbnail())
        self.assert_colors(BAR, (230, 120, 20))

    def test_late_artwork_replaces_both(self):
        self.poll("song", Image.new("RGB", (720, 720), (200, 0, 0)))
        self.assert_colors((200, 0, 0), (200, 0, 0))
        self.poll("song", topic_thumbnail())
        self.assert_colors(BAR, (230, 120, 20))

    def test_pause_of_the_same_song_is_reported(self):
        for paused in (False, True, False):
            self.poll("song", topic_thumbnail(), paused)
            info = self.provider.get_media_info()
            self.assertEqual((info["title"], info["paused"], info["app"]), ("song", paused, "whale.exe"))

    def test_both_are_gone_after_stop(self):
        self.poll("song", topic_thumbnail())
        self.provider.stop()
        self.assertEqual(self.edge_colors(), [None, None])


if __name__ == "__main__":
    unittest.main()
