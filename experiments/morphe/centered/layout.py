"""Geometry of the Global 252 sign-in exercise in Unity units."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Layout:
    """Keep the title and actions fixed while centering each page's context."""

    width: int = 545
    height: int = 300
    header_padding: int = 24
    header_height: int = 28
    padding_top: int = 8
    padding_bottom: int = 8
    spacing: int = 8
    button_padding: int = 24
    button_side_padding: int = 50
    button_spacing: int = 45
    button_height: int = 48
    button_font_size: int = 28
    button_text_scale: float = 0.8
    text_height: int = 24
    field_width: int = 445
    field_height: int = 32
    toggle_size: int = 32
    toggle_gap: int = 12
    server_toggle_x: int = -125
    login_toggle_x: int = -125
    digest_width: int = 445
    digest_height: int = 140
    digest_step: int = 28
    reserve_error_space: bool = True

    def __post_init__(self):
        if any(
            value < 0 for key, value in vars(self).items() if not key.endswith("_x")
        ):
            raise ValueError("Negative layout setting")
        if (
            max(
                self.field_width,
                self.digest_width,
                self.button_width * 2 + self.button_spacing,
            )
            > self.width
        ):
            raise ValueError("Controls exceed panel width")
        if not 0 < self.button_text_scale <= 1 or self.button_width <= 12:
            raise ValueError("Invalid button geometry")
        if self.digest_step * 4 > self.digest_height:
            raise ValueError("Digest lines exceed their frame")

    @property
    def title_y(self):
        return self.height / 2 - self.header_padding - self.header_height / 2

    @property
    def button_y(self):
        return -self.height / 2 + self.button_padding + self.button_height / 2

    @property
    def button_width(self):
        """Split the action row evenly, preserving the configured outer margins."""
        return (self.width - 2 * self.button_side_padding - self.button_spacing) // 2

    @property
    def button_x(self):
        return (self.button_width + self.button_spacing) / 2

    def rows(self, template):
        """Return (kind, center y, height) for text, fields, toggles and fingerprint."""
        sizes = {
            "T": self.text_height,
            "F": self.field_height,
            "L": self.toggle_size,
            "S": self.toggle_size,
            "H": self.digest_height,
        }
        top = self.title_y - self.header_height / 2 - self.padding_top
        bottom = self.button_y + self.button_height / 2 + self.padding_bottom
        total = sum(sizes[k] for k in template) + self.spacing * (len(template) - 1)
        if total > top - bottom:
            raise ValueError(
                f"{template} needs {total} units, only {top - bottom:g} available"
            )
        cursor = (top + bottom + total) / 2
        for kind in template:
            height = sizes[kind]
            yield kind, cursor - height / 2, height
            cursor -= height + self.spacing

    def templates(self):
        """Order matches the layout indices in World.java, including blank error slots."""
        error = "T" if self.reserve_error_space else ""
        return (
            error + "FS",
            "TFS",
            "TFT",
            "TFFT",
            "TFFL",
            "TFFL",
            "TF" + error,
            "TFT",
            "TT",
            "TTT",
            "H",
        )
