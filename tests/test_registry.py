"""Registry profiles and their secrets."""

import logging
import tempfile
import unittest
from pathlib import Path

from docker_ui.registry.model import normalize_address
from docker_ui.registry.service import RegistryService
from docker_ui.runtime.base import RegistryAuth


class MemorySecrets:
    """A `SecretStore` in a dictionary."""

    def __init__(self) -> None:
        """Start empty."""
        self.values: dict[str, str] = {}

    def get(self, key: str) -> str | None:
        """Return the secret."""
        return self.values.get(key)

    def set(self, key: str, secret: str, label: str) -> None:
        """Store the secret."""
        del label
        self.values[key] = secret

    def delete(self, key: str) -> None:
        """Forget the secret."""
        self.values.pop(key, None)


class AddressTests(unittest.TestCase):
    """Registry addresses."""

    def test_normalize(self) -> None:
        """Schemes are dropped and Docker Hub has one name."""
        self.assertEqual(normalize_address("https://index.docker.io/v1/"), "docker.io")
        self.assertEqual(
            normalize_address("Registry.example.com:5000"), "registry.example.com:5000"
        )

    def test_invalid(self) -> None:
        """A path or user info is not a host."""
        for text in ("", "a b", "user@host", "host/path"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                normalize_address(text)


class RegistryServiceTests(unittest.TestCase):
    """Add, edit, delete."""

    def setUp(self) -> None:
        """Work in a temporary directory."""
        directory = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "registries.json"
        self.secrets = MemorySecrets()
        self.service = RegistryService(self.secrets, self.path)

    def test_password_is_kept_out_of_the_file_and_the_log(self) -> None:
        """Only the secret store holds the password."""
        with self.assertLogs("docker_ui", logging.INFO) as logs:
            registry = self.service.add("c1", "Work", "reg.example.com", "me", "s3cret-token")
        self.assertNotIn("s3cret-token", self.path.read_text(encoding="utf-8"))
        self.assertNotIn("s3cret-token", "".join(logs.output))
        self.assertEqual(self.service.auth_for(registry), RegistryAuth("me", "s3cret-token"))
        self.assertNotIn("s3cret-token", repr(self.service.auth_for(registry)))

    def test_registries_belong_to_a_connection(self) -> None:
        """Another connection does not see them."""
        self.service.add("c1", "Work", "reg.example.com", "", "")
        self.assertEqual(self.service.for_connection("c2"), ())
        self.assertIsNotNone(self.service.find("c1", "https://reg.example.com"))

    def test_update_keeps_the_password_unless_given(self) -> None:
        """An empty password field leaves the stored one."""
        registry = self.service.add("c1", "Work", "reg.example.com", "me", "one")
        self.service.update(registry.id, "Renamed", "reg.example.com", "me")
        self.assertEqual(self.secrets.values, {registry.id: "one"})
        self.service.update(registry.id, "Renamed", "reg.example.com", "me", "two")
        self.assertEqual(self.secrets.values, {registry.id: "two"})
        self.service.update(registry.id, "Renamed", "reg.example.com", "")
        self.assertEqual(self.secrets.values, {})

    def test_duplicates_and_missing_password(self) -> None:
        """One registry per address, and a user needs a password."""
        self.service.add("c1", "Hub", "docker.io", "", "")
        with self.assertRaises(ValueError):
            self.service.add("c1", "Again", "index.docker.io", "", "")
        with self.assertRaises(ValueError):
            self.service.add("c1", "Work", "reg.example.com", "me", "")

    def test_forget_connection(self) -> None:
        """Deleting a connection removes its registries and secrets."""
        self.service.add("c1", "Work", "reg.example.com", "me", "pw")
        self.service.forget_connection("c1")
        self.assertEqual(self.service.for_connection("c1"), ())
        self.assertEqual(self.secrets.values, {})


if __name__ == "__main__":
    unittest.main()
