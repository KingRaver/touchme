from PIL import Image

from image_compare import difference


def grey(level: int = 100, alpha: int = 255, size: tuple[int, int] = (100, 100)) -> Image.Image:
    return Image.new("RGBA", size, (level, level, level, alpha))


def test_identical_images_match():
    assert difference(grey(), grey()) is None


def test_one_level_of_rounding_everywhere_matches():
    assert difference(grey(101), grey()) is None


def test_a_slight_shift_everywhere_does_not_match():
    assert "mean difference 2.00" in (difference(grey(102), grey()) or "")


def test_a_small_area_that_changes_a_lot_does_not_match():
    actual = grey()
    actual.paste((200, 200, 200, 255), (0, 0, 5, 5))  # 0.25% of the pixels, mean 0.25
    assert "0.25% of pixels" in (difference(actual, grey()) or "")


def test_a_change_of_alpha_alone_does_not_match():
    assert difference(grey(alpha=128), grey()) is not None


def test_a_different_size_does_not_match():
    assert "size" in (difference(grey(size=(100, 50)), grey()) or "")
