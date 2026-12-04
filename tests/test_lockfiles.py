"""npm lockfiles must resolve packages from the public registry.

npm substitutes https://registry.npmjs.org/ in lockfile URLs with whatever registry
the user configures (--registry, .npmrc, the NPM_REGISTRY build argument), but it
leaves other hosts alone. A lockfile written behind a private mirror therefore
cannot be installed anywhere that mirror is unreachable.
"""

import json
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_REGISTRY = "https://registry.npmjs.org/"


class LockfileTests(unittest.TestCase):
    def test_packages_resolve_from_the_public_registry(self):
        listed = subprocess.run(["git", "ls-files", "*package-lock.json"], cwd=ROOT,
                                capture_output=True, text=True, check=True).stdout.split()
        self.assertTrue(listed, "no package-lock.json files found")
        for name in listed:
            packages = json.loads((ROOT / name).read_text(encoding="utf-8")).get("packages", {})
            hosts = sorted({entry["resolved"].split("/-/")[0] for entry in packages.values()
                            if "resolved" in entry and not entry["resolved"].startswith(PUBLIC_REGISTRY)})
            self.assertEqual(hosts, [], f"{name}: resolve packages from {PUBLIC_REGISTRY}")


if __name__ == "__main__":
    unittest.main()
