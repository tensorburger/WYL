"""The ASCII art of both applications."""

from __future__ import annotations

from rich.text import Text

WYL = r"""
 __          ____     __ _
 \ \        / /\ \   / /| |
  \ \  /\  / /  \ \_/ / | |
   \ \/  \/ /    \   /  | |
    \  /\  /      | |   | |____
     \/  \/       |_|   |______|
""".strip("\n")

WYL_AI = r"""
 __          ____     __ _               _____
 \ \        / /\ \   / /| |        /\   |_   _|
  \ \  /\  / /  \ \_/ / | |       /  \    | |
   \ \/  \/ /    \   /  | |      / /\ \   | |
    \  /\  /      | |   | |____ / ____ \ _| |_
     \/  \/       |_|   |______/_/    \_\_____|
""".strip("\n")

CYAN, MAGENTA = (0, 255, 255), (255, 0, 255)


def gradient(art: str) -> Text:
    """Colour the art from cyan on the left to magenta on the right."""
    lines = art.splitlines()
    width = max(map(len, lines))
    text = Text(no_wrap=True)
    for line in lines:
        for column, char in enumerate(line.ljust(width)):
            ratio = column / (width - 1)
            red, green, blue = (round(a + (b - a) * ratio) for a, b in zip(CYAN, MAGENTA))
            text.append(char, style=f"bold rgb({red},{green},{blue})")
        text.append("\n")
    return text
