"""File and folder names that fit on a disk."""


def clip_name(name, chars, max_bytes=200):
    """A name cut to what a disk takes: 255 bytes, which is far fewer letters in Chinese or emoji."""
    return name[:chars].encode("utf-8", "ignore")[:max_bytes].decode("utf-8", "ignore")
