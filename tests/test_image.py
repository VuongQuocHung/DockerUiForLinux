"""Image references, metadata rebuilds and the image service."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from fake_runtime import FakeRuntime
from support import connected_service, container
from test_registry import MemorySecrets

from docker_ui.image.model import MetadataForm, dockerfile, parse_reference
from docker_ui.image.service import ImageService
from docker_ui.registry.service import RegistryService
from docker_ui.runtime.base import (
    Healthcheck,
    ImageConfig,
    ImageDetail,
    ImageSummary,
    InUseError,
    RegistryAuth,
)

_CONFIG = ImageConfig(
    labels=(("a", "1"),),
    env=("PATH=/bin",),
    cmd=("serve", "--all"),
    entrypoint=("/entry",),
    healthcheck=Healthcheck(("CMD-SHELL", "true"), interval=30),
)


def _detail(tags: tuple[str, ...]) -> ImageDetail:
    return ImageDetail("sha256:1", tags, (), "amd64", "linux", "", None, 1, (), (), _CONFIG)


class ReferenceTests(unittest.TestCase):
    """Reference parsing."""

    def test_hosts(self) -> None:
        """A dot, a port or localhost marks a host."""
        self.assertEqual(parse_reference("nginx").host, "")
        self.assertEqual(parse_reference("library/nginx:1.2").host, "")
        self.assertEqual(parse_reference("ghcr.io/a/b:c").host, "ghcr.io")
        self.assertEqual(parse_reference("localhost/a").host, "localhost")
        self.assertEqual(parse_reference("host:5000/a").full(), "host:5000/a:latest")

    def test_digest(self) -> None:
        """A digest replaces the tag."""
        digest = "sha256:" + "a" * 64
        self.assertEqual(
            parse_reference(f"nginx@{digest}").full("docker.io"), f"docker.io/nginx@{digest}"
        )

    def test_invalid(self) -> None:
        """Upper case paths and empty parts are rejected."""
        for text in ("", "Nginx", "a:", "a b", "a@sha256:12", "http://a/b"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_reference(text)


class DockerfileTests(unittest.TestCase):
    """Only the changed metadata becomes instructions."""

    def setUp(self) -> None:
        """Start from the current values."""
        self.form = MetadataForm.of(_CONFIG)

    def test_nothing_changed(self) -> None:
        """An identical form is refused."""
        with self.assertRaises(ValueError):
            dockerfile("base:1", _CONFIG, self.form)

    def test_changes(self) -> None:
        """Added values are quoted and variables are not expanded."""
        wanted = replace(
            self.form,
            env=("PATH=/bin", 'K=$HOME "x"'),
            labels=("a=2",),
            user="app",
            exposed_ports=("80",),
            volumes=("/data",),
        )
        self.assertEqual(
            dockerfile("base:1", _CONFIG, wanted).splitlines(),
            [
                "FROM base:1",
                'LABEL "a"="2"',
                'ENV K="\\$HOME \\"x\\""',
                "USER app",
                "EXPOSE 80/tcp",
                'VOLUME ["/data"]',
            ],
        )

    def test_entrypoint_keeps_cmd(self) -> None:
        """Docker resets CMD with ENTRYPOINT, so it is written again."""
        recipe = dockerfile("base:1", _CONFIG, replace(self.form, entrypoint="/other -v"))
        self.assertIn('ENTRYPOINT ["/other", "-v"]\nCMD ["serve", "--all"]', recipe)

    def test_healthcheck(self) -> None:
        """An emptied command disables the check."""
        recipe = dockerfile("base:1", _CONFIG, replace(self.form, healthcheck=""))
        self.assertIn("HEALTHCHECK NONE", recipe)
        recipe = dockerfile("base:1", _CONFIG, replace(self.form, health_retries=3))
        self.assertIn("HEALTHCHECK --interval=30s --retries=3 CMD true", recipe)

    def test_removal_and_injection_are_refused(self) -> None:
        """A layer cannot remove values, and values stay on one line."""
        for change in (
            replace(self.form, env=()),
            replace(self.form, labels=()),
            replace(self.form, user="a\nRUN id"),
            replace(self.form, env=("PATH=/bin", "K=a\nRUN id")),
            replace(self.form, healthcheck="true\nRUN id"),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                dockerfile("base:1", _CONFIG, change)


class ImageServiceTests(unittest.TestCase):
    """Pull, delete and copy."""

    def setUp(self) -> None:
        """Work in a temporary directory."""
        directory = tempfile.TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)
        self.source = FakeRuntime()
        self.target = FakeRuntime()
        connections, (self.source_id, self.target_id) = connected_service(
            directory.name, self.source, self.target
        )
        self.registries = RegistryService(MemorySecrets(), Path(directory.name) / "r.json")
        self.service = ImageService(connections, self.registries)
        self.source.images = [
            ImageSummary("sha256:1", ("app:1", "app:2"), 10, None),
            ImageSummary("sha256:2", ("used:1",), 10, None),
        ]
        self.source.details = {"sha256:1": _detail(("app:1", "app:2"))}

    def test_pull_without_registry_uses_docker_hub(self) -> None:
        """The reference is completed."""
        self.service.pull(self.source_id, "nginx")
        self.assertEqual(self.source.calls, [("pull", "docker.io/library/nginx:latest", None)])

    def test_pull_with_registries(self) -> None:
        """One registry is implied; two need a choice; a host selects its own."""
        first = self.registries.add(self.source_id, "One", "one.example.com", "u", "p")
        self.service.pull(self.source_id, "app:2")
        self.assertEqual(
            self.source.calls[-1],
            ("pull", "one.example.com/app:2", RegistryAuth("u", "p")),
        )
        second = self.registries.add(self.source_id, "Two", "two.example.com", "", "")
        self.assertEqual(self.service.registry_choices(self.source_id, "app"), (first, second))
        with self.assertRaises(ValueError):
            self.service.pull(self.source_id, "app")
        self.service.pull(self.source_id, "app", second.id)
        self.assertEqual(self.source.calls[-1][1], "two.example.com/app:latest")
        self.service.pull(self.source_id, "one.example.com/x:1")
        self.assertEqual(self.source.calls[-1][2], RegistryAuth("u", "p"))

    def test_delete_is_blocked_by_any_container(self) -> None:
        """Nothing is deleted when one image is used, even by a stopped container."""
        self.source.containers = [container("db", "sha256:2")]
        with self.assertRaisesRegex(InUseError, "used:1 is used by db"):
            self.service.delete(self.source_id, ["sha256:1", "sha256:2"])
        self.assertEqual(self.source.calls, [])

    def test_delete_removes_every_tag(self) -> None:
        """An image goes away with its last tag."""
        self.service.delete(self.source_id, ["sha256:1"])
        self.assertEqual(self.source.calls, [("remove_image", "app:1"), ("remove_image", "app:2")])

    def test_remove_tag(self) -> None:
        """Another tag keeps the image."""
        self.source.containers = [container("web", "sha256:1")]
        self.service.remove_tag(self.source_id, "sha256:1", "app:1")
        self.assertEqual(self.source.calls, [("remove_image", "app:1")])

    def test_remove_last_tag_is_a_delete(self) -> None:
        """The in-use rule applies to the last tag."""
        self.source.details = {"sha256:2": _detail(("used:1",))}
        self.source.containers = [container("db", "sha256:2")]
        with self.assertRaises(InUseError):
            self.service.remove_tag(self.source_id, "sha256:2", "used:1")

    def test_unconfirmed_removal_keeps_the_image(self) -> None:
        """A removal offered with Undo never turns into a delete."""
        self.source.details = {"sha256:2": _detail(("only:1",))}
        with self.assertRaises(ValueError):
            self.service.remove_tag(self.source_id, "sha256:2", "only:1", keep_image=True)
        self.assertEqual(self.source.calls, [])

    def test_rebuild_needs_a_new_tag(self) -> None:
        """An existing tag is refused."""
        wanted = replace(MetadataForm.of(_CONFIG), user="app")
        with self.assertRaises(ValueError):
            self.service.rebuild(self.source_id, "sha256:1", wanted, "app:1")
        self.service.rebuild(self.source_id, "sha256:1", wanted, "app:3")
        self.assertEqual(self.source.calls, [("build", "FROM app:1\nUSER app\n", "app:3")])

    def test_copy(self) -> None:
        """The archive holds no name, so only the wanted tag is set on the target."""
        self.source.details = {"app:1": _detail(("app:1",))}
        self.service.copy(self.source_id, self.target_id, "app:1", "other:9")
        self.assertEqual(self.source.calls, [("save", "sha256:1")])
        self.assertEqual(
            self.target.calls, [("load", "sha256:1"), ("tag", "sha256:1", "other", "9")]
        )


if __name__ == "__main__":
    unittest.main()
