"""URI-safe names for circuits: "Spa-Francorchamps" -> "spa-francorchamps"."""

import re
import unicodedata


def slugify(name: str) -> str:
    """Lower-case ASCII words joined by hyphens; accents are dropped ("Montréal" -> "montreal")."""
    ascii_name = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
