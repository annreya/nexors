"""Just a placeholder to do relative imports"""

# ©️ Dan Gazizullin, 2021-2023
# You can redistribute it and/or modify it under the terms of the GNU AGPLv3
# 🔑 https://www.gnu.org/licenses/agpl-3.0.html

# ©️ Codrago, 2024-2030
# This file is a part of Nexors Userbot
# 🌐 https://github.com/annreya/nexors
# You can redistribute it and/or modify it under the terms of the GNU AGPLv3
# 🔑 https://www.gnu.org/licenses/agpl-3.0.html

# Do not delete this file, it will cause errors.

__author__ = "Dan Gazizullin"
__ForkAuthor__ = "Codrago"
__contact__ = "https://t.me/nexorschat"
__copyright__ = "Copyright 2022, Dan Gazizullin"
__credits__ = ["LonamiWebs", "penn5"]
__license__ = "AGPLv3"
__maintainer__ = "developer"
__status__ = "Production"

import importlib
import importlib.abc
import importlib.util
import sys


class _HikkatlAliasFinder(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Allows third-party modules importing hikkatl to use bundled herokutl."""

    def find_spec(self, fullname, path=None, target=None):
        if fullname == "hikkatl" or fullname.startswith("hikkatl."):
            return importlib.util.spec_from_loader(fullname, self)
        return None

    def create_module(self, spec):
        real_name = "herokutl" + spec.name[len("hikkatl"):]
        return importlib.import_module(real_name)

    def exec_module(self, module):
        return None


if not any(isinstance(finder, _HikkatlAliasFinder) for finder in sys.meta_path):
    sys.meta_path.insert(0, _HikkatlAliasFinder())
