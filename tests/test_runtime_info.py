"""Runtime indicator metadata for every way the backend can run."""

import unittest

from server.runtime import get_runtime_info

ENDPOINT = "projects/demo-project/branches/dev-branch/endpoints/primary"
LAKEBASE = {"location": "lakebase", "project": "demo-project", "branch": "dev-branch"}


class RuntimeInfoTests(unittest.TestCase):
    def test_docker_with_local_postgres(self):
        self.assertEqual(get_runtime_info({"APP_RUNTIME": "docker"}), {
            "backend": "docker", "database": {"location": "local-docker", "project": None, "branch": None},
        })

    def test_docker_with_lakebase(self):
        info = get_runtime_info({"APP_RUNTIME": "docker", "ENDPOINT_NAME": ENDPOINT})
        self.assertEqual(info, {"backend": "docker", "database": LAKEBASE})

    def test_native_with_pglite(self):
        info = get_runtime_info({"APP_RUNTIME": "local", "DB_MODE": "pglite"})
        self.assertEqual(info, {
            "backend": "local", "database": {"location": "local-pglite", "project": None, "branch": None},
        })

    def test_native_with_lakebase(self):
        info = get_runtime_info({"APP_RUNTIME": "local", "DB_MODE": "lakebase", "ENDPOINT_NAME": ENDPOINT})
        self.assertEqual(info, {"backend": "local", "database": LAKEBASE})

    def test_databricks_app(self):
        info = get_runtime_info({"DATABRICKS_APP_NAME": "storefront", "APP_RUNTIME": "docker",
                                 "ENDPOINT_NAME": ENDPOINT})
        self.assertEqual(info, {"backend": "production", "database": LAKEBASE})

    def test_unknown_runtime_and_malformed_endpoint_fall_back_safely(self):
        info = get_runtime_info({"APP_RUNTIME": "kubernetes", "ENDPOINT_NAME": "projects//branches/x"})
        self.assertEqual(info["backend"], "local")
        self.assertEqual(info["database"]["location"], "local-docker")

    def test_empty_environment(self):
        self.assertEqual(get_runtime_info({}), {
            "backend": "local", "database": {"location": "local-docker", "project": None, "branch": None},
        })


if __name__ == "__main__":
    unittest.main()
