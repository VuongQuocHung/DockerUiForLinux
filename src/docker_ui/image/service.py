"""Pull, tag, rebuild, delete and copy images."""

from __future__ import annotations

import tempfile
from collections.abc import Sequence
from pathlib import Path

from docker_ui.connection.service import ConnectionService
from docker_ui.image.model import (
    MetadataForm,
    Reference,
    display_reference,
    dockerfile,
    normalized,
    parse_reference,
    repository_and_tag,
)
from docker_ui.registry.model import DOCKER_HUB, Registry
from docker_ui.registry.service import RegistryService
from docker_ui.runtime.base import (
    ContainerRuntime,
    ContainerRuntimeError,
    ImageDetail,
    ImageSummary,
    InUseError,
    NotFoundError,
)


class ImageService:
    """Image operations on a connected runtime. Every method blocks."""

    def __init__(self, connections: ConnectionService, registries: RegistryService) -> None:
        """Use the sessions of `connections` and the credentials of `registries`."""
        self._connections = connections
        self._registries = registries

    def list(self, connection_id: str) -> tuple[ImageSummary, ...]:
        """Return the images."""
        return self._connections.require_runtime(connection_id).list_images()

    def detail(self, connection_id: str, reference: str) -> ImageDetail:
        """Return one image."""
        return self._connections.require_runtime(connection_id).inspect_image(reference)

    def registry_choices(self, connection_id: str, text: str) -> tuple[Registry, ...]:
        """Return the registries the user must choose from to pull `text`."""
        reference = parse_reference(text)
        registries = self._registries.for_connection(connection_id)
        return registries if not reference.host and len(registries) > 1 else ()

    def resolve_pull(
        self, connection_id: str, text: str, registry_id: str = ""
    ) -> tuple[str, Registry | None]:
        """Return the full reference to pull and the registry that serves it.

        A reference with a host uses that registry. Without one, the chosen or
        only configured registry is used, and Docker Hub when there is none.

        Raises:
            ValueError: the reference is invalid or a registry must be chosen.
        """
        reference = parse_reference(text)
        registries = self._registries.for_connection(connection_id)
        if reference.host:
            return reference.full(), self._registries.find(connection_id, reference.host)
        registry: Registry | None
        if registry_id:
            registry = self._registries.get(registry_id)
        elif len(registries) > 1:
            raise ValueError("Choose the registry to pull from")
        else:
            registry = registries[0] if registries else None
        host = registry.address if registry else DOCKER_HUB
        if host == DOCKER_HUB and "/" not in reference.path:
            reference = Reference("", f"library/{reference.path}", reference.tag, reference.digest)
        return reference.full(host), registry

    def pull(self, connection_id: str, text: str, registry_id: str = "") -> str:
        """Pull an image and return its full reference."""
        reference, registry = self.resolve_pull(connection_id, text, registry_id)
        auth = self._registries.auth_for(registry) if registry else None
        with self._connections.operation(connection_id, "pull", "image", reference) as runtime:
            runtime.pull_image(reference, auth)
        return reference

    def add_tag(self, connection_id: str, reference: str, new_tag: str) -> None:
        """Point another ``repository:tag`` at the same image."""
        repository, tag = repository_and_tag(new_tag)
        name = f"{repository}:{tag}"
        with self._connections.operation(connection_id, "tag", "image", name) as runtime:
            runtime.tag_image(reference, repository, tag)

    def remove_tag(
        self, connection_id: str, image_id: str, tag: str, keep_image: bool = False
    ) -> None:
        """Remove one tag; removing the last one deletes the image.

        Args:
            connection_id: where the image is.
            image_id: the tagged image.
            tag: the ``repository:tag`` to remove.
            keep_image: refuse instead of deleting, for a removal that nobody
                confirmed.

        Raises:
            ValueError: `keep_image` is set and this is the last tag.
            InUseError: it is the last tag and a container uses the image.
        """
        if self.detail(connection_id, image_id).tags in ((), (tag,)):
            if keep_image:
                raise ValueError(f"{tag} is now the last tag of the image")
            self.delete(connection_id, (image_id,))
            return
        with self._connections.operation(connection_id, "untag", "image", tag) as runtime:
            runtime.remove_image(tag)

    def users(self, connection_id: str, image_id: str) -> tuple[str, ...]:
        """Return the names of the containers, stopped ones included, using an image."""
        runtime = self._connections.require_runtime(connection_id)
        return tuple(c.name for c in runtime.list_containers() if c.image_id == image_id)

    def delete(self, connection_id: str, image_ids: Sequence[str]) -> None:
        """Delete images with all their tags.

        Nothing is deleted if any of them is used by a container.

        Raises:
            InUseError: a container uses one of the images.
        """
        runtime = self._connections.require_runtime(connection_id)
        images = {image.id: image for image in runtime.list_images()}
        containers = runtime.list_containers()
        for image_id in image_ids:
            used = [c.name for c in containers if c.image_id == image_id]
            if used:
                tags = images[image_id].tags if image_id in images else ()
                raise InUseError(
                    f"{display_reference(tags, image_id[:19])} is used by {', '.join(used)}"
                )
        for image_id in image_ids:
            if image_id not in images:
                raise NotFoundError("The image no longer exists")
            names = images[image_id].tags or (image_id,)
            label = display_reference(images[image_id].tags, image_id)
            with self._connections.operation(connection_id, "delete", "image", label) as session:
                for name in names:
                    session.remove_image(name)

    def rebuild(
        self, connection_id: str, image_id: str, wanted: MetadataForm, new_tag: str
    ) -> None:
        """Create a new image with changed metadata on top of `image_id`.

        Raises:
            ValueError: the change is invalid or the tag is not new.
        """
        repository, tag = repository_and_tag(new_tag)
        name = f"{repository}:{tag}"
        detail = self.detail(connection_id, image_id)
        if name in detail.tags or new_tag.strip() in detail.tags:
            raise ValueError("Give the new image a new tag")
        # A tag works as a base everywhere; a bare ID does not with every builder.
        source = display_reference(detail.tags, detail.id)
        recipe = dockerfile(source, detail.config, normalized(wanted))
        with self._connections.operation(connection_id, "rebuild", "image", name) as runtime:
            try:
                runtime.build_image(recipe, name)
            except ContainerRuntimeError as error:
                raise type(error)(_redact(str(error), wanted.env)) from None

    def copy(self, source_id: str, target_id: str, reference: str, target_name: str) -> None:
        """Copy an image to another connection through this computer.

        The archive is saved from the source into a private temporary
        directory, loaded on the target and tagged `target_name`.
        """
        repository, tag = repository_and_tag(target_name)
        name = f"{repository}:{tag}"
        source = self._connections.require_runtime(source_id)
        with (
            self._connections.operation(target_id, "copy", "image", name) as target,
            tempfile.TemporaryDirectory(prefix="docker-ui-") as directory,
        ):
            archive = Path(directory) / "image.tar"
            source.save_image(reference, archive)
            existing = _tags(target)
            loaded = target.load_image(archive)
            if not loaded:
                raise ContainerRuntimeError("The target did not report the loaded image")
            target.tag_image(loaded[0], repository, tag)
            # Drop the source's name unless the target already had it.
            named = not reference.startswith("sha256:") and ":" in reference
            if named and loaded[0] == reference and reference not in {name, *existing}:
                target.remove_image(reference)


def _tags(runtime: ContainerRuntime) -> set[str]:
    return {tag for image in runtime.list_images() for tag in image.tags}


def _redact(message: str, variables: Sequence[str]) -> str:
    """Hide environment values that a daemon repeats in an error message."""
    for variable in variables:
        value = variable.partition("=")[2]
        if len(value) > 2:
            message = message.replace(value, "***")
    return message
