"""Whether a rendered image still matches its golden image."""

from PIL import Image, ImageChops

# Out of 255. The mean catches a slight change everywhere (a gain or gamma shift). The share of
# changed pixels catches a small area that changes a lot (a shape that moved), which barely
# moves the mean.
MAX_MEAN = 1.0
PIXEL_TOLERANCE = 8
MAX_CHANGED_SHARE = 0.001


def difference(actual: Image.Image, golden: Image.Image) -> str | None:
    """None when the images match, otherwise why they do not. Alpha counts."""
    if actual.size != golden.size:
        return f"size is {actual.size}, golden is {golden.size}"
    delta = ImageChops.difference(actual.convert("RGBA"), golden.convert("RGBA"))
    pixels = actual.width * actual.height
    # Each pixel's largest channel difference.
    bands = delta.split()
    worst = bands[0]
    for band in bands[1:]:
        worst = ImageChops.lighter(worst, band)
    histogram = worst.histogram()
    mean = sum(value * count for value, count in enumerate(histogram)) / pixels
    changed = sum(histogram[PIXEL_TOLERANCE + 1 :]) / pixels
    if mean <= MAX_MEAN and changed <= MAX_CHANGED_SHARE:
        return None
    return (
        f"mean difference {mean:.2f}/255 (limit {MAX_MEAN}), "
        f"{changed:.2%} of pixels changed by more than {PIXEL_TOLERANCE} "
        f"(limit {MAX_CHANGED_SHARE:.2%})"
    )
