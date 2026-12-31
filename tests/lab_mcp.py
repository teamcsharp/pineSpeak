"""A small MCP server for the tests, started for each call."""
from typing import Literal

from mcp.server.fastmcp import FastMCP, Image

lab = FastMCP("lab")


@lab.tool()
def launch_game(title: str, muted: bool = False) -> str:
    """Start a game on this computer.

    It opens full screen."""
    return f"Launched {title}" + (" without sound" if muted else "")


@lab.tool()
def export_clip(seconds: int, corner: Literal["top_left", "bottom right"] = "top_left") -> str:
    """Save the last seconds as a film."""
    return f"{seconds}/{corner}"


@lab.tool()
def status() -> str:
    """How the system is doing."""
    return "All is well"


@lab.tool()
def show_screen() -> Image:
    """What is on the screen now."""
    import base64
    return Image(data=base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="), format="png")


if __name__ == "__main__":
    lab.run()
