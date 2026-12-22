"""One name in front of several modules: library.py and queue_service.py are each cut into parts by subject, and the
rest of the app keeps importing from the one name."""
import sys
import types


def join(name, parts):
    """Setting a name on module `name` also sets it in every part that uses it, so replacing library.ROOT (as the
    tests do) works as if the parts were still one file."""
    class Joined(types.ModuleType):
        def __setattr__(self, key, value):
            super().__setattr__(key, value)
            for part in parts:
                if key in vars(part):
                    setattr(part, key, value)

    sys.modules[name].__class__ = Joined
