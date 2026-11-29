"""Tests for deployment binding safety and production configuration validity.

These tests verify that:
    * The deployment Compose file does not publish writable interfaces to
      untrusted networks by default.
    * The required production configuration is either enforced or documented.
    * The local development onboarding path is wired the way the operator is
      told it is: the development password reaches the backend service alone,
      the topology is configurable and points at a path that exists inside the
      container, and neither the protocol gateway nor the external write path
      is enabled by the local stack.
"""

import os
import subprocess

import pytest
import yaml

#: The Compose files that describe a run of the platform.
COMPOSE_FILES = ("docker-compose.yml", "deployment/docker-compose.yml")

#: The configuration templates an operator copies to start a deployment.
CONFIG_TEMPLATES = ("configs/dev.yaml", "configs/prod.yaml")

#: The hosts that keep a listener on the loopback interface.
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}

#: The addresses that bind a listener to every interface of the host.
WILDCARD_HOSTS = {"0.0.0.0", "::", "*"}

#: The reference topology that the backend image ships.
REFERENCE_TOPOLOGY = "configs/reference_10mw_20mwh.yaml"

#: The path the reference topology has inside the backend container.
CONTAINER_REFERENCE_TOPOLOGY = "/app/configs/reference_10mw_20mwh.yaml"


def _load(path: str) -> dict:
    with open(path, encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def _load_text(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def _wildcard_bindings(node: object, path: str = "") -> list[str]:
    """Return every setting in a configuration that binds to all interfaces.

    The search walks the parsed document rather than its text, so a comment
    that *mentions* a wildcard address is not mistaken for one, and a
    wildcard that appears under any key — the API server today, a gateway
    tomorrow — is found.
    """
    found: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            found.extend(_wildcard_bindings(value, f"{path}.{key}" if path else str(key)))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.extend(_wildcard_bindings(value, f"{path}[{index}]"))
    elif isinstance(node, str) and node.strip() in WILDCARD_HOSTS:
        found.append(f"{path}={node.strip()}")
    return found


def test_deployment_compose_binds_ports_to_loopback() -> None:
    """Test all published ports in the deployment Compose file are loopback-bound."""
    deployment = _load("deployment/docker-compose.yml")

    for service_name, service_definition in deployment["services"].items():
        for port in service_definition.get("ports", []):
            assert port.startswith("127.0.0.1:"), (
                f"Service '{service_name}' publishes port '{port}' "
                "without a loopback interface binding."
            )


def test_root_compose_binds_ports_to_loopback() -> None:
    """Test all published ports in the root Compose file are loopback-bound."""
    root = _load("docker-compose.yml")

    for service_name, service_definition in root["services"].items():
        for port in service_definition.get("ports", []):
            assert port.startswith("127.0.0.1:"), (
                f"Service '{service_name}' publishes port '{port}' "
                "without a loopback interface binding."
            )


def test_production_config_requires_password_via_environment() -> None:
    """Test the production template does not contain a fixed password string."""
    production = _load("configs/prod.yaml")

    database = production.get("database", {})
    password = database.get("password", "")
    assert password.startswith("${"), (
        "The production configuration must not contain a fixed password."
    )


# =============================================================================
# Configuration templates never recommend a non-loopback interface
# =============================================================================


@pytest.mark.parametrize("template", CONFIG_TEMPLATES)
def test_the_configuration_templates_bind_the_api_to_loopback(template: str) -> None:
    """Test no configuration template recommends a writable non-loopback interface.

    The template is what an operator copies, so a template that binds every
    interface recommends exactly the deployment the safety rules forbid: a
    writable control interface reachable from the whole network. The binding
    has to stay on the loopback interface.
    """
    config = _load(template)

    host = config.get("server", {}).get("host")
    assert host in LOOPBACK_HOSTS, (
        f"{template} binds the API server to '{host}'; the writable control "
        "interface must stay on the loopback interface."
    )


@pytest.mark.parametrize("template", CONFIG_TEMPLATES)
def test_the_configuration_templates_bind_nothing_to_every_interface(template: str) -> None:
    """Test no setting in a configuration template binds to all interfaces.

    The check walks the whole document, so a wildcard address under any key
    is found — the API server today, a gateway or a future listener tomorrow.
    """
    config = _load(template)

    wildcards = _wildcard_bindings(config)
    assert not wildcards, (
        f"{template} binds to every interface at {', '.join(wildcards)}; a "
        "configuration template must never recommend a non-loopback listener."
    )


@pytest.mark.parametrize("template", CONFIG_TEMPLATES)
def test_the_configuration_templates_keep_the_gateway_disabled(template: str) -> None:
    """Test a copied template leaves the CIL gateway and its write path off.

    The gateway is a standalone component that the application never starts;
    a template that enabled it would invite an operator to expect a listener
    that the platform deliberately never opens.
    """
    config = _load(template)

    safety = config.get("safety", {})
    assert safety.get("allow_external_modbus_writes") is False, (
        f"{template} enables the external controller write path; it must stay "
        "off in a copied template."
    )

    gateway = config.get("protocol_gateway", {})
    if gateway:
        assert gateway.get("enabled") is False, (
            f"{template} enables the protocol gateway; the gateway is standalone "
            "and must stay off in a copied template."
        )
        assert gateway.get("allow_external_writes") is False, (
            f"{template} enables the external controller write path; it must stay "
            "off in a copied template."
        )
        assert gateway.get("host") in LOOPBACK_HOSTS, (
            f"{template} binds the protocol gateway to '{gateway.get('host')}'; it "
            "must stay on the loopback interface."
        )


def test_environment_example_does_not_ship_a_password() -> None:
    """Test the environment example does not ship a fixed database password."""
    content = _load_text("configs/.env.example")
    assert "powertwin_secret" not in content, "Template files must not ship a fixed password."
    assert "powertwin_prod_secure_password" not in content


def test_deployment_docker_compose_gets_password_from_environment() -> None:
    """Test the deployment Compose file reads the password from the environment.

    The reference must use the Compose fail-fast form (``${VAR:?message}``) so
    that a missing secret aborts the deployment instead of silently starting a
    database with an empty password.
    """
    deployment = _load("deployment/docker-compose.yml")

    for service_name, service_definition in deployment["services"].items():
        if "POSTGRES_PASSWORD" in service_definition.get("environment", {}):
            reference = service_definition["environment"]["POSTGRES_PASSWORD"]
            assert "${POSTGRES_PASSWORD" in reference, (
                f"Service '{service_name}' must read the database password from the environment."
            )
            assert "${POSTGRES_PASSWORD:?}" in reference or ":?" in reference, (
                f"Service '{service_name}' must fail fast when POSTGRES_PASSWORD "
                "is not set; an unset secret must never become an empty password."
            )


def test_root_docker_compose_gets_password_from_environment() -> None:
    """Test the root Compose file reads the password from the environment.

    The reference must use the Compose fail-fast form (``${VAR:?message}``) so
    that a missing secret aborts the deployment instead of silently starting a
    database with an empty password.
    """
    root = _load("docker-compose.yml")

    for service_name, service_definition in root["services"].items():
        if "POSTGRES_PASSWORD" in service_definition.get("environment", {}):
            reference = service_definition["environment"]["POSTGRES_PASSWORD"]
            assert "${POSTGRES_PASSWORD" in reference, (
                f"Service '{service_name}' must read the database password from the environment."
            )
            assert "${POSTGRES_PASSWORD:?}" in reference or ":?" in reference, (
                f"Service '{service_name}' must fail fast when POSTGRES_PASSWORD "
                "is not set; an unset secret must never become an empty password."
            )


# =============================================================================
# Local development onboarding contract
# =============================================================================


def _backend_environment(compose: dict) -> dict:
    """Return the environment of the backend service of a Compose file."""
    return compose["services"]["backend"].get("environment", {})


@pytest.mark.parametrize("compose_path", COMPOSE_FILES)
def test_compose_passes_the_development_password_to_the_backend_only(compose_path: str) -> None:
    """Test the operator's development password reaches the backend service alone.

    The password is supplied through the ignored ``.env`` file. It belongs to
    the service that authenticates with it: the database, the migration and
    the frontend have no use for it and must never receive it.
    """
    compose = _load(compose_path)
    backend = _backend_environment(compose)

    assert "POWERTWIN_DEV_PASSWORD" in backend, (
        f"{compose_path} must hand the operator-supplied development password to "
        "the backend service; without it the local accounts get a random "
        "per-process password that the operator cannot log in with."
    )
    reference = backend["POWERTWIN_DEV_PASSWORD"]
    assert "${POWERTWIN_DEV_PASSWORD" in reference, (
        f"{compose_path} must read the development password from the environment "
        "instead of carrying a value of its own."
    )

    for service_name, service_definition in compose["services"].items():
        if service_name == "backend":
            continue
        assert "POWERTWIN_DEV_PASSWORD" not in service_definition.get("environment", {}), (
            f"Service '{service_name}' of {compose_path} receives the development "
            "password; it belongs to the backend service alone."
        )


@pytest.mark.parametrize("compose_path", COMPOSE_FILES)
def test_compose_passes_the_topology_to_the_backend_only(compose_path: str) -> None:
    """Test the topology path reaches the backend service and is configurable."""
    compose = _load(compose_path)
    backend = _backend_environment(compose)

    assert "TOPOLOGY_CONFIG_PATH" in backend, (
        f"{compose_path} must tell the backend which plant to build; without it "
        "the simulation starts with no plant at all."
    )
    reference = backend["TOPOLOGY_CONFIG_PATH"]
    assert "${TOPOLOGY_CONFIG_PATH" in reference, (
        f"{compose_path} must let the operator override the topology path."
    )

    for service_name, service_definition in compose["services"].items():
        if service_name == "backend":
            continue
        assert "TOPOLOGY_CONFIG_PATH" not in service_definition.get("environment", {}), (
            f"Service '{service_name}' of {compose_path} receives the topology "
            "path; only the backend builds a plant from it."
        )


@pytest.mark.parametrize("compose_path", COMPOSE_FILES)
def test_compose_defaults_the_topology_to_the_in_container_reference_path(
    compose_path: str,
) -> None:
    """Test the default topology path is a path that exists inside the container.

    A path that only exists on the host resolves to nothing inside the image,
    and the local simulation would start without a plant.
    """
    compose = _load(compose_path)
    reference = _backend_environment(compose)["TOPOLOGY_CONFIG_PATH"]

    assert CONTAINER_REFERENCE_TOPOLOGY in reference, (
        f"{compose_path} must default the topology to the reference plant at "
        f"{CONTAINER_REFERENCE_TOPOLOGY}, the path that exists inside the "
        "backend container."
    )


def test_the_backend_image_ships_the_reference_topology() -> None:
    """Test the in-container topology path resolves to a file the image copies."""
    dockerfile = _load_text("deployment/Dockerfile.backend")

    assert "COPY configs/ /app/configs/" in dockerfile, (
        "The backend image must copy the configurations directory, or the "
        "in-container topology path does not exist."
    )
    assert os.path.isfile(REFERENCE_TOPOLOGY), (
        "The reference topology the local stack starts from must exist in the "
        "repository, or the in-container path points at nothing."
    )


@pytest.mark.parametrize("compose_path", COMPOSE_FILES)
def test_compose_never_enables_the_protocol_gateway_or_external_writes(
    compose_path: str,
) -> None:
    """Test the local stack opens neither the protocol gateway nor the write path."""
    compose = _load(compose_path)

    for service_name, service_definition in compose["services"].items():
        environment = service_definition.get("environment", {})
        for name in ("PROTOCOL_GATEWAY_ENABLED", "ALLOW_EXTERNAL_MODBUS_WRITES"):
            value = environment.get(name)
            if value is None:
                continue
            assert "false" in str(value).lower(), (
                f"Service '{service_name}' of {compose_path} sets {name} to "
                f"'{value}'; the local stack must not open the protocol gateway "
                "or the external write path."
            )


@pytest.mark.parametrize("template", (".env.example", "configs/.env.example"))
def test_environment_examples_document_the_development_password(template: str) -> None:
    """Test the templates ship the development password knob without a value."""
    content = _load_text(template)

    assert "POWERTWIN_DEV_PASSWORD=" in content, (
        f"{template} must document the development password: it is how an "
        "operator logs into the local platform."
    )
    for line in content.splitlines():
        if line.strip().startswith("POWERTWIN_DEV_PASSWORD="):
            assert line.split("=", 1)[1].strip() == "", (
                f"{template} ships a value for POWERTWIN_DEV_PASSWORD. The "
                "template must leave it empty so that a copied file never "
                "carries a publicly known credential."
            )


@pytest.mark.parametrize("template", (".env.example", "configs/.env.example"))
def test_environment_examples_document_the_topology_path(template: str) -> None:
    """Test the templates document the topology the simulation starts from."""
    content = _load_text(template)

    assert "TOPOLOGY_CONFIG_PATH=" in content, (
        f"{template} must document the topology path of the plant the local simulation runs."
    )


def test_the_local_environment_file_is_git_ignored() -> None:
    """Test the file that carries the operator's secrets is never committed."""
    result = subprocess.run(
        ["git", "check-ignore", "-q", ".env"],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, (
        "The .env file carries the operator's database password and development "
        "password and must be git-ignored."
    )


def test_the_reference_topology_is_declared_illustrative() -> None:
    """Test the plant the local stack starts from is labelled as illustrative.

    Its parameters are representative values that were never validated against
    a manufacturer document, so the label has to travel with the configuration.
    """
    config = _load(REFERENCE_TOPOLOGY)

    assert config["illustrative"] is True, (
        "The reference topology must declare itself illustrative; the backend "
        "refuses an illustrative plant in production on the strength of it."
    )
    for item in config["containers"] + config["pcs_units"]:
        assert item["illustrative"] is True, (
            f"Item '{item.get('container_id', item.get('pcs_id'))}' of the "
            "reference topology must declare itself illustrative."
        )


def test_idea_artifacts_are_untracked() -> None:
    """Test the repository does not track IDE cache files."""
    tracked = _git_ls_files(".idea")
    assert tracked == "", "IDE cache files must not be tracked in version control."


def test_pycache_artifacts_are_untracked() -> None:
    """Test the repository does not track Python cache files."""
    tracked = _git_ls_files("pycache")
    assert tracked == "", "Python cache files must not be tracked in version control."


def test_overflow_files_are_untracked() -> None:
    """Test the repository does not track historian overflow files."""
    tracked = _git_ls_files("overflow")
    assert tracked == "", "Historian overflow artifacts must not be tracked in version control."


def test_port_binding_constraint_in_config_safety_invariants() -> None:
    """Test the configuration rejects Modbus writes outside the loopback interface."""
    from backend.app.core.config import settings

    assert settings.PROTOCOL_GATEWAY_HOST == "127.0.0.1"
    assert settings.ALLOW_EXTERNAL_MODBUS_WRITES is False


def test_alembic_migrations_edge_resource_allocated() -> None:
    """Test the migration graph resolves through the head migration."""
    output = _run_alembic_history()
    assert "002_user_accounts -> 003_revoked_tokens (head)" in output
    assert "001_initial_schema -> 002_user_accounts" in output


def test_alembic_config_has_qualname_logger_definitions() -> None:
    """Test the alembic.ini logging configuration uses explicit qualnames."""
    content = _load_text("backend/alembic.ini")
    assert "[logger_root]" in content
    assert "qualname = sqlalchemy.engine" in content
    assert "qualname = alembic" in content


def _git_ls_files(pattern: str) -> str:
    """Return tracked paths that match the given pattern."""
    result = subprocess.run(
        ["git", "ls-files", pattern],
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout


def _run_alembic_history() -> str:
    """Run the alembic history command against the backend migration environment."""
    result = subprocess.run(
        ["alembic", "history"],
        cwd="backend",
        check=True,
        capture_output=True,
        text=True,
    )
    return result.stdout
