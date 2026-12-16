import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import verify_cdn_cache


class CdnCacheTest(unittest.TestCase):
    def test_cn_checks_normal_md5_and_samples_a_file_at_the_threshold(self):
        verifier = Path(verify_cdn_cache.__file__)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for package, index in (
                (root, "Update.info"),
                (root / "SubResPackage", "SubUpdate.info"),
                (root / "PufResPackage", "PufUpdate.info"),
            ):
                name = "ResData/common/fixture.data"
                resource = package / name
                resource.parent.mkdir(parents=True)
                if index == "SubUpdate.info":
                    size = 100 * 1024**2
                    with resource.open("wb") as stream:
                        stream.truncate(size)
                        stream.write(b"A")
                        stream.seek(10_502_144)
                        stream.write(b"B")
                        stream.seek(size - 16_384)
                        stream.write(b"Z")
                    digest = "9fe9dcd92ecbe4c7d40aacbdb07f0c27"
                else:
                    data = b"ordinary client resource"
                    resource.write_bytes(data)
                    size = len(data)
                    digest = hashlib.md5(data, usedforsecurity=False).hexdigest()
                (package / index).write_text(json.dumps({name: {"size": size, "md5": digest}}))

            result = subprocess.run(
                [sys.executable, "-B", str(verifier), "--cn", str(root)],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
            counts = {name: scope["verified_files"] for name, scope in json.loads(result.stdout).items()}
            self.assertEqual(counts, {"Update.info": 1, "SubUpdate.info": 1, "PufUpdate.info": 1})


if __name__ == "__main__":
    unittest.main()
